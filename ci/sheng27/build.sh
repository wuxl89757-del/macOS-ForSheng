#!/bin/bash
# Public-source compile only. No signing, prelink, installation, or device access.
set -euo pipefail
umask 077
cd "$GITHUB_WORKSPACE"
test "$GITHUB_REPOSITORY" = wuxl89757-del/macOS-ForSheng
test "$GITHUB_REF" = refs/heads/build/sheng-27-arm64e
test "$GITHUB_EVENT_NAME" = workflow_dispatch
test "$RUNNER_ENVIRONMENT" = github-hosted
test "$RUNNER_ARCH" = ARM64
test "$(uname -s):$(uname -m)" = Darwin:arm64
ci="$PWD/pipeline/ci/sheng27"
profile=macos-27.3-26C5035r
export UNIXNU_ROOT="$PWD/UniXNU" UNIXNU_DEVICE="$PWD/UniXNU-sheng"
export GIT_ALLOW_PROTOCOL=https LC_ALL=en_US.UTF-8
export SHENG_WORK="$UNIXNU_ROOT/out/sheng/$profile/sheng_macos"
export PATH="$RUNNER_TEMP/host-bin:$PATH"

retry() {
    local n
    for n in 1 2 3; do
        if "$@"; then return 0; fi
        sleep "$((4*n))"
    done
    return 1
}
checkout() {
    git init --quiet "$1"
    git -C "$1" remote add origin "https://github.com/UniXNU/$1.git"
    retry git -C "$1" fetch --quiet --no-tags --depth 1 origin "$2"
    test "$(git -C "$1" rev-parse FETCH_HEAD)" = "$2"
    git -C "$1" checkout -q --detach FETCH_HEAD
    retry git -C "$1" submodule update --init --recursive --depth 1 --jobs 3 --quiet
}
case "$1" in
tools)
    xcodebuild -version
    xcodebuild -version | grep '^Xcode 27\.'
    xcrun --sdk iphoneos --show-sdk-version
    xcrun --sdk iphoneos clang++ --version
    xcrun --sdk iphoneos clang++ -target arm64e-apple-ios27.0 -ffreestanding -mkernel \
        -std=gnu++20 -x c++ -c -o "$RUNNER_TEMP/probe.o" - <<'CPP'
#include <ptrauth.h>
#if !defined(__apple_build_version__) || !__has_feature(ptrauth_calls) || !__has_builtin(__builtin_load_member_function_pointer)
#error Apple arm64e member-function authentication required
#endif
struct Service {
  void notify();
  void * __ptrauth(ptrauth_key_process_independent_data, 1,
      ptrauth_string_discriminator("ucred.cr_label"), "authenticates-null-values") label;
};
using Handler = void(*)(Service *);
Handler callback(Service &s) {
  return (Handler)__builtin_load_member_function_pointer(s, &Service::notify);
}
CPP
    file "$RUNNER_TEMP/probe.o" | grep arm64e
    mkdir -p "$RUNNER_TEMP/host-bin"
    retry brew install bison unifdef dtc
    llvm="$(brew --prefix llvm@20)/bin"
    test -x "$llvm/llvm-objcopy"
    for tool in "$llvm"/llvm-*; do
        if test -x "$tool"; then ln -s "$tool" "$RUNNER_TEMP/host-bin/"; fi
    done
    export REAL_BREW="$(command -v brew)"
    echo "REAL_BREW=$REAL_BREW" >> "$GITHUB_ENV"
    cat >"$RUNNER_TEMP/host-bin/brew" <<'SH'
#!/bin/bash
if [[ "$#" == 2 && "$1" == --prefix && "$2" == llvm ]]; then
    exec "$REAL_BREW" --prefix llvm@20
fi
exec "$REAL_BREW" "$@"
SH
    chmod 755 "$RUNNER_TEMP/host-bin/brew"
    for formula in bison unifdef; do echo "$(brew --prefix "$formula")/bin" >> "$GITHUB_PATH"; done
    for tool in cmake ninja zstd dtc fdtget llvm-objcopy llvm-nm; do command -v "$tool"; done
    df -h .
    ;;
prepare)
    checkout UniXNU 8d507acef18c003e276199af3a72edecf27fa881
    checkout UniXNU-sheng 989cd27e39b52b74dad43d1f2b20541111d936ca
    test "$(git -C "$UNIXNU_DEVICE/drivers/ShengUfs" rev-parse HEAD)" = d9cdb02ce0f9a601224612cbbc791dc71c101801
    git -C "$UNIXNU_DEVICE" apply --check --whitespace=error "$ci/board.patch"
    git -C "$UNIXNU_DEVICE" apply --whitespace=error "$ci/board.patch"
    git -C "$UNIXNU_DEVICE/drivers/ShengUfs" apply --check --whitespace=error "$ci/dual.patch"
    git -C "$UNIXNU_DEVICE/drivers/ShengUfs" apply --whitespace=error "$ci/dual.patch"
    cd "$UNIXNU_ROOT"
    ./unixnu defconfig sheng_macos_defconfig -D ../UniXNU-sheng --os "$profile"
    for k in ARM64_16K_PAGES NATIVE_ADRENO ARMCPU BUILD_ARCHIVES NATIVE_LEGACY_DISPLAY; do
        grep -qx "CONFIG_XNU_$k=y" "$SHENG_WORK/.config"
    done
    retry ./unixnu fetch -D ../UniXNU-sheng --os "$profile"
    retry python3 "$UNIXNU_DEVICE/scripts/extract-files.py" --device "$UNIXNU_DEVICE"
    retry python3 "$UNIXNU_DEVICE/drivers/Ath12kWifi/tools/fetch-sources.py"
    df -h .
    ;;
compile)
    cd "$UNIXNU_ROOT"
    # The native link is a compile check only. Do not publish its output.
    if ! ./unixnu build kernel -D ../UniXNU-sheng --os "$profile" -j 3 --skip-prelink > "$RUNNER_TEMP/compile.txt" 2>&1; then
        python3 "$ci/objects.py" errors
        exit 1
    fi
    ;;
verify)
    python3 "$ci/objects.py" export
    ;;
*) exit 2;;
esac
