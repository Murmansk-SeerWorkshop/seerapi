"""Pair static profile collections without selecting a live state value."""

from collections import defaultdict
import json
import re
import sqlite3

from .pet_special_effect_types import (
    ArtworkMatch,
    EffectIcon,
    EffectSource,
    SpecialEffectFact,
)

PROFILE_SET_RULE = 'profile_complete_group_artwork'
_LIST = re.compile(r'([^，。；]+?)(?:、?等[^、，。；]+)?的总称')
_SEQUENCE = re.compile(r'([^，。；]+)的总称，最多([1-6])分')
_DURATION = re.compile(r'(己方精灵登场时，)[1-9][0-9]*回合(内抵挡受到的致命一击)')


def _display_definition(description: str) -> str:
    # Only reuse the icon identity: the two timer values remain in provenance.
    match = _DURATION.fullmatch(description)
    return ''.join(match.groups()) if match else description


def _indexed(raw: object) -> dict[int, str] | None:
    if not isinstance(raw, list):
        return None
    values = {}
    for item in raw:
        match = (
            re.fullmatch(r'([1-9][0-9]{0,9})_(.+)', item)
            if isinstance(item, str)
            else None
        )
        if match is None or int(match[1]) in values:
            return None
        values[int(match[1])] = match[2]
    return values


def _sequence_groups(
    name: str,
    labels: list[str],
    maximum: int,
    branches: dict[int, str],
    suffixes: dict[int, str],
) -> dict[int, tuple[str, int]]:
    # An exhaustive set of distinct valid sequences has n**length members.
    # Count them without guessing from the numeric value or its position.
    seen = set()
    per_length = defaultdict(set)
    counts = defaultdict(int)
    for value, text in branches.items():
        prefix, sep, members = text.replace('\\n', '\n').partition('\n')
        sequence = tuple(members.split('、'))
        n = len(sequence)
        if (
            not sep
            or prefix != f'已获得{name}：'
            or not 1 <= n <= maximum
            or not set(sequence) <= set(labels)
            or sequence in seen
            or re.fullmatch(r'[1-9][0-9]{0,9}', suffixes[value]) is None
        ):
            return {}
        seen.add(sequence)
        per_length[n].add(suffixes[value])
        counts[n] += 1
    groups = {}
    for n in range(1, maximum + 1):
        if counts[n] != len(labels) ** n or len(per_length[n]) != 1:
            return {}
        groups[n] = (next(iter(per_length[n])), counts[n])
    return groups if len({suffix for suffix, _ in groups.values()}) == maximum else {}


