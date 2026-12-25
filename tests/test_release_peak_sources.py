from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import struct
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from release_peak_sources import (
    parse_official_peak,
    parse_official_peak_records,
    replace_official_peak,
    validate_official_peak_source,
)

VERSION = '20261113190033'
SOURCE = 'https://newseer.61.com/Assets/StandaloneWindows64/ConfigPackage/08dfdb04c492b4a26d0547bae5b585d0'
REAL_ROWS = json.loads(
    (Path(__file__).parent / 'fixtures/official_peak_cost_20261113.json').read_text(
        'utf-8'
    )
)['item']
SEASON = {'id': 1, 'beginning': '2026_10_16 10:00:00', 'ending': '2027_1_8 10:00:00'}


def publish(conn, data):
    replace_official_peak(conn, data, source_version=VERSION, source_url=SOURCE)


def text(value: str) -> bytes:
    raw = value.encode()
    return struct.pack('<H', len(raw)) + raw


def activity(begin='2026_10_16 10:00:00', end='2027_1_8 10:00:00') -> bytes:
    return (
        struct.pack('<?i', True, 1)
        + text(begin)
        + text(end)
        + struct.pack('<i', 1)
        + text('season')
        + struct.pack('<4i', 12, 0, 0, 0)
        + text('')
    )


def costs(season=20261016, month=1020261016, pets='700001') -> bytes:
    return (
        struct.pack('<?iii', True, 1, 35, 1)
        + text('pool')
        + text(pets)
        + struct.pack('<ii', month, season)
        + text('2026_10_23 10:00:00')
    )


def test_common_season_and_cost_rotation_remain_distinct() -> None:
    data = parse_official_peak(activity(), costs(), b'\0')
    assert data.start.strftime('%Y%m%d') == '20261016'
    assert data.end.strftime('%Y%m%d') == '20270108'
    assert data.pools[0].end.strftime('%Y%m%d') == '20261023'
    assert data.pools[0].pets == (700001,)


@pytest.mark.parametrize('payload', [costs(season=20260904), costs(month=1020261309)])
def test_inconsistent_package_cannot_publish(payload: bytes) -> None:
    with pytest.raises(ValueError, match=r'inconsistent|invalid'):
        parse_official_peak(activity(), payload, b'\0')


def test_publication_replaces_stale_season_and_pool_with_utc_storage() -> None:
    conn = sqlite3.connect(':memory:')
    conn.executescript("""
        CREATE TABLE peak_season(id INTEGER, start_time TEXT, end_time TEXT);
        CREATE TABLE peak_cost_pool(id INTEGER, cost INTEGER, name TEXT, start_time TEXT, end_time TEXT);
        CREATE TABLE pet(id INTEGER, peak_cost_pool_id INTEGER);
        INSERT INTO pet VALUES(700001,8);
        INSERT INTO peak_cost_pool VALUES(8,8,'old','old','old');
        INSERT INTO peak_season VALUES(1,'old','old');
    """)
    with conn:
        publish(conn, parse_official_peak(activity(), costs(), b'\0'))
    row = conn.execute('SELECT start_time,end_time FROM peak_season').fetchone()
    assert datetime.fromisoformat(row[0]) == datetime(2026, 10, 16, 2)
    assert datetime.fromisoformat(row[1]) == datetime(2027, 1, 8, 2)
    assert conn.execute('SELECT peak_cost_pool_id FROM pet').fetchone() == (35,)
    with pytest.raises(ValueError, match='unpublished pet'), conn:
        publish(conn, parse_official_peak(activity(), costs(pets='700002'), b'\0'))
    assert conn.execute('SELECT peak_cost_pool_id FROM pet').fetchone() == (35,)
    conn.close()


