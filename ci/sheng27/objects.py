"""Build a closed, non-bootable set of public-source relocatables for offline linking."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import zipfile


def check(cond, msg):
    if not cond:
        raise RuntimeError(msg)


def failure_summary(work):
    # Do not publish compiler command lines, raw logs or staging paths.
    files = [Path(os.environ["RUNNER_TEMP"]) / "compile.txt"]
    files.extend(sorted((work / "logs").glob("*.log"), key=lambda f: -f.stat().st_mtime))
    budget = 25
    for f in files[:12]:
        if not f.is_file():
            continue
        for line in f.read_text(errors="replace").splitlines():
            if not re.search(r"error:|Error:|failed|failure|not found|undefined symbols|No such file|No rule to make|cannot find|not supported", line, re.I):
                continue
            if re.search(r"authorization|secret|password|bearer|token|credential|[?&]sig|://|uuid|@[a-z]|BEGIN .*KEY", line, re.I):
                continue
            line = line.replace(str(Path.cwd()), ".").replace(str(work), "build")
            line = re.sub(r"[a-fA-F0-9-]{30,}", "[id]", line)
            print("Diagnostic:", f.name, line[:260].replace("::", ": "))
            budget -= 1
            if not budget:
                return


def objects(work, dest):
    build = work / "tree/build"
    obj = build / "xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837"
    xnu = json.loads((work / "xnu-inputs.json").read_text())["commit"]
    check(xnu == "ac9718fb1af618d5ce8678d0dc6e8a58f252216f", "XNU revision")
    owner = (build / "xnu/owner-data-volume.h").read_bytes()
    ids = re.findall(rb'"([A-Fa-f0-9-]{36})"', owner)
    check(len(ids) >= 4, "incomplete owner header")
    forbidden = set(s.lower() for s in ids)
    check(obj.resolve().is_relative_to(work), "tree path")
    picked = {}
    seen = set()
    exclusions = {"bsd/DEVELOPMENT/kern_exec.o", "osfmk/DEVELOPMENT/start.o"}
    for line in (obj / "link.filelist").read_text().splitlines():
        p = Path(line)
        if not p.is_absolute():
            p = obj / p
        rel = p.resolve(strict=True).relative_to(obj).as_posix()
        check(re.fullmatch(r"(bsd|osfmk|iokit|libkern|libsa|security|pexpert)/DEVELOPMENT/[a-zA-Z0-9_.+-]+\.(o|cpo)", rel), "object name")
        check(rel not in seen, "duplicate object")
        seen.add(rel)
        if rel not in exclusions:
            picked["xnu/" + rel] = p
    check(exclusions <= seen and len(seen) > 900, "link manifest")
    for stem in ("CpuFreqProbe", "KeyboardProbe", "ShengSleep"):
        picked["board/" + stem + ".o"] = build / ("native-legacy-display/board/" + stem + ".o")
    check("xnu/iokit/DEVELOPMENT/IOService.iig.cpo" in picked, "missing IOService code")
    dest.mkdir(mode=0o700, exist_ok=False)
    digests = {}
    with zipfile.ZipFile(dest / "objects.zip", "x", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as z:
        for name, p in sorted(picked.items()):
            check(not p.is_symlink() and p.resolve(strict=True).is_relative_to(build), "nonlocal input")
            data = p.read_bytes()
            check(struct.unpack_from("<4I", data) == (0xfeedfacf, 0x100000c, 0xc0000002, 1), "not arm64e kernel object: " + name)
            check(not any(s in data.lower() for s in forbidden), "bound volume")
            check(b"__firmware" not in data and b"PRIVATE KEY-----" not in data, "non-exportable input")
            digests[name] = hashlib.sha256(data).hexdigest()
            z.writestr(name, data)
    return {"format": 1, "abi": "arm64e", "profile": "26C5035r", "xnu": xnu,
            "page_size": 16384, "excluded": sorted(exclusions),
            "sha256": digests, "bootable": False}


def export(work):
    version = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "clang++", "--version"], text=True).splitlines()[0]
    check(version.startswith("Apple clang version"), "unexpected compiler")
    check((work / "kernel/kernel.macho").is_file(), "missing native link")
    obj = work / "tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    source = (obj / "DriverKit/IOService.iig.cpp").read_text()
    check("__builtin_load_member_function_pointer" in source and "StateNotificationItemCreate_Impl" in source, "check changed IIG source")
    # Confirm the actual build's preprocessing result, not just an unrelated compiler version.
    cmdfile = obj / "IOService.iig.cpo.json"
    if cmdfile.is_file():
        record = json.loads(cmdfile.read_text().strip().rstrip(","))
        args = iter(record["arguments"][1:])
        replay = []
        for flag in args:
            if flag in ("-o", "-MF", "-MJ", "-MT", "-MQ", "-serialize-diagnostics"):
                next(args)
            elif flag not in ("-c", "-MD", "-MMD", "-MP", "-M", "-MM", "-MG"):
                replay.append(flag)
        pp = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "clang++", *replay, "-Qunused-arguments", "-E", "-P", "-o", "-"], cwd=obj)
        check(re.search(rb"__builtin_load_member_function_pointer\s*\([^;]{0,300}StateNotificationItemCreate_Impl", pp), "IOService callback not lowered by compiler builtin")
        print("Confirmed IOService builtin in preprocessed dispatch")
    else:
        raise RuntimeError("IOService compile command missing; unable to confirm ABI")
    dest = Path.cwd() / "export"
    record = objects(work, dest)
    record.update(clang=version, run=os.environ["GITHUB_RUN_ID"], commit=os.environ["GITHUB_SHA"],
                  iig_check="apple-builtin", archive=hashlib.sha256((dest/"objects.zip").read_bytes()).hexdigest())
    (dest / "index.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    print("Verified", len(record["sha256"]), "arm64e objects. No kernel image or firmware exported.")


if __name__ == "__main__":
    task, = sys.argv[1:]
    {"errors": failure_summary, "export": export}[task](Path(os.environ["SHENG_WORK"]).resolve(strict=True))
