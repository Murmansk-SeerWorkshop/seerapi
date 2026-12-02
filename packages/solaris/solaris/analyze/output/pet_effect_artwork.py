"""Select illustrations for already-resolved effects. No identity writes here."""

from collections import defaultdict
from collections.abc import Iterable
import sqlite3

from .pet_effect_icon_candidates import candidate_icon_rows
from .pet_effect_icon_identity import direct_icon_matches
from .pet_effect_visibility import assign_pet_info_visibility
from .pet_special_effect_types import (
    ArtworkMatch,
    EffectResolutionIssue,
    SpecialEffectFactAccumulator,
)


def accept_artwork(
    matches: Iterable[ArtworkMatch],
    issues: list[EffectResolutionIssue],
    *,
    independent_editions: bool = False,
) -> None:
    groups: dict[tuple[int, str, str], list[ArtworkMatch]] = defaultdict(list)
    for match in matches:
        groups[match.fact.pet_id, match.fact.effect_key, match.icon.kind].append(match)
    for (_, _, kind), offers in sorted(groups.items()):
        fact = offers[0].fact
        existing = {i.key for i in fact.icons if i.kind == kind}
        keys = {m.icon.key for m in offers}
        # In one namespace a branch or reference cannot displace an explicit ID.
        # Independent state siblings are selected separately as display candidates.
        interpretations = {m.icon for m in offers}
        if (len(interpretations) > 1 and not independent_editions) or (
            existing and keys - existing
        ):
            for m in offers:
                if m.icon not in fact.icons:
                    issues.append(
                        EffectResolutionIssue(
                            fact.pet_id,
                            fact.name,
                            kind,
                            m.icon.status_id or 0,
                            'conflicting_artwork',
                            m.icon.key,
                        )
                    )
            continue
        for m in offers:
            identity = kind, m.icon.key
            if m.icon.key not in existing:
                fact.icons.append(m.icon)
                existing.add(m.icon.key)
            fact.icon_evidence.setdefault(identity, set()).add(m.rule)
            if m.source is not None:
                fact.sources.add(m.source)


def resolve_effect_artwork(
    connection: sqlite3.Connection,
    facts: SpecialEffectFactAccumulator,
    issues: list[EffectResolutionIssue],
) -> None:
    accept_artwork(direct_icon_matches(connection, facts, issues), issues)
    # Named branches justify hiding an otherwise empty parent. Finalize this
    # before borrowing an illustration or calculating visible status siblings.
    assign_pet_info_visibility(connection, facts, issues)
    by_key = {(f.pet_id, f.effect_key): f for f in facts.facts}
    for pet, effect, sid, key in candidate_icon_rows(connection, facts.facts):
        fact = by_key[pet, effect]
        if key is not None:
            if ('sign_buff', key) in fact.icon_evidence:
                continue
            fact.icon_evidence['sign_buff', key] = {'matching_status_definition'}
        fact.icon_candidates[sid] = key