@contextmanager
def official_database(tmp_path, rows=None):
    rows = REAL_ROWS if rows is None else rows
    source = tmp_path / 'unity'
    source.mkdir()
    (source / 'pvpCostMode_cost.json').write_text(
        json.dumps({'item': rows}), encoding='utf-8'
    )
    (source / 'activityTimeUpdateConfig.json').write_text(
        json.dumps({'root': {'item': [SEASON]}}), encoding='utf-8'
    )
    (source / '.version').write_text(VERSION)
    data = parse_official_peak_records([SEASON], rows, [])
    conn = sqlite3.connect(':memory:')
    conn.executescript(
        'CREATE TABLE peak_season(id INTEGER,start_time TEXT,end_time TEXT); CREATE TABLE peak_cost_pool(id INTEGER,cost INTEGER,name TEXT,start_time TEXT,end_time TEXT); CREATE TABLE pet(id INTEGER PRIMARY KEY,peak_cost_pool_id INTEGER);'
    )
    conn.executemany(
        'INSERT INTO pet(id) VALUES(?)',
        [(pet,) for pool in data.pools for pet in pool.pets],
    )
    publish(conn, data)
    conn.executemany(
        'INSERT INTO seerapi_metadata VALUES(?,?)',
        [('config_package_version', VERSION), ('config_bundle_url', SOURCE)],
    )
    conn.commit()
    try:
        yield conn, data
    finally:
        conn.close()


# Public ConfigPackage 20261211145553, bundle da133bcec918b3ede2aadca5261a6b79.
MASTER = bytes.fromhex(
    '01020000000000000001000000320033355f333537373b32305f343933305f333331313b'
    '31305f343439365f333432353b365f343837355f343336315f3337303501000000000000'
    '004a0032305f333537373b31305f333938365f333738385f333433325f333331313b365f'
    '343933335f343933305f343439365f333739375f333432353b305f343837355f34333631'
    '5f3337303554293501a01e126b007b196b01000000050000003100343933333b34393131'
    '3b343339343b343338363b343238373b333938363b333739373b333739313b333738383b'
    '3334333200000000020000002c0032305f343637373b31305f343132353b365f34363631'
    '5f333938333b305f343633355f333639375f3336373001000000000000004b0033355f34'
    '3637373b32305f343335345f343132355f333733393b31305f343636315f333938335f33'
    '3838365f333430373b365f343633355f343539395f343432315f333639375f3336373054'
    '293501a01e126b007b196b02000000050000003b00343931323b343836363b343831363b'
    '343632303b343539393b343434343b343432313b343335343b333838363b333733393b33'
    '3430373b33323337'
)


def test_current_unity_vote_layout():
    from solaris.parse.parsers.pvp_cost_mode_vote import PvpCostModeVoteParser

    row = (
        struct.pack('<ii', 0, 2)
        + text('20_4677')
        + struct.pack('<ii', 1, 0)
        + text('35_4677')
        + struct.pack('<iiiii', 20261204, 1796349600, 1796832000, 2, 5)
        + text('4912;4866')
    )
    payload = struct.pack('<?i', True, 2) + row * 2
    parser = PvpCostModeVoteParser()
    first, second = parser.parse(payload)['item']
    assert first == second
    assert first['resultpet'] == '35_4677'
    assert first['ranklimit1'] == 1
    assert first['subkey'] == 20261204
    assert 'previousresultpet' not in first
    for invalid in (payload[:-1], payload + b'x'):
        with pytest.raises((ValueError, IndexError)):
            parser.parse(invalid)


def test_master_vote_projection(tmp_path):
    data = parse_official_peak(activity(), costs(), MASTER)
    up, down = data.votes
    assert up[:5] == (
        1,
        20261204,
        1,
        '2026-12-04 02:00:00.000000',
        '2026-12-09 16:00:00.000000',
    )
    assert down[:3] == (2, 20261204, 2)
    assert json.loads(up[5])[:3] == [4933, 4911, 4394]
    assert len(json.loads(down[5])) == 12
    with official_database(tmp_path) as (conn, baseline):
        assert not conn.execute('SELECT * FROM peak_master_vote').fetchall()
        rows = list(data.vote_rows)
        rows.extend(
            dict(
                r, subkey=20261211, time1=r['time1'] + 604800, time2=r['time2'] + 604800
            )
            for r in data.vote_rows
        )
        publish(conn, parse_official_peak_records([SEASON], baseline.source_rows, rows))
        assert conn.execute('SELECT count(*) FROM peak_master_vote').fetchone()[0] == 4
        validate_official_peak_source(
            conn, tmp_path, expected_source_url=SOURCE, expected_vote_rows=rows
        )
        conn.execute("UPDATE peak_master_vote SET candidate_ids_json='[]'")
        with pytest.raises(ValueError, match='Master votes'):
            validate_official_peak_source(
                conn, tmp_path, expected_source_url=SOURCE, expected_vote_rows=rows
            )


