"""Display-only fallback for exact, related glossary definitions."""

from collections import defaultdict
import sqlite3

from .pet_effect_glossary_artwork import _status_configs
from .pet_special_effect_types import ArtworkMatch, EffectIcon, SpecialEffectFact


def related_glossary_exact_artwork(
    connection: sqlite3.Connection, facts: list[SpecialEffectFact]
) -> list[ArtworkMatch]:
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE name='render_asset_manifest'"
    ).fetchone():
        return []
    available = {
        key
        for (key,) in connection.execute(
            "SELECT asset_key FROM render_asset_manifest WHERE asset_kind='sign_buff' AND available=1"
        )
    }
    by_name: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    for sid, config in _status_configs(connection).items():
        if isinstance(config.get('dec'), str):
            by_name[config['dec']].append((sid, config))
    matches = []
    for fact in facts:
        if (
            not fact.display_in_pet_info
            or fact.status_id is not None
            or fact.icons
            or fact.icon_candidates
            or not fact.description
            or not fact.sources
            or any(source.kind != 'glossary_link' for source in fact.sources)
        ):
            continue
        rows = by_name.get(fact.name, [])
        if len(rows) != 1:
            continue
        sid, config = rows[0]
        if (
            str(sid) not in available
            or config.get('des') != fact.description
            or config.get('class_name') not in ('', '*')
            or any(
                config.get(k) != []
                for k in ('frame', 'show_monster', 'sp_icon', 'sp_tips', 'sp_des')
            )
        ):
            continue
        matches.append(
            ArtworkMatch(
                fact,
                EffectIcon('sign_buff', str(sid)),
                'related_glossary_exact_definition',
            )
        )
    return matches
