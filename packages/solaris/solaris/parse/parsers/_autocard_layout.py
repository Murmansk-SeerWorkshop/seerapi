from collections.abc import Callable
from struct import error as StructError
from typing import TypeVar

from ..bytes_reader import BytesReader

_Record = TypeVar('_Record')


def read_record_layout(
    reader: BytesReader,
    count: int,
    read_records: Callable[[BytesReader, int, bool], list[_Record]],
) -> list[_Record]:
    """Choose a layout only when exactly one consumes the complete table."""
    start = reader.position
    candidates = []
    errors = []
    for extended in (True, False):
        reader.seek(start)
        try:
            records = read_records(reader, count, extended)
            if reader.remaining():
                raise ValueError('Unexpected trailing data')
            candidates.append(records)
        except (ValueError, IndexError, StructError) as exc:
            errors.append(exc)
    if not candidates:
        raise ValueError('Invalid autocard record layout') from errors[0]
    if len(candidates) != 1:
        raise ValueError('Ambiguous autocard record layout')
    return candidates[0]
