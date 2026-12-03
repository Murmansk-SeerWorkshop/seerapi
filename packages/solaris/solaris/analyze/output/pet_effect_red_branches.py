"""Group corroborated red glossary references into client status branches."""

from collections import defaultdict
import json
import re
import sqlite3

from .pet_special_effect_types import (
    EffectIcon,
    EffectSource,
    SpecialEffectFactAccumulator,
)


def add_red_branch_groups(
    connection: sqlite3.Connection, facts: SpecialEffectFactAccumulator
) -> None:
    # Import lazily: the enumerator reuses the established source readers.
    from .pet_effect_red_terms import iter_red_terms

    tables = {row[0] for row in connection.execute('SELECT name FROM sqlite_master')}
    if (
        not {
            'special_effect_status_config',
            'special_effect_status_variant',
            'render_asset_manifest',
        }
        <= tables
    ):
        return
    glossary = {
        int(i): (str(n or '').strip(), str(d or '').strip())
        for i, n, d in connection.execute('SELECT id,name,desc FROM glossary_entry')
    }
    glossary_by_name = defaultdict(list)
    for gid, (name, description) in glossary.items():
        if description:
            glossary_by_name[name].append(gid)
    terms = defaultdict(list)
    existing_glossaries = {
        (f.pet_id, f.glossary_id): f for f in facts.facts if f.glossary_id is not None
    }
    for term in iter_red_terms(connection):
        if term.pet_id is not None and term.glossary_id is not None:
            terms[term.pet_id, term.source_kind, term.source_id].append(term)
            existing = existing_glossaries.get((term.pet_id, term.glossary_id))
            if existing is not None:
                rule = (
                    'skill_highlight_exact'
                    if term.source_kind == 'skill'
                    else 'soulmark_highlight_exact'
                )
                existing.sources.add(
                    EffectSource(
                        term.source_kind, term.source_id, rule, term.source_name or None
                    )
                )
    available = {
        str(k)
        for (k,) in connection.execute(
            "SELECT asset_key FROM render_asset_manifest WHERE asset_kind='sign_buff' AND available=1"
        )
    }
    candidates = defaultdict(list)
    transition_evidence = {}
    established = {
        (f.pet_id, f.status_id): f for f in facts.facts if f.status_id is not None
    }
    verified = defaultdict(list)
    for fact in facts.facts:
        for source in tuple(fact.sources):
            if (
                source.rule
                not in (
                    'client_branch_group_artwork',
                    'client_variant_display_reference',
                )
                or not source.detail
            ):
                continue
            detail = json.loads(source.detail)
            value = detail.get('state_value')
            if (
                isinstance(value, int)
                and not isinstance(value, bool)
                and fact.status_id in (None, source.id)
            ):
                verified[fact.pet_id, source.id].append(
                    (fact, value, detail.get('marked_parent_glossary_id'))
                )
    fact_parents = defaultdict(set)
    for (pet, status_id), members in verified.items():
        for fact, _, _ in members:
            fact_parents[pet, id(fact)].add(status_id)
    parent_keys = {}
    for (pet, status_id), members in verified.items():
        unique = {(id(fact), value) for fact, value, _ in members}
        if len(unique) < 2 or len({value for _, value in unique}) != len(unique):
            continue
        if any(len(fact_parents[pet, id(fact)]) != 1 for fact, _, _ in members):
            continue
        config = connection.execute(
            'SELECT config_json,config_version FROM special_effect_status_config WHERE status_id=?',
            (status_id,),
        ).fetchone()
        if config is None:
            continue
        name = str(json.loads(config[0]).get('dec') or '').strip()
        if not name:
            continue
        parent = established.get((pet, status_id))
        parent_ids = {parent_id for _, _, parent_id in members}
        if parent is None and len(parent_ids) == 1:
            parent_id = next(iter(parent_ids))
            if isinstance(parent_id, int) and not isinstance(parent_id, bool):
                candidate = existing_glossaries.get((pet, parent_id))
                if (
                    candidate is not None
                    and candidate.status_id in (None, status_id)
                    and candidate.description
                    and all(
                        fact.name in candidate.description for fact, _, _ in members
                    )
                ):
                    parent = candidate
                    parent_keys[pet, status_id] = candidate.effect_key
        if parent is None:
            parent = facts.add(
                pet_id=pet,
                name=name,
                description=None,
                status_id=status_id,
                source=EffectSource(
                    'status_branch_group',
                    status_id,
                    'verified_red_branch_container',
                    str(config[1]),
                ),
            )
        established[pet, status_id] = parent
        for fact, value, _ in members:
            detail = {'variant_value': value}
            if (pet, status_id) in parent_keys:
                detail['parent_effect_key'] = parent_keys[pet, status_id]
            fact.sources.add(
                EffectSource(
                    'status_branch_parent',
                    status_id,
                    'verified_red_branch_member',
                    json.dumps(detail, sort_keys=True),
                )
            )
    for status_id, raw, version in connection.execute(
        'SELECT status_id,config_json,config_version FROM special_effect_status_config ORDER BY status_id'
    ):
        cfg = json.loads(raw)
        if cfg.get('show_monster') or cfg.get('class_name') not in (None, '', '*'):
            continue
        name = str(cfg.get('dec') or '').strip()
        if not name:
            continue
        branches = connection.execute(
            'SELECT variant_value,name,description,icon_key FROM special_effect_status_variant WHERE status_id=? ORDER BY variant_value',
            (status_id,),
        ).fetchall()
        if len(branches) < 2 or len({row[1] for row in branches}) != len(branches):
            continue
        for (pet, kind, source_id), entries in terms.items():
            selected = {}
            for term in entries:
                gid = term.glossary_id
                if gid is None or gid not in glossary:
                    continue
                label, description = glossary[gid]
                matching = [
                    b
                    for b in branches
                    if b[1] == label
                    and str(b[2] or '').removeprefix(label + '：').strip()
                    == description
                    and description
                ]
                if len(matching) == 1:
                    selected[gid] = matching[0]
            parent = established.get((pet, int(status_id)))
            trusted_parent = parent is not None and any(
                s.rule
                in (
                    'direct_status_show_monster',
                    'client_conditional_display',
                    'client_code_display',
                )
                for s in parent.sources
            )
            if len(selected) >= 2 or (selected and trusted_parent):
                # Only follow explicit transitions within this same status. A cycle,
                # ambiguous target or non-unique glossary identity is not evidence.
                by_name = {str(b[1]): b for b in branches}
                edges = {}
                for branch in branches:
                    targets = re.findall(
                        r'(?:推进至|转化为|升阶为)([^，。；、\s]+)',
                        str(branch[2] or ''),
                    )
                    if len(targets) == 1 and targets[0] in by_name:
                        edges[str(branch[1])] = targets[0]
                seeds = set(selected)
                for gid in list(seeds):
                    current = str(selected[gid][1])
                    visited = {current}
                    pending = []
                    while current in edges:
                        target = edges[current]
                        if target in visited:
                            pending = []
                            break
                        visited.add(target)
                        branch = by_name[target]
                        ids = glossary_by_name.get(target, [])
                        if len(ids) != 1:
                            break
                        pending.append((ids[0], branch, current))
                        current = target
                    for target_gid, branch, previous in pending:
                        if target_gid not in selected:
                            selected[target_gid] = branch
                            transition_evidence[
                                pet, kind, source_id, int(status_id), target_gid
                            ] = previous
                candidates[pet, kind, source_id].append(
                    (int(status_id), name, version, entries, selected)
                )
    membership = defaultdict(set)
    for (pet, _, _), groups in candidates.items():
        for status_id, _, _, _, selected in groups:
            for gid in selected:
                membership[pet, gid].add(status_id)
    for (pet, kind, source_id), groups in sorted(candidates.items()):
        for status_id, name, version, entries, selected in groups:
            if any(len(membership[pet, gid]) != 1 for gid in selected):
                continue
            parent = established.get((pet, status_id))
            if parent is not None and parent.name != name:
                continue
            ordered = []
            for gid, branch in sorted(selected.items(), key=lambda item: item[1][0]):
                prior = existing_glossaries.get((pet, gid))
                if prior is not None and (
                    prior.status_id not in (None, status_id)
                    or (
                        prior.icons
                        and any(s.rule == 'direct_pet_glossary' for s in prior.sources)
                    )
                ):
                    continue
                ordered.append((gid, branch))
            if not ordered:
                continue
            source_name = entries[0].source_name or None
            rule = (
                'skill_highlight_exact'
                if kind == 'skill'
                else 'soulmark_highlight_exact'
            )
            if parent is None:
                facts.add(
                    pet_id=pet,
                    name=name,
                    description=None,
                    status_id=status_id,
                    source=EffectSource(
                        'status_branch_group',
                        status_id,
                        'verified_red_branch_container',
                        str(version),
                    ),
                )
            for gid, (value, _, _, key) in ordered:
                previous = transition_evidence.get(
                    (pet, kind, source_id, status_id, gid)
                )
                child_source = (
                    EffectSource(
                        'client_status_variant',
                        status_id,
                        'verified_red_branch_transition',
                        json.dumps(
                            {
                                'from': previous,
                                'to': glossary[gid][0],
                                'config_version': version,
                            },
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                    )
                    if previous is not None
                    else EffectSource(kind, source_id, rule, source_name)
                )
                child = facts.add(
                    pet_id=pet,
                    name=glossary[gid][0],
                    description=glossary[gid][1],
                    glossary_id=gid,
                    source=child_source,
                )
                parent_detail = {'variant_value': int(value)}
                if (pet, status_id) in parent_keys:
                    parent_detail['parent_effect_key'] = parent_keys[pet, status_id]
                child.sources.add(
                    EffectSource(
                        'status_branch_parent',
                        status_id,
                        'verified_red_branch_member',
                        json.dumps(parent_detail, sort_keys=True),
                    )
                )
                if key is None or str(key) not in available:
                    continue
                icon = EffectIcon('sign_buff', str(key), status_id, int(value))
                if any(i.kind == 'sign_buff' and i != icon for i in child.icons):
                    continue
                if icon not in child.icons:
                    child.icons.append(icon)
                child.icon_evidence.setdefault(('sign_buff', str(key)), set()).add(
                    'red_branch_group_artwork'
                )
                child.sources.add(
                    EffectSource(
                        'client_status_variant',
                        status_id,
                        'red_branch_group_artwork',
                        json.dumps(
                            {
                                'glossary_id': gid,
                                'state_value': value,
                                'icon_key': str(key),
                                'config_version': version,
                            },
                            sort_keys=True,
                        ),
                    )
                )
