import struct

import pytest

from solaris.parse.parsers.suit import SuitParser


def _text(value: str) -> bytes:
    raw = value.encode()
    return struct.pack('<H', len(raw)) + raw


@pytest.mark.parametrize('note', ['', '<b>全部战斗有效</b>'])
def test_suit_root_text_precedes_item_flag(note: str) -> None:
    data = (
        b'\x01'
        + _text(note)
        + struct.pack('<?i?iiii', True, 2, True, 2, 11, 12, 5)
        + _text('套装')
        + _text('说明')
        + struct.pack('<fi', 1.5, 7)
        + struct.pack('<?i', False, 6)
        + _text('B')
        + _text('')
        + struct.pack('<fi', 0, 0)
    )
    root = SuitParser().parse(data)['root']
    assert root['_cdata'] == note
    assert [row['id'] for row in root['item']] == [5, 6]
    assert root['item'][0]['cloths'] == [11, 12]
    assert root['item'][1]['cloths'] == []
    with pytest.raises(ValueError, match='trailing'):
        SuitParser().parse(data + b'x')
    with pytest.raises((ValueError, IndexError, EOFError)):
        SuitParser().parse(data[:-1])


def test_suit_root_without_items() -> None:
    assert SuitParser().parse(b'\x01' + _text('note') + b'\x00')['root'] == {
        '_cdata': 'note',
        'item': [],
    }
