"""Resolve artwork from complete, independently corroborated client branch groups."""

from collections import defaultdict
import json
import sqlite3

from .pet_special_effect_types import (
    ArtworkMatch,
    EffectIcon,
    EffectSource,
    SpecialEffectFact,
)


def _text(value: str) -> str:
    return value.replace('\\n', '\n').replace('\r\n', '\n').strip()


def _shared_marked_sources(facts: list[SpecialEffectFact]) -> set[tuple[str, int]]:
    return set.intersection(
        *(
            {
                (s.kind, s.id)
                for s in f.sources
                if s.rule in ('skill_highlight_exact', 'soulmark_highlight_exact')
            }
            for f in facts
        )
    )


def branch_group_matches(
    connection: sqlite3.Connection, facts: list[SpecialEffectFact]
) -> list[ArtworkMatch]:
    required = (
        'special_effect_status_config',
        'render_asset_manifest',
        'glossaryentrylink',
    )
    tables = {name for (name,) in connection.execute('SELECT name FROM sqlite_master')}
    if not all(name in tables for name in required):
        return []
    if not any(
        column[1] == 'config_version'
        for column in connection.execute(
            'PRAGMA table_info(special_effect_status_config)'
        )
    ):
        return []
    available = {
        key
        for (key,) in connection.execute(
            "SELECT asset_key FROM render_asset_manifest WHERE asset_kind='sign_buff' AND available=1"
        )
    }
    linked: dict[int, set[int]] = defaultdict(set)
    for root, child in connection.execute(
        'SELECT source_id,target_id FROM glossaryentrylink'
    ):
        linked[root].add(child)

    groups: dict[int, dict[str, list[SpecialEffectFact]]] = defaultdict(
        lambda: defaultdict(list)
    )
    glossary_ids: dict[int, dict[str, int]] = defaultdict(dict)
    for f in facts:
        groups[f.pet_id][f.name].append(f)
        if f.glossary_id is not None and any(
            s.rule == 'direct_pet_glossary' for s in f.sources
        ):
            glossary_ids[f.pet_id][f.effect_key] = f.glossary_id

    matches: dict[
        tuple[int, str], list[tuple[SpecialEffectFact, EffectIcon, EffectSource]]
    ] = defaultdict(list)
    for status_id, raw, version in connection.execute(
        'SELECT status_id,config_json,config_version FROM special_effect_status_config ORDER BY status_id'
    ):
        cfg = json.loads(raw)
        if cfg.get('show_monster') or cfg.get('class_name') not in (None, '', '*'):
            continue
        branches = connection.execute(
            'SELECT variant_value,name,description,icon_key FROM special_effect_status_variant '
            'WHERE status_id=? ORDER BY variant_value',
            (status_id,),
        ).fetchall()
        if len(branches) < 2 or len({name for _, name, _, _ in branches}) != len(
            branches
        ):
            continue
        eligible = []
        for pet_id, by_name in groups.items():
            selected: list[SpecialEffectFact] = []
            exact_descriptions = True
            for _, name, description, _ in branches:
                named = by_name.get(name, ())
                if len(named) != 1:
                    break
                fact = named[0]
                if fact.effect_key not in glossary_ids[
                    pet_id
                ] or fact.status_id not in (None, status_id):
                    break
                exact_descriptions &= bool(
                    description
                    and fact.description
                    and _text(fact.description) == _text(description)
                )
                selected.append(fact)
            if len(selected) != len(branches):
                continue
            ids = {glossary_ids[pet_id][f.effect_key] for f in selected}
            roots = sorted(
                root for root in ids if ids - {root} <= linked.get(root, set())
            )
            references = sorted(_shared_marked_sources(selected))
            # A separately marked parent can identify the group by exact official
            # link IDs even when branch descriptions differ between the views.
            parents = (
                by_name.get(cfg.get('dec'), ())
                if isinstance(cfg.get('dec'), str)
                else ()
            )
            parent_id = None
            if len(parents) == 1 and len(branches) >= 3:
                parent = parents[0]
                if (
                    parent.glossary_id is not None
                    and parent.glossary_id not in ids
                    and parent.status_id in (None, status_id)
                    and linked.get(parent.glossary_id) == ids
                    and _shared_marked_sources([parent])
                ):
                    parent_id = parent.glossary_id
            if parent_id is None and not (exact_descriptions and (roots or references)):
                continue
            eligible.append(
                (pet_id, selected, sorted(ids), roots, references, parent_id)
            )
        if len(eligible) != 1:
            continue
        pet_id, selected, ids, roots, references, parent_id = eligible[0]
        # These are static profile illustrations, not a change to battle dispatch.
        use_preview_set = not cfg.get('sp_icon') and all(
            key == str(status_id) and f'{status_id}_{value}' in available
            for value, _, _, key in branches
        )
        for (value, _, _, key), fact in zip(branches, selected, strict=True):
            preview_key = f'{status_id}_{value}' if use_preview_set else key
            detail = json.dumps(
                {
                    'config_version': version,
                    'glossary_ids': ids,
                    'glossary_roots': roots,
                    'marked_references': references,
                    'marked_parent_glossary_id': parent_id,
                    'state_value': value,
                    'icon_key': preview_key,
                    'battle_icon_key': key,
                },
                sort_keys=True,
            )
            matches[pet_id, fact.effect_key].append(
                (
                    fact,
                    EffectIcon('sign_buff', preview_key, status_id, value),
                    EffectSource(
                        'client_status_variant',
                        status_id,
                        'client_branch_group_artwork',
                        detail,
                    ),
                )
            )

    # Keep existing direct mappings and reject ambiguity even when only one candidate has art.
    result = []
    for choices in matches.values():
        if len(choices) == 1:
            fact, icon, source = choices[0]
            if icon.key in available:
                result.append(ArtworkMatch(fact, icon, source.rule, source))
    return result
