from struct import pack

import pytest

from solaris.parse.parsers.autocard_buff import AutocardBuffParser
from solaris.parse.parsers.autocard_season import AutocardSeasonParser


def _row(flags: tuple[int, ...], buff_id: int) -> bytes:
    values = (b'Buff description', b'Target', b'a_b', b'1')
    return pack(f'<{len(flags)}i', *flags) + _strings(*values) + pack('<i', buff_id)


def _strings(*values: bytes) -> bytes:
    return b''.join(pack('<H', len(value)) + value for value in values)


@pytest.mark.parametrize('extended', [False, True])
def test_full_autocard_buff_layout(extended: bool) -> None:
    flags = (1, 0, 1, 0, 17, 1, 23) if extended else (1, 0, 1, 0, 1)
    raw = pack('<Bi', 1, 2) + _row(flags, 10001) + _row(flags, 10002)
    rows = AutocardBuffParser().parse(raw)['data']
    assert [row['id'] for row in rows] == [10001, 10002]
    assert rows[0]['buff_des'] == 'Buff description'
    assert rows[0]['is_place_effect'] == 1
    if extended:
        assert rows[0].get('is_manifest_effect') == 17
        assert rows[0].get('is_select') == 23
    else:
        assert 'is_manifest_effect' not in rows[0]
        assert 'is_select' not in rows[0]
    for malformed in (raw[:-1], raw + b'\0'):
        with pytest.raises(ValueError, match='layout'):
            AutocardBuffParser().parse(malformed)


def test_autocard_buff_rejects_duplicate_ids() -> None:
    row = _row((1, 0, 1, 0, 0), 10001)
    with pytest.raises(ValueError, match='layout'):
        AutocardBuffParser().parse(pack('<Bi', 1, 2) + row + row)


@pytest.mark.parametrize('extended', [False, True])
def test_season_reward_alignment(extended: bool) -> None:
    def row(season_id: int) -> bytes:
        return (
            _strings(b'5', b'407101', b'407102')
            + pack('<i', season_id)
            + _strings(b'407103', b'Season', b'0_2000', b'407104', *(b'1_2_3',) * 6)
            + (_strings(b'1728636', b'autoseason_S3_icon') if extended else b'')
            + _strings(*(b'9_334_1',) * 6)
        )

    raw = pack('<Bi', 1, 2) + row(1) + row(2)
    rows = AutocardSeasonParser().parse(raw)['data']
    assert [record['id'] for record in rows] == [1, 2]
    assert rows[0]['scorereward6'] == '1_2_3'
    assert rows[0]['seasonreward1'] == '9_334_1'
    assert rows[0].get('seasoncoin') == ('1728636' if extended else None)
    assert rows[0].get('seasonicon') == ('autoseason_S3_icon' if extended else None)
    for malformed in (raw[:-1], raw + b'\0'):
        with pytest.raises(ValueError, match='layout'):
            AutocardSeasonParser().parse(malformed)
