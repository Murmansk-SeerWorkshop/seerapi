from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

import pytest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / 'scripts' / 'apply_portrait_snapshot.py'
)
SCRIPT_ROOT = SCRIPT_PATH.parent
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))
SPEC = importlib.util.spec_from_file_location('apply_portrait_snapshot', SCRIPT_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError
applier = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = applier
SPEC.loader.exec_module(applier)

BASE = 'a' * 40
REVISION = 'b' * 40
REPO = 'Murmansk-SeerWorkshop/seer-unity-assets'
CORRECTED_SHA256 = 'c' * 64
NEW_SHA256 = 'd' * 64
PIXELS_1289 = '1' * 64
PIXELS_15829 = '2' * 64
BLOB_1289 = 'e' * 40
BLOB_15829 = 'f' * 40
LEGACY_WRONG_BLOB = '9' * 40


def _manifest_payload(
    *,
    base: str = BASE,
    revision: str | None = REVISION,
    entries: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        'format': applier.FORMAT,
        'snapshot': {
            'repository': REPO,
            'ref': 'portrait-corrected-20261209',
            'revision': revision,
        },
        'source': {'base_revision': base},
        'entries': entries
        if entries is not None
        else {
            '1289': {
                'path': 'newseer/assets/art/ui/assets/pet/body/1289.png',
                'blob_sha1': BLOB_1289,
                'sha256': CORRECTED_SHA256,
                'pixels_sha256': PIXELS_1289,
            }
        },
    }


def test_incremental_reference_plan_requires_exact_blob_and_valid_pixels(tmp_path):
    snapshot = applier.PortraitSnapshot.from_payload(_manifest_payload())
    path = 'newseer/assets/art/ui/assets/pet/head/1289.png'
    source = f'{REPO}@{BASE}:{path}#blob:{BLOB_1289}'
    bound = source.replace(BASE, REVISION)
    pixels = [200, 200, PIXELS_1289]
    db = tmp_path / 'previous.sqlite'
    with sqlite3.connect(db) as connection:
        connection.execute(
            'CREATE TABLE seerapi_metadata(key TEXT PRIMARY KEY,value TEXT)'
        )
        connection.executemany(
            'INSERT INTO seerapi_metadata VALUES (?,?)',
            [
                ('portrait_asset_base_revision', BASE),
                ('official_art_v1', json.dumps({'references': {bound: pixels}})),
            ],
        )
    prior = applier.prior_metadata(db, full=False)
    assert applier.reference_plan([source], prior, snapshot) == ({bound: pixels}, [])
    for invalid in (
        applier.prior_metadata(db, full=True),
        {**prior, 'official_art_v1': 'broken'},
        {**prior, 'portrait_asset_base_revision': 'changed'},
        {
            **prior,
            'official_art_v1': json.dumps({'references': {bound: [0, 0, 'bad']}}),
        },
    ):
        assert applier.reference_plan([source], invalid, snapshot) == ({}, [path])
    assert applier.reference_plan(
        [source.replace(BLOB_1289, BLOB_15829)], prior, snapshot
    ) == ({}, [path])


def test_proof_changes_with_evidence_or_output():
    snapshot = applier.PortraitSnapshot.from_payload(_manifest_payload())
    keys = applier.verification_keys(snapshot, b'original')
    assert keys == applier.verification_keys(snapshot, b'original')
    assert keys != applier.verification_keys(snapshot, b'changed')
    changed = applier.PortraitSnapshot.from_payload(
        _manifest_payload(revision='1' * 40)
    )
    assert keys != applier.verification_keys(changed, b'original')


def _database(tmp_path: Path, *, revision: str = BASE) -> sqlite3.Connection:
    connection = sqlite3.connect(tmp_path / 'seerapi-data.sqlite')
    connection.execute(
        'CREATE TABLE seerapi_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)'
    )
    connection.execute(
        'CREATE TABLE pet_portrait_correction (display_id INTEGER PRIMARY KEY)'
    )
    connection.executemany(
        'INSERT INTO seerapi_metadata (key, value) VALUES (?, ?)',
        [
            ('config_package_version', '20261207161641'),
            (
                applier.RENDER_ASSET_MANIFEST_REPOSITORIES_KEY,
                json.dumps(
                    {
                        'default': {'repository': REPO, 'revision': revision},
                        'mount': {
                            'repository': 'Murmansk-SeerWorkshop/seerapi',
                            'revision': 'm' * 40,
                        },
                    },
                    separators=(',', ':'),
                ),
            ),
            (applier.RENDER_ASSET_MANIFEST_REVISION_KEY, 'old'),
        ],
    )
    connection.execute(
        """
        CREATE TABLE render_asset_manifest (
            asset_kind TEXT NOT NULL,
            asset_key TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            release_revision TEXT NOT NULL,
            available INTEGER NOT NULL,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (asset_kind, asset_key)
        )
        """
    )
    rows = [
        (
            'pet_body',
            '1289',
            '',
            '20261207161641',
            1,
            f'{REPO}@{BASE}:newseer/assets/art/ui/assets/pet/body/1289.png#blob:{LEGACY_WRONG_BLOB}',
        ),
        (
            'pet_body',
            '70',
            '',
            '20261207161641',
            1,
            f'{REPO}@{BASE}:newseer/assets/art/ui/assets/pet/body/70.png#blob:{BLOB_15829}',
        ),
        (
            'pet_head',
            '1289',
            '',
            '20261207161641',
            1,
            f'{REPO}@{BASE}:newseer/assets/art/ui/assets/pet/head/1289.png#blob:{BLOB_1289}',
        ),
        (
            'soulmark_icon_png',
            '1289',
            's' * 64,
            '20261207161641',
            1,
            'ConfigPackage/effectIcon.bytes#ffdec-original-timeline-sprite-v1',
        ),
    ]
    connection.executemany(
        'INSERT INTO render_asset_manifest VALUES (?, ?, ?, ?, ?, ?, ?)',
        [(*row, 1.0) for row in rows],
    )
    connection.commit()
    return connection


def test_get_manifest_payload_round_trips(tmp_path: Path) -> None:
    path = tmp_path / 'portrait-assets.json'
    path.write_text(json.dumps(_manifest_payload()), encoding='utf-8')

    snapshot = applier.load_snapshot(path)

    assert snapshot.revision == REVISION
    assert snapshot.base_revision == BASE
    assert tuple(entry.display_id for entry in snapshot.entries) == ('1289',)
    assert snapshot.entries[0].pixels_sha256 == PIXELS_1289
    assert snapshot.normalized()['format'] == applier.FORMAT


def test_manifest_without_revision_requires_stamping() -> None:
    payload = _manifest_payload(revision=None)

    with pytest.raises(applier.PortraitSnapshotError, match='pass --revision'):
        applier.PortraitSnapshot.from_payload(payload)

    stamped = applier.PortraitSnapshot.from_payload(
        payload, revision=REVISION, ref='portrait-corrected-20261209'
    )
    assert stamped.revision == REVISION
    assert stamped.ref == 'portrait-corrected-20261209'


@pytest.mark.parametrize(
    ('mutation', 'match'),
    [
        (lambda payload: payload.update(format='other'), 'unexpected manifest format'),
        (lambda payload: payload.update(entries=[]), 'entries object'),
        (
            lambda payload: payload.update(
                snapshot={
                    'repository': 'other/repo',
                    'ref': 'tag',
                    'revision': REVISION,
                }
            ),
            'unexpected asset repository',
        ),
        (
            lambda payload: payload.update(
                snapshot={'repository': REPO, 'ref': 'tag', 'revision': 'main'}
            ),
            'full commit SHA',
        ),
        (
            lambda payload: payload.update(source={'base_revision': REVISION}),
            'must differ',
        ),
    ],
)
def test_manifest_rejects_invalid_payload(mutation, match) -> None:
    payload = _manifest_payload()
    mutation(payload)
    with pytest.raises(applier.PortraitSnapshotError, match=match):
        applier.PortraitSnapshot.from_payload(payload)


def test_apply_rewrites_default_snapshot_and_binds_corrections(tmp_path: Path) -> None:
    connection = _database(tmp_path)
    snapshot = applier.PortraitSnapshot.from_payload(
        _manifest_payload(
            entries={
                '1289': {
                    'path': 'newseer/assets/art/ui/assets/pet/body/1289.png',
                    'blob_sha1': BLOB_1289,
                    'sha256': CORRECTED_SHA256,
                    'pixels_sha256': PIXELS_1289,
                },
                '15829': {
                    'path': 'newseer/assets/art/ui/assets/pet/body/15829.png',
                    'blob_sha1': BLOB_15829,
                    'sha256': NEW_SHA256,
                    'pixels_sha256': PIXELS_15829,
                },
            }
        )
    )

    result = applier.apply_snapshot(
        connection, snapshot, release_revision='20261207161641'
    )

    rows = {
        (kind, key): (sha256, source)
        for kind, key, sha256, source in connection.execute(
            'SELECT asset_kind, asset_key, sha256, source FROM render_asset_manifest'
        )
    }
    assert result.corrected_rows == 1
    assert result.inserted_rows == 1
    assert result.dropped_legacy_table is True
    assert rows[('pet_body', '1289')][0] == CORRECTED_SHA256
    assert '#' + 'blob:' + BLOB_1289 in rows[('pet_body', '1289')][1]
    assert rows[('pet_body', '1289')][1].startswith(f'{REPO}@{REVISION}:')
    assert rows[('pet_body', '15829')][0] == NEW_SHA256
    assert rows[('pet_body', '15829')][1].startswith(f'{REPO}@{REVISION}:')
    assert rows[('pet_body', '15829')][1].endswith('#blob:' + BLOB_15829)
    assert rows[('pet_head', '1289')][1].startswith(f'{REPO}@{REVISION}:')
    assert rows[('soulmark_icon_png', '1289')][1].startswith('ConfigPackage/')
    metadata = dict(connection.execute('SELECT key, value FROM seerapi_metadata'))
    assert json.loads(metadata[applier.RENDER_ASSET_MANIFEST_REPOSITORIES_KEY])[
        'default'
    ] == {'repository': REPO, 'revision': REVISION}
    assert (
        json.loads(metadata[applier.RENDER_ASSET_MANIFEST_REPOSITORIES_KEY])['mount'][
            'revision'
        ]
        == 'm' * 40
    )
    assert len(metadata[applier.RENDER_ASSET_MANIFEST_REVISION_KEY]) == 64
    assert metadata[applier.RENDER_ASSET_MANIFEST_REVISION_KEY] != 'old'
    assert metadata['portrait_asset_revision'] == REVISION
    assert (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'pet_portrait_correction'"
        ).fetchone()
        is None
    )
    assert (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'pet_portrait_mapping'"
        ).fetchone()
        is None
    )


