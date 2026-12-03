"""Publish build-time-resolved pet special-effect facts."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import sqlite3

from .pet_special_effect_resolution import collect_pet_special_effect_facts
from .pet_special_effect_types import (
    EffectResolutionIssue,
    SpecialEffectFactAccumulator,
)


@dataclass(frozen=True, slots=True)
class PetSpecialEffectBuildSummary:
    """The number of deterministic facts emitted for a published data release."""

    facts: int
    sources: int
    issues: int


def _replace_special_effect_tables(
    connection: sqlite3.Connection,
    facts: SpecialEffectFactAccumulator,
    issues: list[EffectResolutionIssue],
    now: float,
) -> tuple[int, int, int]:
    connection.executescript(
        """
        DROP TABLE IF EXISTS pet_special_effect_artwork_evidence;
        DROP TABLE IF EXISTS pet_special_effect_icon_candidate;
        DROP TABLE IF EXISTS pet_special_effect_icon;
        DROP TABLE IF EXISTS pet_special_effect_source;
        DROP TABLE IF EXISTS pet_special_effect_issue;
        DROP TABLE IF EXISTS pet_special_effect;
        CREATE TABLE pet_special_effect (
            pet_id INTEGER NOT NULL,
            effect_key TEXT NOT NULL,
            glossary_id INTEGER,
            status_id INTEGER,
            display_in_pet_info INTEGER NOT NULL DEFAULT 1 CHECK (display_in_pet_info IN (0,1)),
            name TEXT NOT NULL,
            description TEXT,
            sort_id INTEGER,
            sort_kind TEXT NOT NULL,
            primary_rule TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (pet_id, effect_key)
        );
        CREATE UNIQUE INDEX idx_pet_special_effect_glossary
        ON pet_special_effect (pet_id, glossary_id)
        WHERE glossary_id IS NOT NULL;
        CREATE UNIQUE INDEX idx_pet_special_effect_status
        ON pet_special_effect (pet_id, status_id)
        WHERE status_id IS NOT NULL;
        CREATE TABLE pet_special_effect_icon (
            pet_id INTEGER NOT NULL,
            effect_key TEXT NOT NULL,
            icon_kind TEXT NOT NULL CHECK (icon_kind IN ('abnormal','sign_buff')),
            icon_asset_key TEXT NOT NULL,
            status_id INTEGER,
            variant_value INTEGER,
            PRIMARY KEY (pet_id, effect_key, icon_kind, icon_asset_key),
            FOREIGN KEY (pet_id, effect_key) REFERENCES pet_special_effect(pet_id, effect_key)
        );
        CREATE TABLE pet_special_effect_source (
            pet_id INTEGER NOT NULL,
            effect_key TEXT NOT NULL,
            source_kind TEXT NOT NULL,
            source_id INTEGER NOT NULL,
            resolution_rule TEXT NOT NULL,
            source_detail TEXT,
            updated_at REAL NOT NULL,
            PRIMARY KEY (
                pet_id, effect_key, source_kind, source_id, resolution_rule
            )
        );
        CREATE TABLE pet_special_effect_icon_candidate (
            pet_id INTEGER NOT NULL,
            effect_key TEXT NOT NULL,
            status_id INTEGER NOT NULL,
            icon_asset_key TEXT,
            PRIMARY KEY (pet_id, effect_key, status_id),
            FOREIGN KEY (pet_id, effect_key) REFERENCES pet_special_effect(pet_id, effect_key)
        );
        CREATE TABLE pet_special_effect_artwork_evidence (
            pet_id INTEGER NOT NULL, effect_key TEXT NOT NULL,
            icon_kind TEXT NOT NULL, icon_asset_key TEXT NOT NULL, rule TEXT NOT NULL,
            PRIMARY KEY (pet_id,effect_key,icon_kind,icon_asset_key,rule),
            FOREIGN KEY (pet_id,effect_key) REFERENCES pet_special_effect(pet_id,effect_key)
        );
        CREATE TABLE pet_special_effect_issue (
            pet_id INTEGER NOT NULL,
            effect_name TEXT NOT NULL,
            candidate_kind TEXT NOT NULL,
            candidate_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            context TEXT,
            updated_at REAL NOT NULL,
            PRIMARY KEY (pet_id, effect_name, candidate_kind, candidate_id, reason)
        );
        """
    )
    ordered_facts = sorted(
        facts.facts,
        key=lambda fact: (
            fact.pet_id,
            fact.sort_id is None,
            fact.sort_id or 0,
            fact.discovery_index,
        ),
    )
    connection.executemany(
        """
        INSERT INTO pet_special_effect
            (
                pet_id, effect_key, glossary_id, status_id, name, description,
                sort_id, sort_kind, primary_rule, updated_at, display_in_pet_info
            )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                fact.pet_id,
                fact.effect_key,
                fact.glossary_id,
                fact.status_id,
                fact.name,
                fact.description,
                fact.sort_id,
                fact.sort_kind,
                fact.primary_rule,
                now,
                int(fact.display_in_pet_info),
            )
            for fact in ordered_facts
        ],
    )
    connection.executemany(
        """
        INSERT INTO pet_special_effect_icon
            (pet_id, effect_key, icon_kind, icon_asset_key, status_id, variant_value)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            (
                fact.pet_id,
                fact.effect_key,
                icon.kind,
                icon.key,
                icon.status_id,
                icon.variant_value,
            )
            for fact in ordered_facts
            for icon in fact.icons
        ],
    )
    connection.executemany(
        """
        INSERT INTO pet_special_effect_icon_candidate
            (pet_id, effect_key, status_id, icon_asset_key)
        VALUES (?, ?, ?, ?)
        """,
        [
            (f.pet_id, f.effect_key, sid, key)
            for f in ordered_facts
            for sid, key in sorted(f.icon_candidates.items())
        ],
    )
    connection.executemany(
        'INSERT INTO pet_special_effect_artwork_evidence VALUES (?,?,?,?,?)',
        [
            (f.pet_id, f.effect_key, kind, key, rule)
            for f in ordered_facts
            for (kind, key), rules in sorted(f.icon_evidence.items())
            for rule in sorted(rules)
        ],
    )
    source_rows = [
        (
            fact.pet_id,
            fact.effect_key,
            source.kind,
            source.id,
            source.rule,
            source.detail,
            now,
        )
        for fact in ordered_facts
        for source in sorted(
            fact.sources | fact.display_sources,
            key=lambda source: (
                source.kind,
                source.id,
                source.rule,
                source.detail or '',
            ),
        )
    ]
    connection.executemany(
        """
        INSERT INTO pet_special_effect_source
            (
                pet_id, effect_key, source_kind, source_id, resolution_rule,
                source_detail, updated_at
            )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        source_rows,
    )
    contexts: dict[tuple[int, str, str, int, str], set[str]] = defaultdict(set)
    for issue in issues:
        key = (
            issue.pet_id,
            issue.effect_name,
            issue.candidate_kind,
            issue.candidate_id,
            issue.reason,
        )
        values = contexts[key]
        if issue.context:
            values.add(issue.context)
    issue_rows = [
        (*key, '\n\n'.join(sorted(values)) or None, now)
        for key, values in sorted(contexts.items())
    ]
    connection.executemany(
        """
        INSERT INTO pet_special_effect_issue
            (pet_id, effect_name, candidate_kind, candidate_id, reason, context, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        issue_rows,
    )
    return len(ordered_facts), len(source_rows), len(issue_rows)


def replace_pet_special_effect_facts(
    connection: sqlite3.Connection,
    *,
    now: float,
    available_icon_keys: frozenset[str] | None = None,
) -> PetSpecialEffectBuildSummary:
    """Replace published special-effect facts in one DB."""
    facts, issues = collect_pet_special_effect_facts(
        connection, available_icon_keys=available_icon_keys
    )
    fact_count, source_count, issue_count = _replace_special_effect_tables(
        connection,
        facts,
        issues,
        now,
    )
    return PetSpecialEffectBuildSummary(
        facts=fact_count,
        sources=source_count,
        issues=issue_count,
    )


__all__ = ['PetSpecialEffectBuildSummary', 'replace_pet_special_effect_facts']
