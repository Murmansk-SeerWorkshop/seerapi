"""Verify v4 snapshots for temporary weekly comparison, never for publication."""

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3

try:
    from .maintenance_baseline import baseline_boundary
    from .new_content_index_release import _load_previous_state
    from .release_contract import schema_fingerprint
    from .release_v4_state import verify
except ImportError:
    from maintenance_baseline import baseline_boundary
    from new_content_index_release import _load_previous_state
    from release_contract import schema_fingerprint
    from release_v4_state import verify


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_comparison(path: Path) -> None:
    verify(path)
    with sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True) as conn:
        metadata = dict(conn.execute('SELECT key, value FROM seerapi_metadata'))
        tables = tuple(
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        )
        if (
            metadata.get('update_cycle_status') != 'ready'
            or json.loads(metadata.get('seerapi_schema_tables', '[]')) != list(tables)
            or metadata.get('seerapi_schema_fingerprint')
            != schema_fingerprint(conn, tables)
        ):
            raise ValueError('v4 comparison schema or cycle is not verified')
    previous = _load_previous_state(path)
    if (
        previous is None
        or not previous.baseline_established
        or not previous.source_items
    ):
        raise ValueError('v4 comparison has no established weekly history')


def verify_baseline(path: Path, checksum: Path, binding_path: Path, cycle: str) -> None:
    boundary = baseline_boundary(cycle)
    binding = json.loads(binding_path.read_text(encoding='utf-8'))
    parts = checksum.read_text(encoding='ascii').split()
    actual = digest(path)
    if (
        parts != [actual, path.name]
        or binding.get('sha256') != actual
        or binding.get('asset') != path.name
        or binding.get('update_cycle_id') != boundary.date().isoformat()
        or binding.get('cutoff') != boundary.isoformat()
    ):
        raise ValueError('v4 baseline binding mismatch')
    verify_comparison(path)
    with sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True) as conn:
        row = conn.execute(
            'SELECT generated_at FROM new_content_release WHERE id=1'
        ).fetchone()
    stamp = datetime.fromisoformat(str(row[0])) if row else None
    if (
        stamp is None
        or stamp.tzinfo is None
        or stamp >= boundary
        or binding.get('generated_at') != stamp.isoformat()
    ):
        raise ValueError('v4 baseline is not bound to a pre-maintenance snapshot')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('previous', type=Path)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('checksum', type=Path)
    parser.add_argument('binding', type=Path)
    parser.add_argument('cycle')
    args = parser.parse_args()
    verify_comparison(args.previous)
    verify_baseline(args.baseline, args.checksum, args.binding, args.cycle)