def test_apply_rejects_database_from_another_base(tmp_path: Path) -> None:
    connection = _database(tmp_path, revision='1' * 40)
    snapshot = applier.PortraitSnapshot.from_payload(_manifest_payload())

    with pytest.raises(applier.PortraitSnapshotError, match='base revision'):
        applier.apply_snapshot(connection, snapshot, release_revision='20261207161641')


def test_empty_snapshot_preserves_original_asset_identity(tmp_path: Path) -> None:
    connection = _database(tmp_path)
    payload = _manifest_payload()
    payload['entries'] = {}
    snapshot = applier.PortraitSnapshot.from_payload(payload)
    query = (
        'SELECT sha256, source FROM render_asset_manifest '
        "WHERE asset_kind = 'pet_body' AND asset_key = '1289'"
    )
    original_sha, original_source = connection.execute(query).fetchone()

    result = applier.apply_snapshot(
        connection, snapshot, release_revision='20261207161641'
    )

    assert result.corrected_rows == result.inserted_rows == 0
    assert connection.execute(query).fetchone() == (
        original_sha,
        original_source.replace(BASE, REVISION, 1),
    )


def test_apply_rejects_source_path_that_does_not_match_manifest(tmp_path: Path) -> None:
    connection = _database(tmp_path)
    connection.execute(
        'UPDATE render_asset_manifest SET source = ? '
        "WHERE asset_kind = 'pet_body' AND asset_key = '1289'",
        (
            f'{REPO}@{BASE}:newseer/assets/art/ui/assets/pet/body/1287.png#blob:{BLOB_1289}',
        ),
    )
    connection.commit()
    snapshot = applier.PortraitSnapshot.from_payload(_manifest_payload())

    with pytest.raises(
        applier.PortraitSnapshotError, match='does not match manifest path'
    ):
        applier.apply_snapshot(connection, snapshot, release_revision='20261207161641')


def test_verify_remote_tree_checks_every_entry() -> None:
    snapshot = applier.PortraitSnapshot.from_payload(_manifest_payload())
    good = {'type': 'file', 'sha': BLOB_1289}
    applier.verify_remote_tree(snapshot, download_json=lambda url: good)

    with pytest.raises(applier.PortraitSnapshotError, match='has no'):
        applier.verify_remote_tree(snapshot, download_json=lambda url: {})
    with pytest.raises(
        applier.PortraitSnapshotError, match='does not match manifest blob'
    ):
        applier.verify_remote_tree(
            snapshot, download_json=lambda url: {'type': 'file', 'sha': '0' * 40}
        )