@pytest.mark.parametrize(
    'changes',
    [
        {'type': 1},
        {'time2': 0},
        {'subkey': 0},
        {'votepet': '1;1'},
        {'votepet': '1;;2'},
        {'time1': 1796349601},
    ],
)
def test_invalid_master_group(changes):
    up, down = parse_official_peak(activity(), costs(), MASTER).vote_rows
    with pytest.raises(ValueError, match='master vote'):
        parse_official_peak_records([SEASON], REAL_ROWS, [up, dict(down, **changes)])


def test_master_vote_requires_one_consistent_pair_per_round():
    first = parse_official_peak(activity(), costs(), MASTER)
    up, down = first.vote_rows
    with pytest.raises(ValueError, match='Incomplete'):
        parse_official_peak_records([SEASON], REAL_ROWS, [up])
    with pytest.raises(ValueError, match='Overlapping'):
        parse_official_peak_records(
            [SEASON], REAL_ROWS, [up, down, dict(up, subkey=2), dict(down, subkey=2)]
        )
    assert not parse_official_peak(activity(), costs(), b'\x01\0\0\0\0').votes


def test_master_vote_empty_publication_requires_evidence(tmp_path):
    with official_database(tmp_path) as (conn, _):
        assert not conn.execute('SELECT 1 FROM peak_master_vote').fetchall()
        conn.execute("DELETE FROM seerapi_metadata WHERE key='peak_master_vote_source'")
        with pytest.raises(ValueError, match='peak_master_vote_source'):
            validate_official_peak_source(
                conn, tmp_path, expected_source_url=SOURCE, expected_vote_rows=[]
            )


@pytest.mark.parametrize(
    'payload', [MASTER[:-1], MASTER + b'x', b'', b'\x01' + b'\xff' * 4, b'\0x', b'\x02']
)
def test_invalid_master_binary(payload):
    with pytest.raises((ValueError, IndexError)):
        parse_official_peak(activity(), costs(), payload)


def test_real_current_cost_rows_are_preserved_not_fixed_or_omitted(tmp_path):
    with official_database(tmp_path) as (conn, data):
        assert len(data.source_rows) == 5
        assert len(data.pools) == len(data.time_anomalies) == 4
        assert {pool.cost for pool in data.pools} == {35, 20, 10, 6}
        assert all(pool.start > pool.end for pool in data.pools)
        raw = json.loads(
            conn.execute(
                "SELECT value FROM seerapi_metadata WHERE key='peak_cost_pool_source'"
            ).fetchone()[0]
        )
        assert raw['rows'] == REAL_ROWS
        assert raw['source'] == SOURCE
        assert raw['config_version'] == VERSION
        assert (
            validate_official_peak_source(
                conn, tmp_path, expected_source_url=SOURCE, expected_vote_rows=[]
            )
            == 4
        )


