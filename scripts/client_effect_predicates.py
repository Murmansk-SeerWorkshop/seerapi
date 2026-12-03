"""Read direct pet-ID predicates from the official status-ID dispatch switch."""

from __future__ import annotations

from collections.abc import Callable
import struct
from typing import Any, cast

import dnfile

if __package__:
    from .preview_window_dll import _method_il, _row_for_name
else:
    from preview_window_dll import _method_il, _row_for_name

MANAGER = 'module.battle.buffview.NewBuffViewManager'
CodeReference = tuple[int, int, str, str, str]


def _token(il: bytes, offset: int) -> int:
    return int.from_bytes(il[offset : offset + 4], 'little')


def direct_dispatch_references(
    dispatch: bytes, method_name: Callable[[int], str], body: Callable[[int], bytes]
) -> tuple[CodeReference, ...]:
    # Verify the selector and complete case bodies, not names like "CanShowSignN".
    if (
        len(dispatch) < 26
        or dispatch[:13] != bytes.fromhex('022c06032c03052d02162a026f')
        or method_name(_token(dispatch, 13))
        != 'core.config.signIcon_fight.IItemItem.get_id'
        or dispatch[17:22] != bytes.fromhex('0a06175945')
    ):
        return ()
    count = _token(dispatch, 22)
    end = 26 + 4 * count
    if not 0 < count <= 4096 or end > len(dispatch):
        return ()
    results = []
    for offset, (delta,) in enumerate(struct.iter_unpack('<i', dispatch[26:end]), 1):
        pos = end + delta
        if (
            not 0 <= pos <= len(dispatch) - 7
            or dispatch[pos : pos + 2] != b'\x05\x28'
            or dispatch[pos + 6] != 0x2A
        ):
            continue
        token = _token(dispatch, pos + 2)
        name = method_name(token)
        if not name.startswith(MANAGER + '.'):
            continue
        predicate = body(token)
        if (
            len(predicate) < 15
            or predicate[:2] != b'\x02\x6f'
            or predicate[6] != 0x6F
            or predicate[-3:] != b'\xfe\x01\x2a'
            or method_name(_token(predicate, 2))
            != 'module.battle.BaseFighterModel.get_info'
            or method_name(_token(predicate, 7)) != 'core.model.FightPetInfo.get_petID'
        ):
            continue
        literal = predicate[11:-3]
        if len(literal) == 5 and literal[0] == 0x20:
            pet = int.from_bytes(literal[1:], 'little', signed=True)
        elif len(literal) == 2 and literal[0] == 0x1F:
            pet = int.from_bytes(literal[1:], 'little', signed=True)
        elif len(literal) == 1 and 0x16 <= literal[0] <= 0x1E:
            pet = literal[0] - 0x16
        else:
            continue
        if pet > 0:
            results.append(
                (offset, pet, f'SignBuffView_{offset}', name, f'{token:#010x}')
            )
    return tuple(results)


def extract_code_references(dll: bytes) -> tuple[CodeReference, ...]:
    image = dnfile.dnPE(data=dll, clr_lazy_load=True)
    try:
        net = cast(Any, image.net)
        types, methods = net.mdtables.TypeDef, net.mdtables.MethodDef
        idx = _row_for_name(types, 'NewBuffViewManager')
        manager, following = types.rows[idx : idx + 2]
        if str(manager.TypeNamespace) != 'module.battle.buffview':
            return ()

        def qualified(token: int) -> str:
            index = token & 0xFFFFFF
            if token >> 24 != 6 or not 1 <= index <= methods.num_rows:
                return ''
            lo, hi = 0, types.num_rows
            while lo < hi:
                mid = (lo + hi) // 2
                if types.rows[mid].struct.MethodList_Index <= index:
                    lo = mid + 1
                else:
                    hi = mid
            if lo == 0:
                return ''
            t = types.rows[lo - 1]
            return f'{t.TypeNamespace}.{t.TypeName}.{methods.rows[index - 1].Name}'

        def body(token: int) -> bytes:
            return _method_il(image, methods.rows[(token & 0xFFFFFF) - 1].Rva)

        dispatch = [
            0x06000000 | i
            for i in range(
                manager.struct.MethodList_Index, following.struct.MethodList_Index
            )
            if str(methods.rows[i - 1].Name) == 'CanShow'
        ]
        return (
            direct_dispatch_references(body(dispatch[0]), qualified, body)
            if len(dispatch) == 1
            else ()
        )
    except (ValueError, IndexError, AttributeError):
        # A different client build may not use this dispatch layout.
        return ()
    finally:
        image.close()
