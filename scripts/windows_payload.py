"""Select runtime files and verify Windows portable builds without running the EXE."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import zipfile

import certifi

from server.windows_paths import valid_component


RUNTIME = (
    'server/canvas/editor.zip',
    'server/prompts/asset-prompt-templates.json',
    'server/prompts/h3-director-storyboard-skill-zh.txt',
    'server/prompts/user-live-action-h3-v5.txt',
    'dist/index.html', 'dist/InfiniteCanvas-LICENSE.txt',
    'dist/assets/brand-mark.png', 'dist/assets/project-reel.svg',
)
PRIVATE = {'asset-library.json', 'sync-device.json', 'local_test_entry.py', 'credentials.json',
           'operator.key', 'generated', 'backups', 'node_modules', 'mingyan.sqlite3-wal',
           'mingyan.sqlite3-shm', 'mingyan.sqlite3-journal', '.env', '.git', '.venv', '.mingyan-ai'}
EXE = 'MingyanAI.exe'


def checked_name(name, path=None):
    # PyInstaller bundles httpx's public trust store. Keep all other PEMs blocked.
    if name == '_internal/certifi/cacert.pem' and path is not None:
        if not stat.S_ISREG(path.lstat().st_mode) or digest(path) != digest(Path(certifi.where())):
            raise ValueError('Unexpected certifi CA bundle')
        return name
    for part in name.split('/'):
        if (not valid_component(part) or '$' in part
                or part.casefold() in PRIVATE or part.lower().startswith('.env.')
                or part.lower().endswith(('.db', '.sqlite', '.sqlite3', '.pem', '.pfx', '.key', '.map'))):
            raise ValueError(f'Windows build disallowed path: {name}')
    return name


def entries(root):
    seen = set()

    def visit(path):
        meta = path.lstat()
        if stat.S_ISLNK(meta.st_mode) or getattr(meta, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f'Unexpected link: {path.name}')
        if path != root:
            name = checked_name(path.relative_to(root).as_posix(), path)
            if name.casefold() in seen:
                raise ValueError(f'Windows path collision: {name}')
            seen.add(name.casefold())
        if stat.S_ISDIR(meta.st_mode):
            for child in sorted(path.iterdir()):
                yield from visit(child)
        elif stat.S_ISREG(meta.st_mode) and path != root:
            yield name, path
        else:
            raise ValueError(f'Unexpected build entry: {path.name}')

    return dict(visit(root))


def runtime_files(root):
    files = {key: root / key for key in RUNTIME}
    for key, path in files.items():
        if (not path.is_file() or path.is_symlink() or not path.stat().st_size
                or path.resolve() != root.resolve() / key):
            raise ValueError(f'Required runtime file is missing or linked: {key}')
    for name, path in entries(root / 'dist').items():
        key = 'dist/' + name
        if key not in files and not re.fullmatch(r'assets/[\w-]+-[\w-]{8}\.(css|js)', name):
            raise ValueError(f'Unexpected frontend artifact: {name}')
        files[key] = path
    index = files['dist/index.html'].read_text('utf-8')
    links = re.findall(r'(?:href|src)="/(assets/[^"]+)"', index)
    if not any(link.endswith('.js') for link in links) or any('dist/' + v not in files for v in links):
        raise ValueError('Frontend index is incomplete')
    with zipfile.ZipFile(files['server/canvas/editor.zip']) as z:
        if not {'studio/index.html', 'classic/index.html'} <= set(z.namelist()) or z.testzip():
            raise ValueError('Both offline canvas editions are required')
    return files


def sha256(stream):
    return hashlib.file_digest(stream, 'sha256').digest()


def digest(path):
    with path.open('rb') as stream:
        return sha256(stream)


def inventory(root, source, build_id):
    files = entries(root)
    for name in files:
        if name not in (EXE, 'WindowsBuild.json') and not name.startswith('_internal/'):
            raise ValueError(f'Unexpected portable file: {name}')
    if EXE not in files or not any(re.fullmatch(r'_internal/imageio_ffmpeg/binaries/ffmpeg[^/]*\.exe', n, re.I) for n in files):
        raise ValueError('Missing EXE or packaged FFmpeg')
    metadata = json.loads(files['WindowsBuild.json'].read_text('utf-8-sig'))
    if (metadata.get('buildId') != build_id or metadata.get('platform') != 'windows-x64'
            or metadata.get('testBuild') is not True):
        raise ValueError('Unexpected build identity')
    runtime = runtime_files(source)
    payload = {n.removeprefix('_internal/'): path for n, path in files.items()
               if n.startswith(('_internal/server/', '_internal/dist/'))}
    if runtime.keys() != payload.keys() or any(digest(payload[n]) != digest(path) for n, path in runtime.items()):
        raise ValueError('Packaged runtime differs from the approved source build')
    return files


def uninstall_list(files, destination):
    # No recursive deletion. Preserve files the user added, even under _internal.
    directories, lines = set(), []
    for name in sorted(files):
        name = checked_name(name, files[name])
        if name == EXE:
            continue  # The uninstaller checks for a running EXE before deleting anything else.
        parts = name.split('/')
        directories.update('/'.join(parts[:i]) for i in range(1, len(parts)))
        lines.append('Delete "$INSTDIR\\' + name.replace('/', '\\') + '"')
    for name in sorted(directories, key=lambda v: (-v.count('/'), v)):
        lines.append('RMDir "$INSTDIR\\' + name.replace('/', '\\') + '"')
    destination.write_text('\n'.join(lines) + '\n', encoding='utf-8-sig')


def verify_archive(files, archive):
    expected = {'MingyanAI/' + name: path for name, path in files.items()}
    with zipfile.ZipFile(archive) as z:
        if len(z.namelist()) != len(expected) or set(z.namelist()) != expected.keys():
            raise ValueError('Portable archive entry mismatch')
        for name, path in expected.items():
            with z.open(name) as stream:
                if sha256(stream) != digest(path):
                    raise ValueError(f'Archive content differs: {name}')


def package(root, source, build_id, archive, uninstall):
    files = inventory(root, source, build_id)
    uninstall_list(files, uninstall)
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED) as z:
        for name, path in files.items():
            z.write(path, 'MingyanAI/' + name)
    verify_archive(files, archive)
    print(f'Windows portable verified: {len(files)} files, SHA-256 {digest(archive).hex()}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('build_id')
    parser.add_argument('archive', type=Path)
    parser.add_argument('uninstall', type=Path)
    args = parser.parse_args()
    package(args.root, Path(__file__).resolve().parents[1], args.build_id, args.archive, args.uninstall)
