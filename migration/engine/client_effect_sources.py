"""Freeze client panel, glossary icon and conditional status configuration."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
import sqlite3

from solaris.analyze.output.pet_effect_panels import PetEffectPanel, replace_panel_table
from seer_config_parser.parsers.effect_des import EffectDesParser
from seer_config_parser.parsers.pet_effect_icon import PetEffectIconParser
from seer_config_parser.parsers.sign_icon_fight import SignIconFightParser

if __package__:
    from .effect_metadata_sources import (
        EffectDescription,
        SpecialEffectStatus,
        parse_effect_descriptions,
        parse_special_effect_statuses,
    )
else:
    from effect_metadata_sources import (
        EffectDescription,
        SpecialEffectStatus,
        parse_effect_descriptions,
        parse_special_effect_statuses,
    )

CLIENT_EFFECT_ASSETS = {
    'petEffectIcon.bytes',
    'effectDes.bytes',
    'signIcon_fight.bytes',
}


@dataclass(frozen=True, slots=True)
class ClientEffectData:
    panels: tuple[PetEffectPanel, ...]
    glossary_icons: tuple[tuple[int, int], ...]
    descriptions: list[EffectDescription]
    statuses: list[SpecialEffectStatus]
    config_version: str
    status_configs: tuple[tuple[int, str], ...] = ()
    verified_game_dll_hash: str = ''
    code_references: tuple[tuple[int, int, str, str, str], ...] = ()


def verified_code_references(
    digest: str, payload: str
) -> tuple[tuple[int, int, str, str, str], ...]:
    if not payload or not digest:
        return ()
    evidence = json.loads(payload)
    if evidence['dll_sha256'] != digest:
        raise ValueError('Status predicates belong to a different official DLL')
    result = []
    for sid, pet, cls, method, token in evidence['references']:
        if (
            type(sid) is not int
            or type(pet) is not int
            or min(sid, pet) <= 0
            or cls != f'SignBuffView_{sid}'
            or not method.startswith('module.battle.buffview.NewBuffViewManager.')
            or not re.fullmatch(r'0x06[0-9a-f]{6}', token)
        ):
            raise ValueError('Invalid client status predicate evidence')
        result.append((sid, pet, cls, method, token))
    return tuple(result)


def parse_client_effect_data(
    assets: dict[str, bytes],
    version: str,
    *,
    verified_game_dll_hash: str = '',
    code_evidence: str = '',
) -> ClientEffectData:
    panels = PetEffectIconParser().parse(assets['petEffectIcon.bytes'])['data']
    glossary = EffectDesParser().parse(assets['effectDes.bytes'])
    statuses = SignIconFightParser().parse(assets['signIcon_fight.bytes'])
    for rows, key in (
        (panels, 'id'),
        (glossary['root']['item'], 'id'),
        (statuses['config']['item'], 'id'),
    ):
        ids = [row[key] for row in rows]
        if len(ids) != len(set(ids)):
            raise ValueError('Duplicate client effect configuration ID')
    return ClientEffectData(
        tuple(
            PetEffectPanel(
                r['id'],
                r['petid'],
                r['effecticonid'],
                r['Desc'],
                bool(r['isAdv']),
                version,
            )
            for r in panels
        ),
        tuple((r['id'], r['icon']) for r in glossary['root']['item']),
        parse_effect_descriptions(json.dumps(glossary, ensure_ascii=False).encode()),
        parse_special_effect_statuses(
            json.dumps(statuses, ensure_ascii=False).encode()
        ),
        version,
        tuple(
            (row['id'], json.dumps(row, ensure_ascii=False, sort_keys=True))
            for row in statuses['config']['item']
        ),
        verified_game_dll_hash,
        verified_code_references(verified_game_dll_hash, code_evidence),
    )


def replace_client_effect_tables(
    connection: sqlite3.Connection, data: ClientEffectData
) -> None:
    connection.execute('DROP TABLE IF EXISTS temp.special_effect_client_code_display')
    code_references = data.code_references
    if code_references:
        connection.execute(
            'CREATE TEMP TABLE special_effect_client_code_display (status_id INTEGER NOT NULL, pet_id INTEGER NOT NULL, class_name TEXT NOT NULL, dll_hash TEXT NOT NULL, method TEXT NOT NULL, method_token TEXT NOT NULL, PRIMARY KEY (status_id,pet_id))'
        )
        connection.executemany(
            'INSERT INTO special_effect_client_code_display VALUES (?,?,?,?,?,?)',
            [
                (
                    status_id,
                    pet_id,
                    class_name,
                    data.verified_game_dll_hash,
                    method,
                    token,
                )
                for status_id, pet_id, class_name, method, token in code_references
            ],
        )
    replace_panel_table(connection, data.panels)
    connection.execute('DROP TABLE IF EXISTS special_effect_glossary_icon')
    connection.execute(
        'CREATE TABLE special_effect_glossary_icon (glossary_id INTEGER PRIMARY KEY, icon_id INTEGER NOT NULL, config_version TEXT NOT NULL)'
    )
    connection.executemany(
        'INSERT INTO special_effect_glossary_icon VALUES (?,?,?)',
        [(gid, icon, data.config_version) for gid, icon in data.glossary_icons],
    )
    connection.execute('DROP TABLE IF EXISTS special_effect_status_display_rule')
    connection.execute(
        'CREATE TABLE special_effect_status_display_rule (status_id INTEGER NOT NULL, rule_index INTEGER NOT NULL, raw_rule TEXT NOT NULL, state_value INTEGER, pet_id INTEGER, show_icon INTEGER, show_frame INTEGER, config_version TEXT NOT NULL, PRIMARY KEY(status_id,rule_index))'
    )
    rows = {}
    for status in data.statuses:
        for index, raw in enumerate(status.display_rules):
            parts = raw.split('_')
            parsed = (
                tuple(int(value) for value in parts)
                if len(parts) == 4 and all(v.lstrip('-').isdecimal() for v in parts)
                else (None,) * 4
            )
            rows[status.status_id, index] = (
                status.status_id,
                index,
                raw,
                *parsed,
                data.config_version,
            )
    connection.executemany(
        'INSERT INTO special_effect_status_display_rule VALUES (?,?,?,?,?,?,?,?)',
        list(rows.values()),
    )
    connection.execute('DROP TABLE IF EXISTS special_effect_status_config')
    connection.execute(
        'CREATE TABLE special_effect_status_config (status_id INTEGER PRIMARY KEY, config_json TEXT NOT NULL, config_version TEXT NOT NULL)'
    )
    connection.executemany(
        'INSERT INTO special_effect_status_config VALUES (?,?,?)',
        [
            (status_id, raw, data.config_version)
            for status_id, raw in data.status_configs
        ],
    )


__all__ = [
    'CLIENT_EFFECT_ASSETS',
    'ClientEffectData',
    'parse_client_effect_data',
    'replace_client_effect_tables',
]
