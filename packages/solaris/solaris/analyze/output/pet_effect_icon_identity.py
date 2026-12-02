"""Scope client status branch references to their owning pet."""

import json
import sqlite3

from .pet_special_effect_types import SpecialEffectFact


def _branch_reference_applies(
    connection: sqlite3.Connection, state: SpecialEffectFact, pet_id: int, value: int
) -> bool:
    if not any(source.kind == 'client_status_display' for source in state.sources):
        return True
    if any(source.kind == 'pet_effect_panel' for source in state.sources):
        return True
    row = connection.execute(
        'SELECT config_json FROM special_effect_status_config WHERE status_id=?',
        (state.status_id,),
    ).fetchone()
    if row is None:
        return False
    thresholds = {}
    for raw in json.loads(row[0]).get('show_monster', []):
        parts = raw.split('_')
        if len(parts) == 4 and all(part.isdecimal() for part in parts):
            key, target, icon, frame = map(int, parts)
            thresholds.setdefault(key, (target, icon, frame))
    applicable = [key for key in thresholds if key <= value]
    if not applicable:
        return False
    target, icon, frame = thresholds[max(applicable)]
    return target == pet_id and bool(icon or frame)
