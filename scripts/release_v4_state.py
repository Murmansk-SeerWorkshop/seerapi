"""Verify legacy snapshots retained for historical weekly comparison."""

from pathlib import Path
import sqlite3


def verify(path: Path) -> None:
    if not path.is_file():
        raise ValueError('snapshot is missing')
    with sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True) as conn:
        if conn.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise ValueError('invalid snapshot')
        row = conn.execute(
            "SELECT value FROM seerapi_metadata WHERE key='seerapi_schema_contract_version'"
        ).fetchone()
        if row != ('4',):
            raise ValueError(f'incompatible snapshot contract: {row!r}')
