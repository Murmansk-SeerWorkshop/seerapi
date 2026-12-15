from typing import TypedDict

from ..base import BaseParser
from ..bytes_reader import BytesReader


class PvpCostModeVoteInfo(TypedDict):
    adjust: int
    id: int
    officialsetpet: str
    previousresultpet: str
    previousresultshowtime: int
    ranklimit1: int
    ranklimit2: int
    subkey: int
    time1: int
    time2: int
    type: int
    votenumber: int
    votepet: str


class PvpCostModeVoteConfig(TypedDict):
    item: list[PvpCostModeVoteInfo]


class PvpCostModeVoteParser(BaseParser[PvpCostModeVoteConfig]):
    @classmethod
    def source_config_filename(cls) -> str:
        return 'pvpCostMode_vote.bytes'

    @classmethod
    def parsed_config_filename(cls) -> str:
        return 'pvpCostMode_vote.json'

    def parse(self, data: bytes) -> PvpCostModeVoteConfig:
        reader = BytesReader(data)
        result: PvpCostModeVoteConfig = {'item': []}

        if not data or data[0] not in (0, 1):
            raise ValueError('pvpCostMode_vote: invalid presence flag')
        if not reader.ReadBoolean():
            if not reader.eof():
                raise ValueError('pvpCostMode_vote: trailing data')
            return result

        count = reader.ReadSignedInt()
        # Ten int32 fields and three uint16 string lengths at minimum.
        if count < 0 or count > reader.remaining() // 46:
            raise ValueError('pvpCostMode_vote: invalid record count')
        for _ in range(count):
            item: PvpCostModeVoteInfo = {
                'adjust': reader.ReadSignedInt(),
                'id': reader.ReadSignedInt(),
                'officialsetpet': reader.ReadUTFBytesWithLength(),
                'previousresultpet': reader.ReadUTFBytesWithLength(),
                'previousresultshowtime': reader.ReadSignedInt(),
                'ranklimit1': reader.ReadSignedInt(),
                'ranklimit2': reader.ReadSignedInt(),
                'subkey': reader.ReadSignedInt(),
                'time1': reader.ReadSignedInt(),
                'time2': reader.ReadSignedInt(),
                'type': reader.ReadSignedInt(),
                'votenumber': reader.ReadSignedInt(),
                'votepet': reader.ReadUTFBytesWithLength(),
            }
            result['item'].append(item)

        if not reader.eof():
            raise ValueError('pvpCostMode_vote: trailing data')
        return result