def complete_profile_set_matches(
    connection: sqlite3.Connection, facts: list[SpecialEffectFact]
) -> list[ArtworkMatch]:
    columns = {
        'glossary_entry': {'id', 'name', 'desc'},
        'special_effect_status_config': {'status_id', 'config_json', 'config_version'},
        'render_asset_manifest': {
            'asset_kind',
            'asset_key',
            'available',
            'release_revision',
        },
    }
    for table, expected in columns.items():
        if not expected <= {
            r[1] for r in connection.execute(f'PRAGMA table_info({table})')
        }:
            return []
    glossary = defaultdict(list)
    for gid, name, desc in connection.execute(
        'SELECT id,name,"desc" FROM glossary_entry'
    ):
        glossary[name].append((gid, desc))
    configs = defaultdict(list)
    definitions = defaultdict(list)
    for sid, raw, version in connection.execute(
        'SELECT status_id,config_json,config_version FROM special_effect_status_config'
    ):
        cfg = json.loads(raw)
        configs[cfg.get('dec')].append((sid, cfg, version))
        for value, desc in (_indexed(cfg.get('sp_des')) or {}).items():
            definitions[_display_definition(desc)].append((sid, value))
    assets = set(
        connection.execute(
            "SELECT asset_key,release_revision FROM render_asset_manifest WHERE asset_kind='sign_buff' AND available=1"
        )
    )
    by_pet = defaultdict(list)
    for fact in facts:
        by_pet[fact.pet_id, fact.name].append(fact)
    result = []
    for fact in facts:
        own = glossary.get(fact.name, [])
        sequence = _SEQUENCE.fullmatch(fact.description or '')
        match = sequence or _LIST.fullmatch(fact.description or '')
        if (
            match is None
            or fact.glossary_id is None
            or own != [(fact.glossary_id, fact.description)]
            or not fact.display_in_pet_info
            or fact.icons
            or fact.icon_candidates
            or fact.status_id is not None
            or not any(s.rule == 'direct_pet_glossary' for s in fact.sources)
        ):
            continue
        labels = match[1].split('、')
        if (
            not 3 <= len(labels) <= 12
            or len(set(labels)) != len(labels)
            or any(not label or label == fact.name for label in labels)
            or len(configs.get(fact.name, [])) != 1
        ):
            continue
        sid, cfg, version = configs[fact.name][0]
        if (
            not version
            or cfg.get('class_name') not in ('', '*')
            or cfg.get('des') != ''
            or any(cfg.get(k) != [] for k in ('sp_tips', 'show_monster', 'frame'))
        ):
            continue
        branches = _indexed(cfg.get('sp_des'))
        suffixes = _indexed(cfg.get('sp_icon'))
        if not branches or not suffixes or set(branches) != set(suffixes):
            continue
        members = {}
        for label in labels:
            siblings = by_pet.get((fact.pet_id, label), [])
            terms = glossary.get(label, [])
            if len(siblings) != 1 or len(terms) != 1:
                break
            sibling = siblings[0]
            gid, desc = terms[0]
            if (
                not isinstance(desc, str)
                or not desc
                or not sibling.display_in_pet_info
                or sibling.icons
                or sibling.icon_candidates
                or sibling.status_id is not None
                or sibling.glossary_id != gid
                or sibling.description != desc
                or not any(s.rule == 'direct_pet_glossary' for s in sibling.sources)
            ):
                break
            members[label] = (gid, desc)
        if len(members) != len(labels):
            continue
        if sequence is not None:
            if not any(
                s.rule in ('skill_highlight_exact', 'soulmark_highlight_exact')
                for s in fact.sources
            ):
                continue
            groups = _sequence_groups(
                fact.name, labels, int(sequence[2]), branches, suffixes
            )
            if not groups or not all(
                (f'{sid}_{suffix}', version) in assets for suffix, _ in groups.values()
            ):
                continue
            for length, (suffix, count) in groups.items():
                key = f'{sid}_{suffix}'
                evidence = json.dumps(
                    {
                        'status_id': sid,
                        'sequence_length': length,
                        'sequence_count': count,
                        'component_glossaries': [members[label][0] for label in labels],
                        'icon_key': key,
                        'config_version': version,
                    },
                    sort_keys=True,
                )
                source = EffectSource(
                    'profile_set_artwork', length, PROFILE_SET_RULE, evidence
                )
                result.append(
                    ArtworkMatch(
                        fact, EffectIcon('sign_buff', key), PROFILE_SET_RULE, source
                    )
                )
            continue
        if len(branches) != len(labels) or len(set(suffixes.values())) != len(labels):
            continue
        edition = {}
        for label, (gid, desc) in members.items():
            candidates = definitions[_display_definition(desc)]
            if len(candidates) != 1 or candidates[0][0] != sid:
                break
            value = candidates[0][1]
            suffix = suffixes[value]
            if value in edition or re.fullmatch(r'[1-9][0-9]{0,9}', suffix) is None:
                break
            key = f'{sid}_{suffix}'
            if (key, version) not in assets:
                break
            edition[value] = (gid, label, desc, branches[value], key)
        if len(edition) != len(labels):
            continue
        for value, (gid, label, desc, status_desc, key) in sorted(edition.items()):
            evidence = json.dumps(
                {
                    'status_id': sid,
                    'variant_value': value,
                    'glossary_id': gid,
                    'label': label,
                    'glossary_description': desc,
                    'status_description': status_desc,
                    'icon_key': key,
                    'config_version': version,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            source = EffectSource(
                'profile_set_artwork', gid, PROFILE_SET_RULE, evidence
            )
            result.append(
                ArtworkMatch(
                    fact, EffectIcon('sign_buff', key), PROFILE_SET_RULE, source
                )
            )
    return result
