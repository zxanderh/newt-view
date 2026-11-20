#!/usr/bin/env python3
"""Prepare and run a pinned Firefox 159 Android native GeckoView build locally.

This does not modify, package, or install the provider APK. The source and
compiler state live in .tools/gecko-native. See --help for staged operation.
"""
from __future__ import annotations
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".tools/gecko-native"
SOURCE = WORK / "source"
DOWNLOADS = WORK / "downloads"
REVISION = "5add844c26613d7e4d84c799d6e23cf987b1240d"
BUILD_ID = "20261022150525"
SOURCE_URL = "https://archive.mozilla.org/pub/firefox/releases/159.0/source/firefox-159.0.source.tar.xz"
SOURCE_SHA256 = "3d98df785894057fce60603e845828e758a5411ad79aaaaff2b8230597f500d9"
NDK_URL = "https://dl.google.com/android/repository/android-ndk-r30-linux.zip"
NDK_SHA256 = "753611f410d002cfcd3f3dc2ef49aad532089d3180b436c060a90bf0fcb64df2"
TARGETS = {"x86_64": "x86_64-linux-android", "arm64": "aarch64-linux-android", "armv7": "arm-linux-androideabi"}
RUST_TARGETS = {"x86_64": "x86_64-linux-android", "arm64": "aarch64-linux-android", "armv7": "armv7-linux-androideabi"}
RUST_VERSION = "1.98.1"


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def fetch(url: str, path: Path, expected: str) -> None:
    if path.exists():
        if digest(path) != expected:
            raise RuntimeError(f"SHA-256 mismatch: {path}")
        return
    temporary = path.with_suffix(path.suffix + ".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as response, temporary.open("wb") as out:
            shutil.copyfileobj(response, out, length=1024 * 1024)
        if digest(temporary) != expected:
            raise RuntimeError(f"SHA-256 mismatch: {url}")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def execute(argv: list[str], *, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(map(str, argv)), flush=True)
    subprocess.run(argv, cwd=SOURCE, env=env, check=True)


def build_guarded(argv: list[str], env: dict[str, str], obj: Path) -> None:
    """Stop the process group before the shared disk or source/object budget fills."""
    print("+", " ".join(map(str, argv)), flush=True)
    process = subprocess.Popen(argv, cwd=SOURCE, env=env, start_new_session=True)
    try:
        while True:
            try:
                code = process.wait(timeout=30)
                if code:
                    raise subprocess.CalledProcessError(code, argv)
                return
            except subprocess.TimeoutExpired:
                free = shutil.disk_usage(WORK).free
                paths = [str(path) for path in (SOURCE, obj) if path.exists()]
                size = sum(int(line.split()[0]) for line in subprocess.check_output(
                    ["du", "-sk", *paths], text=True).splitlines()) * 1024
                if free < 6 * 1024**3 or size > 40 * 1024**3:
                    raise RuntimeError(f"Stopped build: free={free} bytes, source+object={size} bytes")
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def prepare() -> None:
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    archive = DOWNLOADS / "firefox-159.0.source.tar.xz"
    ndk_zip = DOWNLOADS / "android-ndk-r30-linux.zip"
    fetch(SOURCE_URL, archive, SOURCE_SHA256)
    fetch(NDK_URL, ndk_zip, NDK_SHA256)
    stamp = SOURCE / "sourcestamp.txt"
    if not stamp.exists():
        if SOURCE.exists() and any(SOURCE.iterdir()):
            raise RuntimeError("Incomplete source directory; inspect it before retrying")
        SOURCE.mkdir(parents=True, exist_ok=True)
        subprocess.run(["tar", "-xJf", str(archive), "-C", str(SOURCE), "--strip-components=1"], check=True)
    contents = stamp.read_text()
    if BUILD_ID not in contents or f"/rev/{REVISION}" not in contents:
        raise RuntimeError(f"Unexpected source revision/build timestamp in {stamp}")
    ndk = WORK / "android-ndk-r30"
    if not (ndk / "toolchains/llvm/prebuilt/linux-x86_64/bin/clang").exists():
        if ndk.exists():
            raise RuntimeError("Incomplete NDK directory; inspect it before retrying")
        subprocess.run(["unzip", "-q", str(ndk_zip), "-d", str(WORK)], check=True)
    print(f"Verified source {REVISION}, build {BUILD_ID}; NDK at {ndk}", flush=True)


def ensure_local_sdk() -> None:
    sdk = WORK / "android-sdk"
    existing = Path("/home/zane/Android/Sdk")
    sources = [
        (ROOT / ".tools/cmdline-tools", sdk / "cmdline-tools/23.0"),
        (existing / "platforms/android-37.2", sdk / "platforms/android-37.2"),
        (existing / "licenses", sdk / "licenses"),
        (existing / "emulator", sdk / "emulator"),
    ]
    for source, destination in sources:
        if destination.exists():
            continue
        if not source.is_dir():
            raise RuntimeError(f"Missing SDK seed {source}; provide a compatible --sdk")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, destination)
    packages = []
    if not (sdk / "build-tools/37.0.0/zipalign").is_file():
        packages.append("build-tools;37.0.0")
    if not (sdk / "platform-tools/adb").is_file():
        packages.append("platform-tools")
    if packages:
        env = os.environ.copy()
        env["ANDROID_USER_HOME"] = str(WORK / "android-user")
        java21 = Path("/usr/lib/jvm/java-21-openjdk-amd64")
        if java21.is_dir():
            env["JAVA_HOME"] = str(java21)
        command = [str(sdk / "cmdline-tools/23.0/bin/sdkmanager"), f"--sdk_root={sdk}", *packages]
        print("+", " ".join(command), flush=True)
        subprocess.run(command, env=env, check=True)


