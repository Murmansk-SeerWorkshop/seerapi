"""Exclude structured pet-effect facts from the clean build's input copy."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import sqlite3

EFFECT_TABLES = frozenset(
    {
        'pet_effect_panel',
        'special_effect_glossary_icon',
        'special_effect_status_display_rule',
        'special_effect_status_config',
    }
)
EFFECT_METADATA = (
    'pet_effect_association_contract',
    'pet_special_effect_count',
    'pet_special_effect_issue_count',
    'pet_special_effect_source_count',
)


def remove_structured_pet_effects(connection: sqlite3.Connection) -> None:
    tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    for name in sorted(tables):
        if name.startswith('pet_special_effect') or name in EFFECT_TABLES:
            quoted = name.replace('"', '""')
            connection.execute(f'DROP TABLE "{quoted}"')
    if 'seerapi_metadata' in tables:
        connection.executemany(
            'DELETE FROM seerapi_metadata WHERE key=?',
            [(key,) for key in EFFECT_METADATA],
        )
