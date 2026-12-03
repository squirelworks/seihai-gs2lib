#!/usr/bin/env python3
"""Build/run an external consumer against a temporary staged installation only."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


def cleanup_temporary(temporary):
    delays = (0.1, 0.2, 0.4, 0.8, 1.6)
    for attempt in range(len(delays) + 1):
        try:
            temporary.cleanup()
            return
        except PermissionError as error:
            if getattr(error, 'winerror', None) not in (5, 32) or attempt == len(delays):
                raise
            time.sleep(delays[attempt])


@contextmanager
def staged_directory():
    temporary = tempfile.TemporaryDirectory(prefix='gs2lib-installed-')
    try:
        yield temporary.name
    finally:
        cleanup_temporary(temporary)


def run(args):
    # Configure-time compiler probes can also launch persistent MSBuild nodes.
    environment = os.environ.copy()
    environment['MSBUILDDISABLENODEREUSE'] = '1'
    subprocess.run([str(x) for x in args], check=True, env=environment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', required=True, type=Path)
    parser.add_argument('--config', default='Debug')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    build = args.build.resolve()
    cache = {}
    for line in (build / 'CMakeCache.txt').read_text(encoding='utf-8').splitlines():
        if '=' in line and ':' in line.split('=', 1)[0] and not line.startswith('//'):
            key, value = line.split('=', 1)
            cache[key.split(':', 1)[0]] = value
    home = cache.get('CMAKE_HOME_DIRECTORY')
    if not home or Path(home).resolve() != root:
        raise RuntimeError('Build cache does not belong to this source checkout')
    with staged_directory() as temporary:
        work = Path(temporary)
        stage = work / 'stage'
        install_dirs = {}
        for key, default in (('CMAKE_INSTALL_LIBDIR', 'lib'),
                             ('CMAKE_INSTALL_INCLUDEDIR', 'include')):
            value = cache.get(key, default)
            path = Path(value)
            if (not value or path.is_absolute()
                    or not (stage / path).resolve().is_relative_to(stage.resolve())):
                raise RuntimeError(f'{key} must stay within the staged prefix')
            install_dirs[key] = value
        source = work / 'consumer-source'
        consumer = work / 'consumer-build'
        shutil.copytree(root / 'tests' / 'install-consumer', source)
        run(['cmake', '--install', build, '--prefix', stage, '--config', args.config])
        configure = ['cmake', '-S', source, '-B', consumer,
                     '-G', cache['CMAKE_GENERATOR'],
                     f'-DGS2LIB_STAGE={stage}', f'-DGS2LIB_CONFIG={args.config}',
                     f'-DGS2LIB_STAGE_LIBDIR={install_dirs["CMAKE_INSTALL_LIBDIR"]}',
                     f'-DGS2LIB_STAGE_INCLUDEDIR={install_dirs["CMAKE_INSTALL_INCLUDEDIR"]}',
                     f'-DCMAKE_BUILD_TYPE={args.config}',
                     f'-DCMAKE_IGNORE_PATH={root / "include"}']
        for key in ('CMAKE_CXX_COMPILER', 'CMAKE_TOOLCHAIN_FILE', 'VCPKG_TARGET_TRIPLET',
                    'VCPKG_INSTALLED_DIR', 'CMAKE_GENERATOR_PLATFORM', 'CMAKE_GENERATOR_TOOLSET',
                    'BZIP2_INCLUDE_DIR', 'BZIP2_LIBRARY_DEBUG', 'BZIP2_LIBRARY_RELEASE',
                    'ZLIB_INCLUDE_DIR', 'ZLIB_LIBRARY_DEBUG', 'ZLIB_LIBRARY_RELEASE'):
            if cache.get(key) and not cache[key].endswith("-NOTFOUND"):
                configure.append(f'-D{key}={cache[key]}')
        # Dependencies are already installed by the parent build. Do not start a manifest installation.
        configure.append('-DVCPKG_MANIFEST_MODE=OFF')
        run(configure)
        run(['cmake', '--build', consumer, '--config', args.config])
        run(['ctest', '--test-dir', consumer, '-C', args.config, '--output-on-failure'])


if __name__ == '__main__':
    main()