@pytest.mark.parametrize(
    'tamper',
    [
        'omit_mark',
        'fake_mark',
        'fix_date',
        'source_row',
        'omit_pool',
        'pet_link',
        'source_version',
        'source_url',
    ],
)
def test_source_contract_rejects_tampering(tmp_path, tamper):
    with official_database(tmp_path) as (conn, _):
        if tamper in {'omit_mark', 'fake_mark'}:
            key = 'peak_cost_pool_time_anomalies'
            doc = json.loads(
                conn.execute(
                    'SELECT value FROM seerapi_metadata WHERE key=?', (key,)
                ).fetchone()[0]
            )
            if tamper == 'omit_mark':
                doc['items'].pop()
            else:
                doc['items'][0]['cost'] = 999
            conn.execute(
                'UPDATE seerapi_metadata SET value=? WHERE key=?',
                (json.dumps(doc), key),
            )
        elif tamper == 'fix_date':
            conn.execute(
                "UPDATE peak_cost_pool SET end_time='2026-12-01 02:00:00.000000' WHERE cost=35"
            )
        elif tamper == 'source_row':
            key = 'peak_cost_pool_source'
            doc = json.loads(
                conn.execute(
                    'SELECT value FROM seerapi_metadata WHERE key=?', (key,)
                ).fetchone()[0]
            )
            doc['rows'][0]['time'] = '2026_12_1 10:00:00'
            conn.execute(
                'UPDATE seerapi_metadata SET value=? WHERE key=?',
                (json.dumps(doc), key),
            )
        elif tamper == 'omit_pool':
            conn.execute('DELETE FROM peak_cost_pool WHERE cost=35')
        elif tamper == 'pet_link':
            conn.execute('UPDATE pet SET peak_cost_pool_id=NULL WHERE id=5000')
        else:
            key = (
                'config_package_version'
                if tamper == 'source_version'
                else 'config_bundle_url'
            )
            conn.execute(
                'UPDATE seerapi_metadata SET value=? WHERE key=?', ('forged', key)
            )
        with pytest.raises(ValueError, match=r'differs|differ'):
            validate_official_peak_source(
                conn, tmp_path, expected_source_url=SOURCE, expected_vote_rows=[]
            )


def test_corrected_official_dates_clear_stale_anomaly_markers(tmp_path):
    with official_database(tmp_path) as (conn, _):
        corrected = [dict(row, time='2026_12_11 10:00:00') for row in REAL_ROWS]
        (tmp_path / 'unity/pvpCostMode_cost.json').write_text(
            json.dumps({'item': corrected})
        )
        publish(conn, parse_official_peak_records([SEASON], corrected, []))
        assert (
            validate_official_peak_source(
                conn, tmp_path, expected_source_url=SOURCE, expected_vote_rows=[]
            )
            == 0
        )
        assert (
            json.loads(
                conn.execute(
                    "SELECT value FROM seerapi_metadata WHERE key='peak_cost_pool_time_anomalies'"
                ).fetchone()[0]
            )['items']
            == []
        )


@pytest.mark.parametrize(
    'change',
    [
        {'time': '2026_02_29 10:00:00'},
        {'cost': -1},
        {'subkeyMonth': 1020261301},
        {'subkeyTotal': 20260904},
        {'pet': '5000;5000'},
        {'pet': 'not-a-pet'},
    ],
)
def test_other_source_errors_remain_fatal(change):
    with pytest.raises(ValueError, match=r'.+'):
        parse_official_peak_records(
            [SEASON], [dict(REAL_ROWS[0], **change), *REAL_ROWS[1:]], []
        )


def test_zero_length_range_is_explicitly_marked():
    row = dict(REAL_ROWS[0], time='2026_11_13 10:00:00')
    data = parse_official_peak_records([SEASON], [row], [])
    assert data.pools[0].start == data.pools[0].end
    assert data.time_anomalies[0]['code'] == 'invalid_time_range'


@pytest.mark.parametrize(
    'raw', [costs() + b'\x00', costs()[:-1], b'\x01\xff\xff\xff\xff', b'\x00\x00']
)
def test_malformed_wire_data_is_not_a_time_anomaly(raw):
    with pytest.raises((ValueError, IndexError), match=r'.+'):
        parse_official_peak(activity(), raw, b'\0')


def test_duplicate_ids_costs_and_cross_pool_pet_assignments_remain_fatal():
    for change in (
        {'id': REAL_ROWS[0]['id']},
        {'cost': REAL_ROWS[0]['cost']},
        {'pet': REAL_ROWS[0]['pet']},
    ):
        with pytest.raises(ValueError, match='duplicate'):
            parse_official_peak_records(
                [SEASON], [REAL_ROWS[0], dict(REAL_ROWS[1], **change)], []
            )
