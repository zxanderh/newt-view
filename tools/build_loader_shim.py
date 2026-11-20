#!/usr/bin/env python3
"""Build and inspect a freestanding Android provider loader shim."""
import argparse
import pathlib
import platform
import struct
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
TARGETS = {
    'x86_64': ('x86_64-linux-android', 2, 62),
    'x86': ('i686-linux-android', 1, 3),
    'arm64-v8a': ('aarch64-linux-android', 2, 183),
    'armeabi-v7a': ('armv7a-linux-androideabi', 1, 40),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=pathlib.Path, required=True)
    parser.add_argument('--abi', choices=tuple(TARGETS), default='x86_64')
    parser.add_argument('--ndk', type=pathlib.Path, help='Android NDK root; required for cross compilation')
    parser.add_argument('--api', type=int, default=33)
    args = parser.parse_args()
    if not 33 <= args.api <= 37:
        raise SystemExit('Supported loader API range is 33 through 37')
    triple, elf_class, machine = TARGETS[args.abi]
    if args.ndk is not None:
        compiler = args.ndk / 'toolchains/llvm/prebuilt/linux-x86_64/bin' / f'{triple}{args.api}-clang'
        if platform.system() != 'Linux' or platform.machine() != 'x86_64' or not compiler.is_file():
            raise SystemExit(f'Cannot use Android NDK compiler: {compiler}')
        extra = ['-Wl,-z,max-page-size=16384']
    elif args.abi == 'x86_64' and platform.machine() == 'x86_64':
        compiler, extra = 'gcc', []
    else:
        raise SystemExit('Cross-compilation requires --ndk pointing to the Android NDK')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(compiler), '-shared', '-fPIC', '-nostdlib', '-nostartfiles', '-nodefaultlibs',
        '-fno-stack-protector', '-Wl,--build-id=sha1', '-Wl,--hash-style=both',
        '-Wl,-soname,libgeckowebview_loader.so', *extra, '-o', str(args.output),
        str(ROOT / 'native/loader_shim.c')], check=True)
    data = args.output.read_bytes()
    if data[:6] != b'\x7fELF' + bytes((elf_class, 1)) or struct.unpack_from('<H', data, 18)[0] != machine:
        raise SystemExit(f'Loader shim ELF class/machine does not match {args.abi}')
    dynamic = subprocess.run(['readelf', '-d', str(args.output)], capture_output=True, text=True, check=True).stdout
    if '(NEEDED)' in dynamic:
        raise SystemExit('Freestanding loader unexpectedly links external host libraries')
    symbols = subprocess.run(['readelf', '--dyn-syms', str(args.output)], capture_output=True, text=True, check=True).stdout
    if 'JNI_OnLoad' not in symbols:
        raise SystemExit('Loader shim is missing JNI_OnLoad')
    if args.ndk is not None:
        headers = subprocess.run(['readelf', '-W', '-l', str(args.output)], capture_output=True, text=True, check=True).stdout
        loads = [line.split() for line in headers.splitlines() if line.strip().startswith('LOAD ')]
        if not loads or any(int(fields[-1], 16) < 16384 for fields in loads):
            raise SystemExit('NDK loader requires at least 16 KiB alignment for every LOAD segment')
    print(f'Verified freestanding {args.abi} loader:', args.output)


if __name__ == '__main__':
    main()
