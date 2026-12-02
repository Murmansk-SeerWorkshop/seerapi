"""Corroborate directly linked terms and share their artwork, not their ownership."""

from __future__ import annotations

from collections import defaultdict
from html import unescape
import json
import re
import sqlite3

from .pet_effect_profile_definitions import profile_wording_difference
from .pet_special_effect_types import (
    ArtworkMatch,
    EffectIcon,
    EffectSource,
    SpecialEffectFact,
    SpecialEffectFactAccumulator,
)


def _marked(fact: SpecialEffectFact) -> bool:
    return any(
        s.rule in ('skill_highlight_exact', 'soulmark_highlight_exact')
        for s in fact.sources
    )


def _direct(fact: SpecialEffectFact) -> bool:
    return any(s.rule == 'direct_pet_glossary' for s in fact.sources)


def _description(text: str) -> str:
    # Only list punctuation and whitespace are presentation variants. Keep numeric operators.
    return (
        re.sub(r'\s+', '', text.replace('\\n', '\n'))
        .translate(str.maketrans('，、', ',,'))
        .removesuffix('。')
    )


_FOOTNOTE = re.compile(r'(?:下场保留|最多\s*([0-9]+)\s*回合)')


def _split_footnotes(text: str) -> tuple[str, frozenset[tuple[str, str]]] | None:
    body = text.strip().removesuffix('。').rstrip()
    notes: dict[str, str] = {}
    while (end := max(body.rfind('；'), body.rfind(';'))) >= 0:
        match = _FOOTNOTE.fullmatch(body[end + 1 :].strip())
        if match is None:
            break
        kind = 'turns' if match[1] is not None else 'retain'
        if kind in notes:
            return None
        notes[kind] = match[1] or 'retain'
        body = body[:end].rstrip()
    if not body or _FOOTNOTE.fullmatch(body):
        return None
    return body, frozenset(notes.items())


def differs_only_by_footnotes(term_text: str, state_text: str) -> bool:
    term, state = _split_footnotes(term_text), _split_footnotes(state_text)
    if term is None or state is None or term[0] != state[0]:
        return False
    # A strict subset allows omitted notes, not conflicting limits or policies.
    return term[1] < state[1] or state[1] < term[1]


def _definition_with_separate_turn_counter(term: str, state: str, config: dict) -> bool:
    """Pair the illustration when the tooltip renders the timer separately."""
    if config.get('is_show_num') != 1 or config.get('num_des') != '剩余回合':
        return False
    scoped = re.fullmatch(r'[1-9][0-9]*回合内[，,](.+)', term)
    # The source descriptions and the runtime counter are left untouched.
    # This only covers an omitted leading duration, never conflicting durations.
    return bool(
        scoped is not None
        and scoped[1] == state
        and re.match(r'[0-9]+回合内', state) is None
        and _split_footnotes(state) is not None
    )


def _same_profile_definition_with_round_wording(term: str, state: str) -> bool:
    # Retain both descriptions. This pairs a picture, not the combat clocks.
    # Require exact complete clauses except the one display word, including
    # material after it and a second independent clause.
    return (
        term.count('成功则1回合内') == 1
        and '；' in term.partition('成功则1回合内')[2]
        and term.replace('成功则1回合内', '成功则当回合', 1) == state
    )


def _matches_record_masks(description: str, rows: object) -> bool:
    """Verify every displayed prefix and every bit, not just the final list."""
    if not isinstance(rows, list) or not 2 <= len(rows) <= 8:
        return False
    count = len(rows)
    numeral = '一二三四五六七八'[count - 1]
    match = re.fullmatch(
        rf'战斗开始时，获得([\w、]+)(?:{count}|{numeral})项记录。?', description
    )
    if not match:
        return False
    labels = match[1].split('、')
    if len(labels) != count or len(set(labels)) != count or not all(labels):
        return False
    return rows == [
        f'{(1 << n) - 1}_{"、".join(labels[:n])}' for n in range(1, count + 1)
    ]