def ensure_rust(abi: str, env: dict[str, str]) -> None:
    target = RUST_TARGETS[abi]
    toolchain = WORK / "rustup/toolchains" / f"{RUST_VERSION}-x86_64-unknown-linux-gnu"
    if (toolchain / "lib/rustlib" / target / "lib").is_dir():
        return
    rustup = shutil.which("rustup")
    if not rustup:
        raise RuntimeError("rustup is required to install the workspace-local Rust toolchain")
    command = [rustup, "toolchain", "install", RUST_VERSION, "--profile", "minimal", "--target", target]
    print("+", " ".join(command), flush=True)
    result = subprocess.run(command, cwd=SOURCE, env=env)
    # Some rustup installations report a proxy-path warning after completing
    # installation; verify the requested local artifacts rather than guessing.
    if result.returncode and not (toolchain / "lib/rustlib" / target / "lib").is_dir():
        raise RuntimeError(f"Local Rust installation failed for {target}")


def config(abi: str, sdk: Path, jobs: int) -> tuple[dict[str, str], Path]:
    if not (sdk / "platforms/android-37.2/android.jar").is_file():
        raise RuntimeError(f"SDK lacks platforms/android-37.2/android.jar: {sdk}")
    ndk = WORK / "android-ndk-r30"
    obj = WORK / f"obj-{abi}"
    mozconfig = WORK / f"mozconfig-{abi}"
    mozconfig.write_text("\n".join([
        "ac_add_options --enable-project=mobile/android",
        f"ac_add_options --target={TARGETS[abi]}",
        f"ac_add_options --with-android-ndk={ndk}",
        f"ac_add_options --with-android-sdk={sdk}",
        "ac_add_options --with-android-version=33",
        "ac_add_options --disable-artifact-builds",
        "ac_add_options --disable-debug",
        "ac_add_options --disable-debug-symbols",
        "ac_add_options --disable-lto",
        "ac_add_options --disable-tests",
        "ac_add_options --enable-bootstrap=-android-sdk",
        f"mk_add_options MOZ_OBJDIR={obj}",
        f"mk_add_options MOZ_MAKE_FLAGS=-j{jobs}",
        "",
    ]))
    env = os.environ.copy()
    env.pop("ANDROID_SDK_HOME", None)
    env.update({"MOZBUILD_STATE_PATH": str(WORK / "mozbuild"), "MOZCONFIG": str(mozconfig),
                "ANDROID_NDK_HOME": str(ndk),
                "ANDROID_USER_HOME": str(WORK / "android-user"),
                "GRADLE_USER_HOME": str(WORK / "gradle"),
                "CARGO_HOME": str(WORK / "cargo"), "RUSTUP_HOME": str(WORK / "rustup"),
                "XDG_CACHE_HOME": str(WORK / "cache"), "CARGO_BUILD_JOBS": str(jobs),
                "RUSTUP_TOOLCHAIN": RUST_VERSION, "GRADLE_FLAGS": f"--max-workers={jobs}",
                "MOZ_BUILD_DATE": BUILD_ID})
    return env, mozconfig


def ensure_pinned_buildid(abi: str) -> None:
    obj = WORK / f"obj-{abi}"
    header = obj / "buildid.h"
    if not header.exists() or BUILD_ID in header.read_text():
        return
    print(f"Regenerating stale build ID in {obj}", flush=True)
    # Gecko normally generates this once per object directory for Android.
    # Remove the generator's stamp too, so the next export uses MOZ_BUILD_DATE.
    header.unlink()
    (obj / ".deps/buildid.h.stub").unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("prepare", "configure", "build"), default="build")
    parser.add_argument("--abi", choices=TARGETS, default="x86_64")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--sdk", type=Path, default=WORK / "android-sdk")
    args = parser.parse_args()
    prepare()
    if args.stage == "prepare":
        return 0
    if args.sdk.resolve() == (WORK / "android-sdk").resolve():
        ensure_local_sdk()
    env, mozconfig = config(args.abi, args.sdk.resolve(), args.jobs)
    ensure_rust(args.abi, env)
    ensure_pinned_buildid(args.abi)
    print(f"Using {mozconfig}; output in {WORK / ('obj-' + args.abi)}", flush=True)
    execute(["./mach", "--no-interactive", "configure"], env=env)
    if args.stage == "build":
        build_guarded(["./mach", "--no-interactive", "build", f"-j{args.jobs}"], env, WORK / f"obj-{args.abi}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"Native Gecko build failed: {error}", file=sys.stderr)
        sys.exit(1)
