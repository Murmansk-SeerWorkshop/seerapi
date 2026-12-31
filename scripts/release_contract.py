#!/usr/bin/env python3
"""Validate and seal the final SQLite release after all post-processing."""

from __future__ import annotations

import argparse
from datetime import timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from autocard_sources import json_data_rows, normalize_autocard_row
from official_update_timing import release_summary, validate_published_timing
from release_peak_sources import validate_official_peak_source, verified_peak_source
from sqlmodel import Session, SQLModel, create_engine

import seerapi_models  # noqa: F401
from seerapi_models.activity import ActivityORM
from seerapi_models.skill import SkillORM
from seerapi_models.somua_source import validate_somua_source
from seerapi_models.source_reference import validate_unresolved_pet_references
from solaris.utils import parse_unity_datetime

SCHEMA_TABLES_KEY = 'seerapi_schema_tables'
SCHEMA_FINGERPRINT_KEY = 'seerapi_schema_fingerprint'

# These tables are produced outside SQLModel: parsed ConfigPackage facts and
# post-build release indexes. Keep this list at the producer boundary so
# consumers do not duplicate the complete physical schema.
GENERATED_RELEASE_TABLES = frozenset(
    {
        'autocard_buff',
        'autocard_card',
        'autocard_chip',
        'autocard_nature',
        'autocard_role_raw',
        'autocard_season_effect',
        'buff',
        'buff_type',
        'effect_description',
        'field_effect',
        'field_effect_type',
        'seerapi_metadata',
        'item_exchange_price',
        'mintmark_quality',
        'new_content_category_state',
        'new_content_item',
        'new_content_release',
        'new_content_source_category',
        'new_content_source_snapshot',
        'peak_cost_pool',
        'peak_master_vote',
        'pet_partner_group',
        'pet_form_resource',
        'pet_form_member',
        'pet_partner_member',
        'pet_partner_upgrade',
        'sign',
        'sign_subitem',
        'skin_image_resolution',
        'skin_item_tip',
        'skin_shop_price',
        'skin_store_price',
        'skin_ticket_rule',
        'soulmark_icon',
        'special_effect_status',
        'special_effect_status_variant',
        'pet_effect_panel',
        'pet_special_effect_icon_candidate',
        'pet_special_effect_artwork_evidence',
        'special_effect_glossary_icon',
        'special_effect_status_display_rule',
        'special_effect_status_config',
    }
)


def required_release_tables() -> frozenset[str]:
    """Return the complete producer-owned schema required by the current runtime feed."""

    return (
        frozenset(SQLModel.metadata.tables) - {'pet_special_effect_issue'}
    ) | GENERATED_RELEASE_TABLES


def schema_fingerprint(
    connection: sqlite3.Connection,
    tables: tuple[str, ...],
) -> str:
    """Hash canonical DDL for declared tables and their secondary objects."""

    placeholders = ','.join('?' for _ in tables)
    rows = tuple(
        connection.execute(
            f"""
            SELECT type, name, tbl_name, COALESCE(sql, '')
            FROM sqlite_master
            WHERE name NOT LIKE 'sqlite_%'
              AND tbl_name IN ({placeholders})
              AND type IN ('table', 'index', 'trigger')
            ORDER BY type, name
            """,
            tables,
        )
    )
    payload = json.dumps(rows, separators=(',', ':'), ensure_ascii=False)
    return sha256(payload.encode()).hexdigest()


def finalize_release_contract(database: Path) -> tuple[str, ...]:
    """Validate a final release and persist its physical schema manifest."""

    if not database.is_file():
        raise FileNotFoundError(database)
    with sqlite3.connect(database) as connection:
        # Reclaim the upstream and build-only tables before hashing the release.
        connection.execute('VACUUM')
        integrity = connection.execute('PRAGMA integrity_check').fetchone()
        if integrity != ('ok',):
            raise ValueError(f'SQLite integrity check failed: {integrity!r}')
        tables = tuple(
            row[0]
            for row in connection.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                ORDER BY name
                """
            )
        )
        missing = sorted(required_release_tables() - set(tables))
        if missing:
            raise ValueError(
                f'release is missing required tables: {", ".join(missing)}'
            )
        diagnostics = {'pet_special_effect_issue', 'soulmark_icon_render_issue'} & set(
            tables
        )
        if diagnostics:
            raise ValueError(f'build diagnostics in release: {sorted(diagnostics)}')
        columns = tuple(
            row[1] for row in connection.execute('PRAGMA table_info(soulmark_icon)')
        )
        if columns != (
            'soulmark_id',
            'pet_id',
            'effect_id',
            'icon_id',
            'source',
            'updated_at',
        ):
            raise ValueError(f'invalid soulmark_icon columns: {columns}')
        effect_columns = {
            r[1] for r in connection.execute('PRAGMA table_info(pet_special_effect)')
        }
        if 'display_in_pet_info' not in effect_columns:
            raise ValueError(
                'release is missing pet_special_effect.display_in_pet_info'
            )
        if connection.execute(
            'SELECT 1 FROM pet_special_effect WHERE display_in_pet_info IS NULL OR display_in_pet_info NOT IN (0,1) LIMIT 1'
        ).fetchone():
            raise ValueError('invalid pet_special_effect.display_in_pet_info flag')
        connection.execute(
            "DELETE FROM seerapi_metadata WHERE key = 'seerapi_schema_contract_version'"
        )
        fingerprint = schema_fingerprint(connection, tables)
        metadata = (
            (SCHEMA_TABLES_KEY, json.dumps(tables, separators=(',', ':'))),
            (SCHEMA_FINGERPRINT_KEY, fingerprint),
        )
        connection.executemany(
            """
            INSERT INTO seerapi_metadata (key, value)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            metadata,
        )
        connection.commit()
    return tables


