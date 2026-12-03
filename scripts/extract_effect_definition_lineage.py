"""Build a pinned, reproducible index of historical Flash effect definitions."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

COMMIT = '41199aaf6e5ccc146fc04142755cb4e99c611eb5'
FILES = {
    'flash/config.xml.EffectDesXmlInfo.xml': {
        'git_blob_sha1': '1ef41cc89516279cef9352cdd26fb96c41fd2bad',
        'sha256': '8b58e500b8c94c0875963a38d9fd15310575377fdb8dd62728a6160737ec0601',
    },
    'flash/config.xml.SignIconXmlInfo.xml': {
        'git_blob_sha1': 'c6d09718006b12db07bcc9ea93b3a41ef647ff04',
        'sha256': 'e1cbfef964fd4c0bf7a2d5bfd16552bf63c45a69376d4495e159f18f9162c437',
    },
}
OUTPUT = (
    Path(__file__).resolve().parents[1]
    / 'packages/solaris/solaris/analyze/output'
    / 'data/effect_definition_lineage_flash_41199aa.json'
)


def verified_sources(repo: Path) -> list[bytes]:
    """Read immutable local Git objects; verify commit, object IDs and content."""

    def git(*args: str) -> bytes:
        return subprocess.check_output(['git', '-C', str(repo), *args])

    if git('rev-parse', f'{COMMIT}^{{commit}}').strip().decode('ascii') != COMMIT:
        raise ValueError('unexpected source commit')
    result = []
    for path, expected in FILES.items():
        data = git('show', f'{COMMIT}:{path}')
        blob = hashlib.sha1(
            b'blob ' + str(len(data)).encode() + b'\0' + data
        ).hexdigest()
        if (
            blob != expected['git_blob_sha1']
            or hashlib.sha256(data).hexdigest() != expected['sha256']
        ):
            raise ValueError(f'source hash mismatch: {path}')
        result.append(data)
    return result


def extract_rows(glossary_xml: bytes, status_xml: bytes) -> list[dict]:
    """Compare complete XML-decoded UTF-8 values without fuzzy normalization."""
    glossary = [e.attrib for e in ET.fromstring(glossary_xml).iter('item')]
    statuses = [e.attrib for e in ET.fromstring(status_xml).iter('item')]
    g_names = Counter(x.get('kinddes', '') for x in glossary)
    g_defs = Counter(x.get('desc', '') for x in glossary)
    s_names = Counter(x.get('dec', '') for x in statuses)
    s_defs = Counter(x.get('Des', '') for x in statuses)
    by_name = {x.get('dec', ''): x for x in statuses if s_names[x.get('dec', '')] == 1}
    rows = []
    for g in glossary:
        name, definition, pets = (
            g.get('kinddes', ''),
            g.get('desc', ''),
            g.get('monster', ''),
        )
        if (
            not name.strip()
            or not definition.strip()
            or not re.fullmatch(r'[1-9][0-9]*(?:,[1-9][0-9]*)*', pets)
        ):
            continue
        if (
            g_names[name] != 1
            or g_defs[definition] != 1
            or s_names[name] != 1
            or s_defs[definition] != 1
        ):
            continue
        s = by_name[name]
        if definition.encode('utf-8') != s.get('Des', '').encode('utf-8'):
            continue
        if s.get('className') != '*' or any(
            s.get(k, '')
            for k in (
                'spDes',
                'SpDes',
                'spicon',
                'sptips',
                'showmonster',
                'frame',
                'showtime',
            )
        ):
            continue
        if not re.fullmatch(r'[1-9][0-9]*', g.get('id', '')) or not re.fullmatch(
            r'[1-9][0-9]*', s.get('id', '')
        ):
            continue
        pet_ids = [int(p) for p in pets.split(',')]
        if len(pet_ids) != len(set(pet_ids)):
            continue
        rows.extend(
            {
                'glossary_id': int(g['id']),
                'pet_id': pet,
                'status_id': int(s['id']),
                'name': name,
                'definition': definition,
            }
            for pet in pet_ids
        )
    return sorted(rows, key=lambda x: (x['glossary_id'], x['pet_id'], x['status_id']))


def build(repo: Path) -> dict:
    glossary, statuses = verified_sources(repo)
    return {
        'origin': {'commit': COMMIT, 'files': FILES},
        'rows': extract_rows(glossary, statuses),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config-sources', required=True, type=Path)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = (
        json.dumps(build(args.config_sources), ensure_ascii=False, indent=2) + '\n'
    ).encode('utf-8')
    if args.check:
        if args.output.read_bytes() != data:
            raise SystemExit('lineage artifact differs from verified sources')
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(data)


if __name__ == '__main__':
    main()
