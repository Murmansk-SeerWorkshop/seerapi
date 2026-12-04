"""Autocard Buff 配置解析器"""

from typing import TypedDict
from typing_extensions import NotRequired

from ..base import BaseParser
from ..bytes_reader import BytesReader
from ._autocard_layout import read_record_layout


class AutocardBuffInfo(TypedDict):
    """Autocard Buff 信息条目"""

    is_bf_battle_effect: int
    is_cold_wave_effect: int
    is_death_effect: int
    is_growth_effect: int
    is_manifest_effect: NotRequired[int]
    is_place_effect: int
    is_select: NotRequired[int]
    buff_des: str
    buff_object: str
    buff_param: str
    effect_icon: str
    id: int


class AutocardBuffConfig(TypedDict):
    """Autocard Buff 配置数据"""

    data: list[AutocardBuffInfo]


class AutocardBuffParser(BaseParser[AutocardBuffConfig]):
    """解析 autocardBuff.bytes 配置文件"""

    @classmethod
    def source_config_filename(cls) -> str:
        return 'autocardBuff.bytes'

    @classmethod
    def parsed_config_filename(cls) -> str:
        return 'autocardBuff.json'

    def parse(self, data: bytes) -> AutocardBuffConfig:
        reader = BytesReader(data)
        result = AutocardBuffConfig(data=[])

        if not reader.ReadBoolean():
            if reader.remaining():
                raise ValueError('Unexpected trailing autocard buff data')
            return result

        count = reader.ReadSignedInt()
        if count < 0 or count > reader.remaining() // 32:
            raise ValueError('Invalid autocard buff count')
        if not count and not reader.remaining():
            return result

        return AutocardBuffConfig(
            data=read_record_layout(reader, count, self._read_records)
        )

    @staticmethod
    def _read_records(
        reader: BytesReader, count: int, extended: bool
    ) -> list[AutocardBuffInfo]:
        records: list[AutocardBuffInfo] = []
        for _ in range(count):
            is_bf_battle_effect = reader.ReadSignedInt()
            is_cold_wave_effect = reader.ReadSignedInt()
            is_death_effect = reader.ReadSignedInt()
            is_growth_effect = reader.ReadSignedInt()
            is_manifest_effect = reader.ReadSignedInt() if extended else None
            is_place_effect = reader.ReadSignedInt()
            is_select = reader.ReadSignedInt() if extended else None
            buff_des = reader.ReadUTFBytesWithLength()
            buff_object = reader.ReadUTFBytesWithLength()
            buff_param = reader.ReadUTFBytesWithLength()
            effect_icon = reader.ReadUTFBytesWithLength()
            id_val = reader.ReadSignedInt()

            record = AutocardBuffInfo(
                is_bf_battle_effect=is_bf_battle_effect,
                is_cold_wave_effect=is_cold_wave_effect,
                is_death_effect=is_death_effect,
                is_growth_effect=is_growth_effect,
                is_place_effect=is_place_effect,
                buff_des=buff_des,
                buff_object=buff_object,
                buff_param=buff_param,
                effect_icon=effect_icon,
                id=id_val,
            )
            if is_manifest_effect is not None:
                record['is_manifest_effect'] = is_manifest_effect
            if is_select is not None:
                record['is_select'] = is_select
            records.append(record)

        if reader.remaining() or len({record['id'] for record in records}) != count:
            raise ValueError('Trailing bytes or duplicate autocard buff IDs')
        return records
