"""Rebuild discovery indexes only from a verified, stable Release snapshot."""

import argparse
import hashlib
import json
import logging
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_mapping_publication import mapping_index_bytes, verify

REPO = 'Murmansk-SeerWorkshop/seerapi'
TAG = 'seerapi-data-latest'
DB = 'seerapi-data.sqlite'
MARKER = 'seerapi-data-verified.sha256'
MAPPING = 'portrait-mappings.json'
SUPPLEMENT = 'jiuqing_supplement.json'
INDEXES = ('portrait-mapping-index.json', 'seer-supplement-index.json')


def snapshot():
    release = json.loads(
        subprocess.check_output(['gh', 'api', f'repos/{REPO}/releases/tags/{TAG}'])
    )
    if release['draft'] or release['tag_name'] != TAG:
        raise ValueError('Unexpected release')
    return release['id'], {
        a['name']: (a['id'], a['digest'], a['size'], a['state'])
        for a in release['assets']
    }


def download(directory, assets, names):
    args = ['gh', 'release', 'download', TAG, '-R', REPO, '-D', str(directory)]
    for name in names:
        args.extend(['-p', name])
    subprocess.run(args, check=True)
    for name in names:
        path = directory / name
        _, digest, size, state = assets[name]
        if (
            state != 'uploaded'
            or path.stat().st_size != size
            or 'sha256:' + hashlib.sha256(path.read_bytes()).hexdigest() != digest
        ):
            raise ValueError(f'Unverified download: {name}')


def generate(root: Path) -> None:
    database = root / DB
    marker = (root / MARKER).read_bytes()
    if marker != (root / (DB + '.sha256')).read_bytes():
        raise ValueError('Inconsistent verification markers')
    digest = marker.decode('ascii').split()[0]
    mapping = root / INDEXES[0]
    mapping.write_bytes(mapping_index_bytes(database, (root / MAPPING).read_bytes()))
    verify(database, root)
    subprocess.run(
        [
            sys.executable,
            str(
                Path(__file__).resolve().parents[1]
                / 'portrait-corrections'
                / 'supplement_index.py'
            ),
            str(database),
            digest,
            '-',
            str(root / SUPPLEMENT),
            f'https://github.com/{REPO}/releases/download/{TAG}',
            str(root / INDEXES[1]),
            '--mapping-index',
            str(mapping),
        ],
        check=True,
    )


def repair(root: Path, *, apply: bool) -> None:
    release, assets = snapshot()
    download(root, assets, (DB, DB + '.sha256', MARKER, MAPPING, SUPPLEMENT))
    generate(root)
    for name in INDEXES:
        path = root / name
        expected = 'sha256:' + hashlib.sha256(path.read_bytes()).hexdigest()
        if name in assets and assets[name][1:] == (
            expected,
            path.stat().st_size,
            'uploaded',
        ):
            logging.info('%s: verified, unchanged', name)
            continue
        if name in assets and (
            assets[name][3] != 'uploaded'
            or not re.fullmatch(r'sha256:[0-9a-f]{64}', assets[name][1] or '')
        ):
            raise ValueError(f'Cannot verify existing index: {name}')
        logging.info('%s: missing or invalid', name)
        if not apply:
            continue
        if snapshot() != (release, assets):
            raise RuntimeError('Release changed before repair')
        subprocess.run(
            ['gh', 'release', 'upload', TAG, '-R', REPO, str(path), '--clobber'],
            check=True,
        )
        current, updated = snapshot()
        assets[name] = updated[name]
        if current != release or updated != assets or updated[name][1] != expected:
            raise RuntimeError('Unexpected release after repair')
        readback = root / 'readback'
        readback.mkdir(exist_ok=True)
        download(readback, updated, [name])
        if (readback / name).read_bytes() != path.read_bytes():
            raise ValueError(f'Readback mismatch: {name}')
        logging.info('%s: repaired and verified', name)
    if snapshot() != (release, assets):
        raise RuntimeError('Release changed during verification')


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    with TemporaryDirectory() as tmp:
        repair(Path(tmp), apply=parser.parse_args().apply)
