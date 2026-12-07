"""Package the native plugin: dist/StrikeLines-<version>-<arch>.zip per built architecture.

    python tools/build_plugin.py            package the DLLs already built
    python tools/build_plugin.py --build    build x64 and x86 with Visual Studio 2022 first

Each zip holds StrikeLines.dll at its root (what Notepad++'s Plugins Admin
installs into plugins\\StrikeLines) and the LICENSE. Before packaging, every DLL
is checked: its machine type matches the architecture and its file version is
the version in plugin/src/version.h. The sha256 printed for each zip is the "id"
of its Plugins Admin entry. An arm64 DLL is packaged when one is found at
plugin/build/arm64/Release (the GitHub Actions build makes it).
"""
import argparse
import ctypes
import hashlib
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / 'plugin'
DIST = ROOT / 'dist'
STAMP = (2026, 1, 1, 0, 0, 0)        # fixed date inside the zip: same files, same zip
MACHINES = {'x64': 0x8664, 'x86': 0x014C, 'arm64': 0xAA64}
CMAKE_ARCH = {'x64': 'x64', 'x86': 'Win32', 'arm64': 'ARM64'}
VSWHERE = Path(r'C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe')


class PackageError(Exception):
    pass


def version():
    text = (PLUGIN / 'src' / 'version.h').read_text(encoding='utf-8')
    parts = [re.search(r'#define STRIKELINES_VERSION_{0} (\d+)'.format(k), text) for k in ('MAJOR', 'MINOR', 'PATCH')]
    if not all(parts):
        raise PackageError('version numbers not found in version.h')
    v = '.'.join(m.group(1) for m in parts)
    m = re.search(r'#define STRIKELINES_VERSION_STR "([^"]+)"', text)
    if not m or m.group(1) != v:
        raise PackageError('STRIKELINES_VERSION_STR does not match the version numbers')
    return v


def pe_machine(data):
    if data[:2] != b'MZ':
        raise PackageError('not a PE file')
    pe = int.from_bytes(data[0x3C:0x40], 'little')
    if data[pe:pe + 4] != b'PE\0\0':
        raise PackageError('no PE header')
    return int.from_bytes(data[pe + 4:pe + 6], 'little')


def file_version(path):
    """The fixed FileVersion of a DLL as 'a.b.c.d'."""
    ver = ctypes.WinDLL('version')
    size = ver.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        raise PackageError('no version resource in ' + str(path))
    buf = ctypes.create_string_buffer(size)
    if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
        raise PackageError('version resource unreadable in ' + str(path))
    ptr, n = ctypes.c_void_p(), ctypes.c_uint()
    if not ver.VerQueryValueW(buf, '\\', ctypes.byref(ptr), ctypes.byref(n)):
        raise PackageError('no fixed version info in ' + str(path))
    fixed = (ctypes.c_uint32 * 13).from_address(ptr.value)
    if fixed[0] != 0xFEEF04BD:
        raise PackageError('bad fixed version info in ' + str(path))
    ms, ls = fixed[2], fixed[3]
    return '{0}.{1}.{2}.{3}'.format(ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)


def cmake():
    install = subprocess.run([str(VSWHERE), '-latest', '-products', '*', '-property', 'installationPath'],
                             capture_output=True, text=True, check=True).stdout.strip()
    exe = Path(install) / 'Common7' / 'IDE' / 'CommonExtensions' / 'Microsoft' / 'CMake' / 'CMake' / 'bin' / 'cmake.exe'
    if not exe.exists():
        raise PackageError('CMake from Visual Studio not found at ' + str(exe))
    return str(exe)


def build(archs):
    exe = cmake()
    for arch in archs:
        out = PLUGIN / 'build' / arch
        subprocess.run([exe, '-S', str(PLUGIN), '-B', str(out), '-G', 'Visual Studio 17 2022', '-A', CMAKE_ARCH[arch]],
                       check=True)
        subprocess.run([exe, '--build', str(out), '--config', 'Release'], check=True)


def package(arch, v):
    dll = PLUGIN / 'build' / arch / 'Release' / 'StrikeLines.dll'
    data = dll.read_bytes()
    if pe_machine(data) != MACHINES[arch]:
        raise PackageError('{0}: machine {1:#x}, expected {2:#x}'.format(dll, pe_machine(data), MACHINES[arch]))
    want = v + '.0' * (3 - v.count('.'))
    got = file_version(dll)
    if got != want:
        raise PackageError('{0}: file version {1}, expected {2}'.format(dll, got, want))
    DIST.mkdir(parents=True, exist_ok=True)
    name = 'StrikeLines-{0}-{1}.zip'.format(v, arch)
    path = DIST / name
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for arcname, payload in (('StrikeLines.dll', data), ('LICENSE', (ROOT / 'LICENSE').read_bytes())):
            info = zipfile.ZipInfo(arcname, STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, payload)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return name, digest, len(data)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--build', action='store_true', help='build x64 and x86 first')
    args = ap.parse_args()
    try:
        v = version()
        if args.build:
            build(['x64', 'x86'])
        rows = []
        for arch in ('x64', 'x86', 'arm64'):
            if (PLUGIN / 'build' / arch / 'Release' / 'StrikeLines.dll').exists():
                rows.append((arch,) + package(arch, v))
        if not rows:
            raise PackageError('no built DLL found under plugin/build (run with --build)')
    except (PackageError, subprocess.CalledProcessError, OSError) as e:
        print('error:', e)
        return 1
    lines = []
    for arch, name, digest, size in rows:
        print('{0:6} dist/{1}  DLL {2:,} bytes  sha256 {3}'.format(arch, name, size, digest))
        lines.append('{0}  {1}'.format(digest, name))
    (DIST / 'plugin_sha256.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
