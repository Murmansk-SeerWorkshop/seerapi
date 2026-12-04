"""Autocard Season 配置解析器"""

from typing import TypedDict
from typing_extensions import NotRequired

from ..base import BaseParser
from ..bytes_reader import BytesReader
from ._autocard_layout import read_record_layout


class AutocardSeasonInfo(TypedDict):
    """Autocard Season 信息条目"""

    Drawing_times: str
    battletimes_userinfo: str
    currscores_userinfo: str
    id: int
    maxscores_userinfo: str
    name: str
    rankgroup: str
    reward_useinfo: str
    scorereward1: str
    scorereward2: str
    scorereward3: str
    scorereward4: str
    scorereward5: str
    scorereward6: str
    seasoncoin: NotRequired[str]
    seasonicon: NotRequired[str]
    seasonreward1: str
    seasonreward2: str
    seasonreward3: str
    seasonreward4: str
    seasonreward5: str
    seasonreward6: str


class AutocardSeasonConfig(TypedDict):
    """Autocard Season 配置数据"""

    data: list[AutocardSeasonInfo]


class AutocardSeasonParser(BaseParser[AutocardSeasonConfig]):
    """解析 autocardSeason.bytes 配置文件"""

    @classmethod
    def source_config_filename(cls) -> str:
        return 'autocardSeason.bytes'

    @classmethod
    def parsed_config_filename(cls) -> str:
        return 'autocardSeason.json'

    def parse(self, data: bytes) -> AutocardSeasonConfig:
        reader = BytesReader(data)
        result = AutocardSeasonConfig(data=[])

        if not reader.ReadBoolean():
            if reader.remaining():
                raise ValueError('Unexpected trailing autocard season data')
            return result

        count = reader.ReadSignedInt()
        if count < 0 or count > reader.remaining() // 40:
            raise ValueError('Invalid autocard season count')
        if not count and not reader.remaining():
            return result
        return AutocardSeasonConfig(
            data=read_record_layout(reader, count, self._read_records)
        )

    @staticmethod
    def _read_records(
        reader: BytesReader, count: int, extended: bool
    ) -> list[AutocardSeasonInfo]:
        records: list[AutocardSeasonInfo] = []
        read_text = reader.ReadUTFBytesWithLength
        for _ in range(count):
            record = AutocardSeasonInfo(
                Drawing_times=reader.ReadUTFBytesWithLength(),
                battletimes_userinfo=reader.ReadUTFBytesWithLength(),
                currscores_userinfo=reader.ReadUTFBytesWithLength(),
                id=reader.ReadSignedInt(),
                maxscores_userinfo=reader.ReadUTFBytesWithLength(),
                name=reader.ReadUTFBytesWithLength(),
                rankgroup=reader.ReadUTFBytesWithLength(),
                reward_useinfo=reader.ReadUTFBytesWithLength(),
                scorereward1=reader.ReadUTFBytesWithLength(),
                scorereward2=reader.ReadUTFBytesWithLength(),
                scorereward3=reader.ReadUTFBytesWithLength(),
                scorereward4=reader.ReadUTFBytesWithLength(),
                scorereward5=reader.ReadUTFBytesWithLength(),
                scorereward6=reader.ReadUTFBytesWithLength(),
                seasonreward1='',
                seasonreward2='',
                seasonreward3='',
                seasonreward4='',
                seasonreward5='',
                seasonreward6='',
            )
            if extended:
                record['seasoncoin'] = read_text()
                record['seasonicon'] = read_text()
            record['seasonreward1'] = read_text()
            record['seasonreward2'] = read_text()
            record['seasonreward3'] = read_text()
            record['seasonreward4'] = read_text()
            record['seasonreward5'] = read_text()
            record['seasonreward6'] = read_text()
            records.append(record)

        if len({record['id'] for record in records}) != count:
            raise ValueError('Duplicate autocard season IDs')
        return records