def validate_skill_source(skill: SkillORM | None, source: dict) -> None:
    """Follow the frozen official values, including empty and subsequently filled args."""
    if skill is None or skill.id != source['id']:
        raise ValueError(f'Official skill {source["id"]} is missing')
    effects = list(skill.skill_effect)
    if [row.effect_id for row in effects] != source['side_effect'] or [
        arg for row in effects for arg in row.args
    ] != source['side_effect_arg']:
        raise ValueError(
            f'Official skill {source["id"]} effects/parameters differ from source'
        )
    if not source['side_effect_arg'] and any(
        row.info != row.effect.info for row in effects
    ):
        raise ValueError(
            f'Official empty-argument skill {source["id"]} template was altered'
        )


def validate_regression_source(session: Session, source_dir: Path) -> None:
    moves = json.loads((source_dir / 'unity/moves.json').read_text(encoding='utf-8'))[
        'root'
    ]['moves']['move']
    by_id = {row['id']: row for row in moves}
    for skill_id in (29481, 38595):
        if skill_id not in by_id:
            raise ValueError(f'Frozen official moves.json is missing skill {skill_id}')
        validate_skill_source(session.get(SkillORM, skill_id), by_id[skill_id])
    activities = json.loads(
        (source_dir / 'unity/ActivityCenter.json').read_text(encoding='utf-8')
    )['item']
    source = next((row for row in activities if row['id'] == 592), None)
    if source is None:
        raise ValueError('Frozen official ActivityCenter.json is missing activity 592')
    expected_end = parse_unity_datetime(source['ending'])
    activity = session.get(ActivityORM, 592)
    if (
        activity is None
        or activity.end_time is None
        or activity.end_time.astimezone(timezone(timedelta(hours=8))) != expected_end
    ):
        raise ValueError('Activity 592 time differs from frozen official source')


def validate_autocard_source(connection: sqlite3.Connection, source_dir: Path) -> None:
    """Do not seal a current release containing stale Autocard sidecar tables."""
    for filename, table, key in (
        ('autocardContent.json', 'autocard_card', 'id'),
        ('autocardRole.json', 'autocard_role_raw', 'role_id'),
        ('autocardNature.json', 'autocard_nature', 'id'),
        ('autocardBuff.json', 'autocard_buff', 'id'),
    ):
        rows = json_data_rows(
            json.loads((source_dir / 'unity' / filename).read_text(encoding='utf-8'))
        )
        expected: dict[int, dict[str, object]] = {}
        for row in rows:
            entity_id = row.get('id')
            if (
                isinstance(entity_id, bool)
                or not isinstance(entity_id, int)
                or entity_id <= 0
            ):
                raise ValueError(f'Invalid frozen Autocard ID: {filename}')
            expected[entity_id] = normalize_autocard_row(row, filename=filename)
        if not expected or len(expected) != len(rows):
            raise ValueError(f'Invalid frozen Autocard source: {filename}')
        if table == 'autocard_role_raw':
            # Match the official role table's exclusion of skins/placeholders.
            expected = {key: row for key, row in expected.items() if key < 10000}
        actual = {
            entity_id: normalize_autocard_row(json.loads(payload), filename=filename)
            for entity_id, payload in connection.execute(
                f'SELECT {key}, raw_json FROM {table}'
            )
        }
        if actual != expected:
            changed = sorted(
                entity_id
                for entity_id in set(actual) | set(expected)
                if actual.get(entity_id) != expected.get(entity_id)
            )
            raise ValueError(
                f'{table} differs from frozen official source: {changed[:10]}'
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--official-source-dir', type=Path, required=True)
    parser.add_argument('--official-package-cache-dir', type=Path, required=True)
    parser.add_argument('--maintenance-state', type=Path, required=True)
    parser.add_argument('--github-output', type=Path)
    parser.add_argument('--summary', type=Path)
    args = parser.parse_args()
    tables = finalize_release_contract(args.database)
    with sqlite3.connect(args.database) as connection:
        violations = connection.execute('PRAGMA foreign_key_check').fetchmany(20)
        if violations:
            raise ValueError(f'Release foreign key violations: {violations!r}')
        if connection.execute('SELECT COUNT(*) FROM factor').fetchone()[0] == 0:
            raise ValueError('Current release must contain official factor records')
        preserved = validate_unresolved_pet_references(connection)
        version = (
            (args.official_source_dir / 'unity' / '.version').read_text('utf-8').strip()
        )
        peak_url, vote_rows = verified_peak_source(
            args.official_package_cache_dir, version
        )
        validate_official_peak_source(
            connection,
            args.official_source_dir,
            expected_source_url=peak_url,
            expected_vote_rows=vote_rows,
        )
        validate_published_timing(connection, args.maintenance_state)
        validate_autocard_source(connection, args.official_source_dir)
        validate_somua_source(connection, args.official_source_dir)
        fingerprint = schema_fingerprint(connection, tables)
    with Session(create_engine(f'sqlite:///{args.database.as_posix()}')) as session:
        validate_regression_source(session, args.official_source_dir)
    with sqlite3.connect(args.database) as connection:
        release_summary(connection, summary=args.summary, output=args.github_output)
    print(  # noqa: T201 - CLI output
        f'Final release contract validated: {len(tables)} tables, {fingerprint=}, {preserved=}'
    )


if __name__ == '__main__':
    main()