def _attachment_grant_matches(
    connection: sqlite3.Connection,
    fact: SpecialEffectFact,
    state: str,
    num_desc: object,
) -> bool:
    term_body, _, limit = (fact.description or '').rpartition('；')
    state_body, _, scope = state.rpartition('；')
    cap = re.fullmatch(r'最高([1-9][0-9]*)([层道枚支])', limit)
    if (
        not term_body
        or term_body != state_body
        or cap is None
        or num_desc != f'剩余{cap[2]}数'
        or scope != '当前附着于所有攻击技能'
        or not _direct(fact)
    ):
        return False
    skill_ids = sorted(
        s.id
        for s in fact.sources
        if s.kind == 'skill' and s.rule == 'skill_highlight_exact'
    )
    tables = {
        name
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if (
        not skill_ids
        or not {'skilleffectlink', 'skill_effect_in_use'} <= tables
        or not connection.execute(
            "SELECT 1 FROM pragma_table_info('skill_effect_in_use') WHERE name='args'"
        ).fetchone()
    ):
        return False
    grant = (
        f'[sprite name=iconHit]获得{cap[1]}{cap[2]}[color=#f35555]{fact.name}[/color]'
        '并附着至自身的攻击技能'
    )
    # The exact standalone grant has only one argument, the attached stack count.
    expected_args = [int(cap[1])]
    placeholders = ','.join('?' for _ in skill_ids)
    for (raw_args,) in connection.execute(
        'SELECT e.args FROM skill_effect_in_use e '
        'JOIN skilleffectlink l ON e.id=l.effect_in_use_id '
        f'WHERE l.skill_id IN ({placeholders}) AND e.analyze_info=?',
        (*skill_ids, grant),
    ):
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else None
        except ValueError:
            continue
        if (
            isinstance(args, list)
            and len(args) == 1
            and type(args[0]) is int
            and args == expected_args
        ):
            return True
    return False


def _summon_alias_matches(
    connection: sqlite3.Connection, fact: SpecialEffectFact, state: str
) -> bool:
    description = fact.description or ''
    if not _direct(fact) or not re.match(r'[^；，。]+系额外精灵；', description):
        return False
    intro, separator, tail = description.partition('；场上每有一只')
    full_name, comma, mechanics = tail.partition('，')
    title, dot, alias = full_name.partition('·')
    if (
        not separator
        or not title
        or not dot
        or alias != fact.name
        or not comma
        or not mechanics
        or state != f'{intro}{separator}{alias}{comma}{mechanics}'
    ):
        return False
    tables = {
        name
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if (
        not {'skill', 'skillinpetorm', 'skilleffectlink', 'skill_effect_in_use'}
        <= tables
    ):
        return False
    # The complete name is an official move, not an arbitrary removable prefix.
    moves = connection.execute(
        'SELECT id FROM skill WHERE name=?', (full_name,)
    ).fetchall()
    if len(moves) != 1:
        return False
    (move_id,) = moves[0]
    if not any(
        (s.kind, s.id, s.rule) == ('skill', move_id, 'skill_highlight_exact')
        for s in fact.sources
    ) or {
        p
        for (p,) in connection.execute(
            'SELECT pet_id FROM skillinpetorm WHERE skill_id=?', (move_id,)
        )
    } != {fact.pet_id}:
        return False
    suffix = re.escape(f'在己方场上召唤1只[color=#f35555]{alias}[/color]')
    clause = re.compile(r'\[sprite name=iconHit\](?:若[^，。；]+，则)?' + suffix)
    return any(
        clause.fullmatch(raw) is not None
        for (raw,) in connection.execute(
            'SELECT e.analyze_info FROM skill_effect_in_use e '
            'JOIN skilleffectlink l ON l.effect_in_use_id=e.id WHERE l.skill_id=?',
            (move_id,),
        )
        if isinstance(raw, str)
    )


def _partner_pp_effect_matches(
    connection: sqlite3.Connection,
    fact: SpecialEffectFact,
    state: str,
    counter: object,
) -> bool:
    if not _direct(fact) or not any(
        s.kind == 'soulmark' and s.rule == 'soulmark_highlight_exact'
        for s in fact.sources
    ):
        return False
    trigger, comma, details = state.partition('，')
    when = '对方在场精灵的PP值被清除时'
    if trigger != when or not comma or fact.description != f'{when[:-1]}后，{details}':
        return False
    mechanism = re.fullmatch(
        rf'{re.escape(fact.name)}([^；，。]+且消耗[1-9][0-9]*([具枚只道]))；'
        r'对方在场精灵下场时，每受到过([1-9][0-9]*点上述伤害，下只精灵出战时.+)；'
        r'上限([1-9][0-9]*)\2',
        details,
    )
    if mechanism is None or counter != f'当前{mechanism[2]}数':
        return False
    if not connection.execute(
        "SELECT 1 FROM pragma_table_info('pet_partner_upgrade') WHERE name='source'"
    ).fetchone():
        return False
    partner = connection.execute(
        'SELECT p.name, u.before_description, u.after_description '
        'FROM pet_partner_upgrade u JOIN pet p ON p.id=u.pet_id '
        "WHERE u.pet_id=? AND u.source='ConfigPackage/partnerEffectUpgrade.bytes#normalized-v1'",
        (fact.pet_id,),
    ).fetchone()
    if partner is None:
        return False
    pet_name, before, after = partner
    if (
        not isinstance(pet_name, str)
        or not pet_name
        or not mechanism[3]
        .partition('下只精灵出战时')[2]
        .startswith(f'{pet_name}吸取其')
    ):
        return False
    # Compare the entire explicitly named partner caption, not an unmarked mention.
    # This separate, per-pet record uses the state's trigger. Preserve both originals.
    expected = (
        f'对手的PP值被清除时，{fact.name}{mechanism[1]}，'
        f'对方在场精灵下场时，每受到{mechanism[3]}；上限{mechanism[4]}{mechanism[2]}'
    )
    label = f'{fact.name}：'
    definitions = [
        line.strip()[len(label) :]
        for document in (before, after)
        for line in document.splitlines()
        if line.strip().startswith(label)
    ]
    return definitions == [expected]


def _confirmed_followup_matches(
    connection: sqlite3.Connection, fact: SpecialEffectFact, state: str, counter: object
) -> bool:
    if not _direct(fact) or counter != '当前篇数':
        return False
    pattern = (
        r'([^，；。]+)每次行动结束后，若本回合所选技能的([^，；。]+)效果生效且条件满足，'
        r'\1会抹除一篇'
        + re.escape(fact.name)
        + r'，抹除成功后进行一次额外行动触发\2效果，最多累计([1-9][0-9]*)篇'
    )
    match = re.fullmatch(pattern, state)
    if match is None:
        return False
    actor, event, limit = match.groups()
    if fact.description != (
        f'{actor}每次行动结束后，若本回合所选技能的{event}效果生效且条件满足，'
        f'{actor}会抹除一篇{fact.name}以进行一次额外行动执行{event}效果，最多累计{limit}篇，下场保留'
    ):
        return False
    souls = {
        s.id
        for s in fact.sources
        if s.kind == 'soulmark' and s.rule == 'soulmark_highlight_exact'
    }
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if not souls or not {'soulmark', 'petsoulmarklink', 'pet_effect_panel'} <= tables:
        return False
    expected_soul = (
        f'{event}：{actor}技能中的{event}效果不因原本的行动而触发，每次行动结束后，'
        f'若本回合所选技能的{event}效果生效且条件满足，则{actor}会抹除一篇{fact.name}，'
        f'抹除成功后进行一次额外行动以触发对应的{event}'
    )
    expected_panel = (
        f'<indent=0><sprite=0><indent=16>{event}：',
        f'<indent=16><sprite=3><indent=32>{actor}的技能中的{event}效果不会仅因原本的行动而触发',
        f'<indent=16><sprite=3><indent=32>每次行动结束后，如果本回合所选技能的效果生效且{event}的条件满足，'
        f'{actor}会抹除一篇{fact.name}',
        f'<indent=32><sprite=4><indent=48>抹除成功后，{actor}会进行一次额外行动，触发{event}效果',
    )
    evidence = []
    for soul_id, raw, panel in connection.execute(
        'SELECT s.id,s.desc,p.description FROM pet_effect_panel p JOIN soulmark s ON s.id=p.effecticonid '
        'JOIN petsoulmarklink l ON l.soulmark_id=s.id AND l.pet_id=p.pet_id WHERE p.pet_id=?',
        (fact.pet_id,),
    ):
        if (
            soul_id not in souls
            or not isinstance(raw, str)
            or not isinstance(panel, str)
        ):
            continue
        sections = [part for part in raw.split('|') if part.startswith(f'{event}：')]
        if sections != [expected_soul]:
            continue
        lines = [
            unescape(re.sub(r'</?b>|<color=#[0-9a-fA-F]+>|</color>', '', line.strip()))
            for line in panel.splitlines()
        ]
        starts = [i for i, line in enumerate(lines) if line == expected_panel[0]]
        if (
            len(starts) == 1
            and tuple(lines[starts[0] : starts[0] + 4]) == expected_panel
        ):
            evidence.append(soul_id)
    return len(evidence) == 1


def _record_predicate_matches(
    connection: sqlite3.Connection, fact: SpecialEffectFact, state: str
) -> bool:
    # Only the repeated predicate may be absent; the conditions and both objects
    # remain explicit. This is illustration evidence, not a rewrite of the term.
    start = '若自身没有异常状态记录，则对手进入异常状态时自身记录该异常状态；'
    tail = '若自身没有技能类型记录，则自身使用技能后'
    if (
        state != f'{start}{tail}记录该技能类型'
        or fact.description != f'{start}{tail}该技能类型'
        or not _direct(fact)
    ):
        return False
    sources = {
        s.id
        for s in fact.sources
        if s.kind == 'soulmark' and s.rule == 'soulmark_highlight_exact'
    }
    tables = {
        n
        for (n,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if not sources or not {'soulmark', 'petsoulmarklink'} <= tables:
        return False
    name = re.escape(fact.name)
    cycle = re.compile(
        rf'战斗开始时，自身进入{name}状态；自身受到致死伤害时，退出{name}以消除'
        r'对手的能力提升状态、回合类效果并重生'
    )
    label = f'[color=#f35555]{fact.name}[/color]'
    accepted = set()
    for sid, raw, rich in connection.execute(
        'SELECT s.id,s.desc,s.analyze_desc FROM soulmark s JOIN petsoulmarklink p '
        'ON p.soulmark_id=s.id WHERE p.pet_id=?',
        (fact.pet_id,),
    ):
        if sid not in sources or not isinstance(raw, str) or not isinstance(rich, str):
            continue
        clause = rich.split('|', 1)[0]
        if (
            f'进入{label}状态' in clause
            and f'退出{label}' in clause
            and cycle.fullmatch(raw.split('|', 1)[0])
            and cycle.fullmatch(
                re.sub(
                    r'\[sprite name=dot[1-5]\]|\[color=#[0-9A-Fa-f]{6}\]|\[/color\]',
                    '',
                    clause,
                )
            )
        ):
            accepted.add(sid)
    return accepted == sources


def _component_count_matches(
    connection: sqlite3.Connection, fact: SpecialEffectFact, state: str
) -> bool:
    match = re.fullmatch(
        r'阵亡的([^，；。]+系)额外精灵；([^，；。]+)每剥离1项对手的系别，本场战斗'
        r'([^，；。]+)附加的伤害提升([1-9][0-9]*)点；\2每回合首次造成致死伤害时，'
        r'所有能力值提升([1-9][0-9]*)点；\2行动阶段结束时，若对手所处的异常状态达到'
        r'([1-9][0-9]*)种，则消耗1具并秒杀对手；下场保留',
        state,
    )
    if match is None or not _direct(fact):
        return False
    element, actor, action, bonus, stats, ailments = match.groups()
    if fact.description != (
        f'阵亡的{element}额外精灵；{actor}剥离对手的系别时，每剥离1种单系别本场战斗'
        f'{action}附加的伤害提升{bonus}点；{actor}每回合首次造成致死伤害时，'
        f'所有能力值提升{stats}点；{actor}行动阶段结束时，若对手所处的异常状态达到'
        f'{ailments}种，则消耗1具并秒杀对手；下场保留'
    ):
        return False
    required = {
        'pet': {'id', 'name'},
        'skillinpetorm': {'pet_id', 'skill_id'},
        'skilleffectlink': {'skill_id', 'effect_in_use_id'},
        'skill_effect_in_use': {'id', 'info', 'analyze_info'},
    }
    for table, columns in required.items():
        if not columns <= {
            r[1] for r in connection.execute(f'PRAGMA table_info({table})')
        }:
            return False
    pet = connection.execute(
        'SELECT name FROM pet WHERE id=?', (fact.pet_id,)
    ).fetchone()
    if pet is None or actor != pet[0].partition('·')[0]:
        return False
    refs = {
        s.id
        for s in fact.sources
        if s.kind == 'skill' and s.rule == 'skill_highlight_exact'
    }
    mark = f'[color=#f35555]{fact.name}[/color]'
    summon = (
        f'[sprite name=iconInherent]战斗开始时，为自身召唤1具{fact.name}，'
        f'自身登场时，令双方1只阵亡精灵消逝以召唤1具{mark}'
    )
    strip_one = re.compile(
        r'若对手不为普通系则剥离对手的系别，每剥离出1种单系别附加1种控制类异常状态，'
        r'每有1种异常状态未触发自身下[1-9][0-9]*次行动结束后进行额外行动以触发'
        + re.escape(action)
        + r'：附加[1-9][0-9]*点所剥夺系别的伤害'
    )
    summons, counters = set(), set()
    for skill, raw, rich in connection.execute(
        'SELECT l.skill_id,e.info,e.analyze_info FROM skillinpetorm p '
        'JOIN skilleffectlink l ON l.skill_id=p.skill_id '
        'JOIN skill_effect_in_use e ON e.id=l.effect_in_use_id WHERE p.pet_id=?',
        (fact.pet_id,),
    ):
        if skill in refs and rich == summon:
            summons.add(skill)
        if isinstance(raw, str) and strip_one.fullmatch(raw):
            counters.add(skill)
    return any(source != counter for source in summons for counter in counters)


def _marked_definition_matches(
    connection: sqlite3.Connection,
    facts: list[SpecialEffectFact],
    configs: dict[int, dict],
    available: set[str],
    candidates: set[tuple[int, str]],
) -> list[ArtworkMatch]:
    unique_glossaries = {
        name: (gid, description)
        for name, gid, description in connection.execute(
            'SELECT name,MIN(id),MIN(desc) FROM glossary_entry GROUP BY name HAVING COUNT(*)=1'
        )
    }
    by_name: dict[str, list[int]] = defaultdict(list)
    for sid, cfg in configs.items():
        if isinstance(cfg.get('dec'), str):
            by_name[cfg['dec']].append(sid)
    # Snapshot stronger evidence before adding any presentation-only artwork.
    mapped = {
        f.glossary_id
        for f in facts
        if f.status_id is not None or f.icons or (f.pet_id, f.effect_key) in candidates
    }
    result = []
    for f in facts:
        if (
            not f.display_in_pet_info
            or f.glossary_id is None
            or unique_glossaries.get(f.name) != (f.glossary_id, f.description)
            or f.glossary_id in mapped
            or not f.description
            or not _marked(f)
        ):
            continue
        ids = by_name.get(f.name, ())
        if len(ids) != 1 or str(ids[0]) not in available:
            continue
        sid = ids[0]
        cfg = configs[sid]
        if (
            cfg.get('class_name') not in ('', '*')
            or not isinstance(cfg.get('des'), str)
            or not _stable_base_art(cfg)
            or any(cfg.get(key) != [] for key in ('frame', 'sp_tips'))
        ):
            continue
        if (
            _direct(f)
            and cfg['des'] == ''
            and cfg.get('tips') == f.name
            and _matches_record_masks(f.description, cfg.get('sp_des'))
        ):
            rule = 'marked_glossary_cumulative_record_masks'
        elif cfg.get('sp_des') != []:
            continue
        elif (
            f.description == cfg['des'] and _split_footnotes(f.description) is not None
        ):
            rule = 'marked_glossary_exact_definition'
        elif differs_only_by_footnotes(f.description, cfg['des']):
            rule = 'marked_glossary_one_sided_footnote'
        elif _definition_with_separate_turn_counter(f.description, cfg['des'], cfg):
            rule = 'profile_glossary_separate_turn_counter'
        elif _same_profile_definition_with_round_wording(f.description, cfg['des']):
            rule = 'profile_glossary_round_wording'
        elif cfg.get('is_show_num') == 1 and _attachment_grant_matches(
            connection, f, cfg['des'], cfg.get('num_des')
        ):
            rule = 'marked_glossary_explicit_attachment_grant'
        elif _summon_alias_matches(connection, f, cfg['des']):
            rule = 'marked_glossary_summon_move_alias'
        elif cfg.get('is_show_num') == 1 and _partner_pp_effect_matches(
            connection, f, cfg['des'], cfg.get('num_des')
        ):
            rule = 'marked_glossary_verified_partner_definition'
        elif cfg.get('is_show_num') == 1 and _confirmed_followup_matches(
            connection, f, cfg['des'], cfg.get('num_des')
        ):
            rule = 'marked_glossary_confirmed_followup'
        elif (
            cfg.get('is_show_num') == 0
            and cfg.get('num_des') == ''
            and _record_predicate_matches(connection, f, cfg['des'])
        ):
            rule = 'marked_glossary_verified_record_ellipsis'
        elif _component_count_matches(connection, f, cfg['des']):
            rule = 'marked_glossary_verified_component_count'
        elif cfg.get('is_show_num') == 1 and (
            profile_rule := profile_wording_difference(
                f.name, f.description, cfg['des'], cfg.get('num_des')
            )
        ):
            rule = profile_rule
        else:
            continue
        result.append(ArtworkMatch(f, EffectIcon('sign_buff', str(sid)), rule))
    return result


def _status_configs(connection: sqlite3.Connection) -> dict[int, dict]:
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE name='special_effect_status_config'"
    ).fetchone():
        return {}
    return {
        sid: json.loads(raw)
        for sid, raw in connection.execute(
            'SELECT status_id,config_json FROM special_effect_status_config'
        )
    }


def corroborate_direct_terms(
    connection: sqlite3.Connection, facts: SpecialEffectFactAccumulator
) -> None:
    configs = _status_configs(connection)
    indexed: dict[tuple[str, str], list[int]] = defaultdict(list)
    for sid, cfg in configs.items():
        if cfg.get('dec') and cfg.get('des'):
            indexed[cfg['dec'].strip(), _description(cfg['des'])].append(sid)
    direct: dict[tuple[str, str], list[SpecialEffectFact]] = defaultdict(list)
    for f in facts.facts:
        if f.glossary_id is not None and f.description and _direct(f):
            direct[f.name, _description(f.description)].append(f)
    for key, group in direct.items():
        ids = indexed.get(key, ())
        if not key[1] or len(group) != 1 or len(ids) != 1:
            continue
        f, sid = group[0], ids[0]
        if (
            not _marked(f)
            or f.status_id is not None
            or any(
                other.pet_id == f.pet_id and other.status_id == sid
                for other in facts.facts
            )
        ):
            continue
        cfg = configs[sid]
        # Unscoped matching definitions identify illustrations, not an owned state.
        if not any(
            cfg.get(k)
            for k in ('frame', 'show_monster', 'sp_icon', 'sp_tips', 'sp_des')
        ):
            continue
        rules = cfg.get('show_monster', [])
        if not isinstance(rules, list) or any(
            not isinstance(rule, str)
            or not (match := re.fullmatch(r'\d+_(\d+)_([01])_[01]', rule))
            or (match[2] == '1' and int(match[1]) != f.pet_id)
            for rule in rules
        ):
            continue
        facts.add(
            pet_id=f.pet_id,
            name=f.name,
            description=f.description,
            glossary_id=f.glossary_id,
            status_id=sid,
            source=EffectSource('pet_glossary_status', sid, 'corroborated_direct_term'),
        )


def _stable_base_art(cfg: dict) -> bool:
    # The battle HUD can hide the icon or show a frame without changing the
    # PNG. It is not a visibility rule for a documented skill reference.
    if cfg.get('sp_icon') != []:
        return False
    rules = cfg.get('show_monster', [])
    return isinstance(rules, list) and all(
        isinstance(rule, str) and re.fullmatch(r'[0-9]+_[0-9]+_[01]_[01]', rule)
        for rule in rules
    )


def _explicit_profile_base(cfg: dict) -> bool:
    # Require an explicit base mapping, not the renderer's fallback for unknown
    # values. The reader gets the glossary illustration, not the donor's value.
    rows = cfg.get('sp_icon')
    if (
        not isinstance(rows, list)
        or not rows
        or cfg.get('sp_tips') != []
        or not _stable_base_art({**cfg, 'sp_icon': []})
    ):
        return False
    by_value = {}
    for row in rows:
        pair = (
            re.fullmatch(r'(0|[1-9][0-9]{0,9})_(0|[1-9][0-9]{0,9})', row)
            if isinstance(row, str)
            else None
        )
        if not pair or pair[1] in by_value:
            return False
        by_value[pair[1]] = pair[2]
    return by_value.get('0') == '0'


def _independent_binding(f: SpecialEffectFact) -> bool:
    # The glossary ID can also come from a marked skill or soulmark. The
    # status on that same fact must have a separately corroborated source.
    return (_marked(f) or _direct(f)) and any(
        s.rule
        in {
            'panel_heading_unique_status',
            'client_code_display',
            'client_conditional_display',
            'direct_status_show_monster',
            'corroborated_direct_term',
        }
        for s in f.sources
    )


def reference_artwork_matches(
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
    configs = _status_configs(connection)
    candidates = {(f.pet_id, f.effect_key) for f in facts if f.icon_candidates}
    owners: dict[int, list[SpecialEffectFact]] = defaultdict(list)
    bindings: dict[int, set[int]] = defaultdict(set)
    result = []
    for f in facts:
        if f.glossary_id is not None and f.status_id is not None:
            bindings[f.glossary_id].add(f.status_id)
            owners[f.glossary_id].append(f)
    for f in facts:
        if (
            f.glossary_id is None
            or not f.display_in_pet_info
            or f.status_id is not None
            or any(icon.kind == 'sign_buff' for icon in f.icons)
            or (f.pet_id, f.effect_key) in candidates
            or not (_marked(f) or _direct(f))
        ):
            continue
        ids = bindings.get(f.glossary_id, set())
        if len(ids) != 1:
            continue
        sid = next(iter(ids))
        icon = EffectIcon('sign_buff', str(sid), sid)
        cfg = configs.get(sid)
        if cfg is None or icon.key not in available:
            continue
        explicit_base = _marked(f) and _explicit_profile_base(cfg)
        if not explicit_base and not _stable_base_art(cfg):
            continue
        donors = owners[f.glossary_id]
        if not all(
            owner.display_in_pet_info
            and _independent_binding(owner)
            and (owner.pet_id, owner.effect_key) not in candidates
            and [i for i in owner.icons if i.kind == 'sign_buff'] == [icon]
            for owner in donors
        ):
            continue
        pet_ids = sorted(owner.pet_id for owner in donors)
        # Never attach the donor's status to the referring pet, even as icon metadata.
        source = EffectSource(
            'glossary_artwork',
            f.glossary_id,
            'referenced_glossary_artwork',
            json.dumps(
                {
                    **(
                        {'pet_id': pet_ids[0]}
                        if len(pet_ids) == 1
                        else {'pet_ids': pet_ids}
                    ),
                    'status_id': sid,
                    'icon_kind': icon.kind,
                    'icon_key': icon.key,
                    **({'base_mapping': '0_0'} if explicit_base else {}),
                },
                sort_keys=True,
            ),
        )
        result.append(
            ArtworkMatch(f, EffectIcon(icon.kind, icon.key), source.rule, source)
        )
    return result + _marked_definition_matches(
        connection, facts, configs, available, candidates
    )
