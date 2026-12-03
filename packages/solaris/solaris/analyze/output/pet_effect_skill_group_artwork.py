"""Offer artwork from historical identities corroborated by exclusive skills."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
import json
import re
import sqlite3

from .pet_special_effect_types import (
    ArtworkMatch,
    EffectIcon,
    EffectSource,
    SpecialEffectFact,
)


def skill_group_artwork_matches(
    connection: sqlite3.Connection,
    facts: Sequence[SpecialEffectFact],
    lineage: Sequence[Mapping[str, object]],
) -> list[ArtworkMatch]:
    """Return complete-group artwork offers without assigning battle identities."""
    required = {
        'glossary_entry',
        'glossaryentrylink',
        'petglossaryentrylink',
        'special_effect_status_config',
        'render_asset_manifest',
        'skill',
        'skillinpetorm',
    }
    tables = {
        name
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if not required <= tables:
        return []
    rows: dict[tuple[int, int], list[Mapping[str, object]]] = defaultdict(list)
    for row in lineage:
        pet, gid = row.get('pet_id'), row.get('glossary_id')
        if type(pet) is int and type(gid) is int:
            rows[pet, gid].append(row)

    glossary = {
        gid: (name, desc)
        for gid, name, desc in connection.execute(
            'SELECT id, name, "desc" FROM glossary_entry'
        )
    }
    titles = Counter(name for name, _ in glossary.values())
    configs = {
        sid: json.loads(raw)
        for sid, raw in connection.execute(
            'SELECT status_id, config_json FROM special_effect_status_config'
        )
    }
    status_titles = Counter(cfg.get('dec') for cfg in configs.values())
    assets = {
        key
        for (key,) in connection.execute(
            "SELECT asset_key FROM render_asset_manifest WHERE asset_kind='sign_buff' AND available=1"
        )
    }
    skills: dict[str, list[int]] = defaultdict(list)
    for sid, name in connection.execute('SELECT id, name FROM skill'):
        skills[name].append(sid)
    skill_pets: dict[int, set[int]] = defaultdict(set)
    for sid, pet in connection.execute('SELECT skill_id, pet_id FROM skillinpetorm'):
        skill_pets[sid].add(pet)
    scopes: dict[int, set[int]] = defaultdict(set)
    for pet, gid in connection.execute(
        'SELECT pet_id, glossary_entry_id FROM petglossaryentrylink'
    ):
        scopes[gid].add(pet)
    groups: dict[int, set[int]] = defaultdict(set)
    for parent, child in connection.execute(
        'SELECT source_id, target_id FROM glossaryentrylink'
    ):
        groups[parent].add(child)
    facts_by_id: dict[tuple[int, int], list[SpecialEffectFact]] = defaultdict(list)
    for fact in facts:
        if fact.glossary_id is not None:
            facts_by_id[fact.pet_id, fact.glossary_id].append(fact)

    offers: list[ArtworkMatch] = []
    for parent, children in sorted(groups.items()):
        if len(children) < 3 or parent in children:
            continue
        for pet in sorted(scopes[parent]):
            parent_facts = facts_by_id.get((pet, parent), [])
            if len(parent_facts) != 1:
                continue
            parent_souls = {
                s.id
                for s in parent_facts[0].sources
                if s.kind == 'soulmark' and s.rule == 'soulmark_highlight_exact'
            }
            if not parent_souls:
                continue
            group: list[ArtworkMatch] = []
            used_status: set[int] = set()
            used_skills: set[int] = set()
            for gid in sorted(children):
                entries = facts_by_id.get((pet, gid), [])
                history = rows.get((pet, gid), [])
                if len(entries) != 1 or len(history) != 1 or scopes[gid] != {pet}:
                    break
                fact, old = entries[0], history[0]
                sid = old.get('status_id')
                if type(sid) is not int or sid <= 0 or sid in used_status:
                    break
                name, desc = glossary.get(gid, ('', ''))
                cfg = configs.get(sid)
                souls = {
                    s.id
                    for s in fact.sources
                    if s.kind == 'soulmark' and s.rule == 'soulmark_highlight_exact'
                }
                if (
                    not fact.display_in_pet_info
                    or fact.status_id is not None
                    or fact.icons
                    or fact.icon_candidates
                    or fact.icon_evidence
                    or not any(
                        s.kind == 'pet_glossary'
                        and s.id == gid
                        and s.rule == 'direct_pet_glossary'
                        for s in fact.sources
                    )
                    or not (souls & parent_souls)
                    or not name
                    or titles[name] != 1
                    or fact.name != name
                    or fact.description != desc
                    or old.get('name') != name
                    or cfg is None
                    or cfg.get('id') != sid
                    or cfg.get('dec') != name
                    or status_titles[name] != 1
                    or old.get('definition') != cfg.get('des')
                    or not isinstance(old.get('definition'), str)
                    or not old['definition']
                    or cfg.get('class_name') not in ('', '*')
                    or any(
                        cfg.get(k) != []
                        for k in (
                            'frame',
                            'show_monster',
                            'sp_tips',
                            'sp_icon',
                            'sp_des',
                        )
                    )
                    or str(sid) not in assets
                ):
                    break
                first = desc.split('；', 1)[0]
                match = re.fullmatch(r'己方(.+)的选择使用不受PP值限制', first)
                if match is None or cfg['des'].split('；', 1)[0] != first:
                    break
                ids = skills.get(match[1], [])
                if (
                    len(ids) != 1
                    or skill_pets[ids[0]] != {pet}
                    or ids[0] in used_skills
                ):
                    break
                used_status.add(sid)
                used_skills.add(ids[0])
                rule = 'historical_skill_group_artwork'
                source = EffectSource(
                    'skill_group_artwork',
                    parent,
                    rule,
                    json.dumps(
                        {'glossary_id': gid, 'status_id': sid, 'skill_id': ids[0]},
                        sort_keys=True,
                    ),
                )
                group.append(
                    ArtworkMatch(fact, EffectIcon('sign_buff', str(sid)), rule, source)
                )
            if len(group) == len(children):
                offers.extend(group)
    return offers
