import struct

import pytest

from solaris.parse.parsers.sign_icon_fight import SignIconFightParser


def string(value: str) -> bytes:
    raw = value.encode()
    return struct.pack('<H', len(raw)) + raw


def record(ident: int, args_type: int) -> bytes:
    return (
        string('desc')
        + string('number')
        + struct.pack('<i', args_type)
        + string('Status')
        + string('dec')
        + struct.pack('<?i', True, 1)
        + string('frame')
        + struct.pack('<ii?ii', ident, 1, False, 2, 3)
        + bytes(3)
        + string('tips')
    )


def test_latest_status_layout() -> None:
    data = struct.pack('<??i', True, True, 2) + record(1, -7) + record(2, 0)
    parser = SignIconFightParser()
    rows = parser.parse(data)['config']['item']
    assert [(r['id'], r['args_type']) for r in rows] == [(1, -7), (2, 0)]
    assert rows[0]['class_name'] == 'Status'
    assert rows[0]['frame'] == ['frame']
    assert rows[1]['tips'] == 'tips'
    with pytest.raises(ValueError, match='Unconsumed signIcon_fight'):
        parser.parse(data + b'x')
    with pytest.raises((ValueError, IndexError, EOFError, struct.error)):
        parser.parse(data[:-1])
