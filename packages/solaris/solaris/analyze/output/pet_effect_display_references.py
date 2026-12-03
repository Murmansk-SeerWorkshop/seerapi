"""Conditional client display references, explicitly not static ownership."""

from __future__ import annotations

from collections import defaultdict
import json
import sqlite3

from .pet_special_effect_types import (
    EffectResolutionIssue,
    EffectSource,
    SpecialEffectFact,
    SpecialEffectFactAccumulator,
)


def _local_effect(fact: SpecialEffectFact) -> bool:
    return any(
        s.rule
        in (
            'direct_pet_glossary',
            'skill_highlight_exact',
            'soulmark_highlight_exact',
            'soulmark_highlight_status',
        )
        for s in fact.sources
    )


def _corroborated_branch_group(
    connection: sqlite3.Connection,
    status_id: int,
    pet_id: int,
    pet_facts: list[SpecialEffectFact],
    thresholds: dict[int, tuple[int, bool]],
) -> bool:
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE name='special_effect_status_variant'"
    ).fetchone():
        return False
    branches = connection.execute(
        'SELECT variant_value,name,description FROM special_effect_status_variant WHERE status_id=?',
        (status_id,),
    ).fetchall()
    if len(branches) < 2 or len({name for _, name, _ in branches}) != len(branches):
        return False
    applies = False
    for value, name, description in branches:
        threshold = max((key for key in thresholds if key <= value), default=None)
        if threshold is not None and thresholds[threshold] == (pet_id, True):
            applies = True
        named = [fact for fact in pet_facts if fact.name == name]
        if (
            not description
            or len(named) != 1
            or not _local_effect(named[0])
            or (named[0].description or '').strip() != description.strip()
        ):
            return False
    return applies


def _code_evidence(
    connection: sqlite3.Connection,
) -> dict[int, list[tuple[int, str, str, str, str]]]:
    if not connection.execute(
        "SELECT 1 FROM sqlite_temp_master WHERE name='special_effect_client_code_display'"
    ).fetchone():
        return {}
    by_state: dict[int, list[tuple[int, str, str, str, str]]] = defaultdict(list)
    for status_id, pet_id, class_name, dll_hash, method, token in connection.execute(
        'SELECT status_id,pet_id,class_name,dll_hash,method,method_token '
        'FROM special_effect_client_code_display ORDER BY status_id,pet_id'
    ):
        by_state[status_id].append((pet_id, class_name, dll_hash, method, token))
    return by_state


def add_display_references(
    connection: sqlite3.Connection,
    facts: SpecialEffectFactAccumulator,
    issues: list[EffectResolutionIssue],
) -> None:
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE name='special_effect_status_config'"
    ).fetchone():
        return
    code_evidence = _code_evidence(connection)
    for status_id, raw, version in connection.execute(
        'SELECT status_id,config_json,config_version FROM special_effect_status_config ORDER BY status_id'
    ):
        config = json.loads(raw)
        name = str(config.get('dec') or config.get('tips') or '').strip()
        if not name:
            continue
        by_pet = defaultdict(list)
        icon_targets: set[int] = set()
        thresholds: dict[int, tuple[int, bool]] = {}
        for rule in config.get('show_monster', []):
            parts = rule.split('_')
            if len(parts) != 4 or not all(value.isdecimal() for value in parts):
                continue
            value, pet_id, show_icon, show_frame = map(int, parts)
            thresholds.setdefault(value, (pet_id, bool(show_icon or show_frame)))
            if (
                show_icon not in (0, 1)
                or show_frame not in (0, 1)
                or not (show_icon or show_frame)
            ):
                continue
            by_pet[pet_id].append(rule)
            if show_icon:
                icon_targets.add(pet_id)
        references: list[tuple[int, str, dict[str, object]]] = [
            (pet_id, 'client_conditional_display', {'show_monster': rules})
            for pet_id, rules in by_pet.items()
        ]
        # Configured display thresholds take precedence over a code-only predicate.
        if not config.get('show_monster'):
            references.extend(
                (
                    pet_id,
                    'client_code_display',
                    {'dll_hash': dll_hash, 'method': method, 'method_token': token},
                )
                for pet_id, class_name, dll_hash, method, token in code_evidence.get(
                    status_id, ()
                )
                if class_name == config.get('class_name')
            )
        for pet_id, rule, evidence in references:
            if not connection.execute(
                'SELECT 1 FROM pet WHERE id=?', (pet_id,)
            ).fetchone():
                continue
            pet_facts = [fact for fact in facts.facts if fact.pet_id == pet_id]
            matches = [
                f for f in pet_facts if f.status_id == status_id or f.name == name
            ]
            # Frame-only conditions describe a status that already exists. They
            # may corroborate an existing effect, but never create a pet effect.
            if (
                rule == 'client_conditional_display'
                and pet_id not in icon_targets
                and not any(
                    fact.status_id == status_id or _local_effect(fact)
                    for fact in matches
                )
                and not _corroborated_branch_group(
                    connection, status_id, pet_id, pet_facts, thresholds
                )
            ):
                continue
            detail = json.dumps(
                {'config_version': version, **evidence},
                ensure_ascii=False,
                sort_keys=True,
            )
            if len(matches) > 1 or any(
                f.status_id not in (None, status_id) for f in matches
            ):
                issues.append(
                    EffectResolutionIssue(
                        pet_id,
                        name,
                        'status',
                        status_id,
                        'ambiguous_client_display_reference',
                        detail,
                    )
                )
                continue
            facts.add(
                pet_id=pet_id,
                name=name,
                description=str(config.get('des') or '').replace('\\n', '\n') or None,
                status_id=status_id,
                glossary_id=matches[0].glossary_id if matches else None,
                source=EffectSource(
                    'client_status_display',
                    status_id,
                    rule,
                    detail,
                ),
            )


__all__ = ['add_display_references']
