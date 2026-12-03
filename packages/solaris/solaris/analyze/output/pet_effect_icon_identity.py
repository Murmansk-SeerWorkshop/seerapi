"""Assign icons only through official IDs, never through effect descriptions."""

from __future__ import annotations

from collections.abc import Iterable
import json
import sqlite3

from .pet_special_effect_types import (
    ArtworkMatch,
    EffectIcon,
    EffectResolutionIssue,
    EffectSource,
    SpecialEffectFact,
    SpecialEffectFactAccumulator,
)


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


def glossary_icon_matches(
    connection: sqlite3.Connection,
    facts: Iterable[SpecialEffectFact],
) -> list[ArtworkMatch]:
    has_table = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE name='special_effect_glossary_icon'"
    ).fetchone()
    icons = (
        dict(
            connection.execute(
                'SELECT glossary_id,icon_id FROM special_effect_glossary_icon'
            )
        )
        if has_table
        else {}
    )
    matches = []
    for fact in facts:
        icon = icons.get(fact.glossary_id, 0)
        if icon > 0:
            matches.append(
                ArtworkMatch(
                    fact, EffectIcon('abnormal', str(icon)), 'official_glossary_icon'
                )
            )
    return matches


def direct_icon_matches(
    connection: sqlite3.Connection,
    facts: SpecialEffectFactAccumulator,
    issues: list[EffectResolutionIssue],
) -> list[ArtworkMatch]:
    matches = glossary_icon_matches(connection, facts.facts)
    for fact in facts.facts:
        if fact.status_id is not None:
            matches.append(
                ArtworkMatch(
                    fact,
                    EffectIcon('sign_buff', str(fact.status_id), fact.status_id),
                    'confirmed_status_icon',
                )
            )
    has_variants = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE name='special_effect_status_variant'"
    ).fetchone()
    if not has_variants:
        return matches
    for fact in facts.facts:
        if fact.status_id is not None:
            continue
        same_name = [
            f for f in facts.facts if f.pet_id == fact.pet_id and f.name == fact.name
        ]
        if len(same_name) != 1:
            continue
        confirmed = {
            f.status_id: f
            for f in facts.facts
            if f.pet_id == fact.pet_id and f.status_id is not None
        }
        candidates = [
            (sid, value, key)
            for sid, value, key in connection.execute(
                'SELECT status_id,variant_value,icon_key FROM special_effect_status_variant WHERE name=?',
                (fact.name,),
            )
            if sid in confirmed
            and _branch_reference_applies(
                connection, confirmed[sid], fact.pet_id, value
            )
        ]
        if len(candidates) == 1:
            status_id, value, key = candidates[0]
            source = EffectSource(
                'client_status_variant',
                status_id,
                'client_variant_display_reference',
                json.dumps({'state_value': value, 'icon_key': key}, sort_keys=True),
            )
            matches.append(
                ArtworkMatch(
                    fact,
                    EffectIcon('sign_buff', key, status_id, value),
                    source.rule,
                    source,
                )
            )
        elif candidates:
            for status_id, value, key in candidates:
                issues.append(
                    EffectResolutionIssue(
                        fact.pet_id,
                        fact.name,
                        'status_variant',
                        status_id,
                        'ambiguous_client_variant_reference',
                        json.dumps(
                            {'state_value': value, 'icon_key': key}, sort_keys=True
                        ),
                    )
                )

    return matches


__all__ = ['direct_icon_matches']
