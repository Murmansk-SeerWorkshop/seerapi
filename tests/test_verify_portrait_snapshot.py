from __future__ import annotations

import hashlib
import importlib.util
import io
from pathlib import Path
import sys

import pytest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / 'scripts' / 'verify_portrait_snapshot.py'
)
SCRIPT_ROOT = SCRIPT_PATH.parent
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))
SPEC = importlib.util.spec_from_file_location('verify_portrait_snapshot', SCRIPT_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError
verifier = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = verifier
SPEC.loader.exec_module(verifier)

from PIL import Image

BASE = 'a' * 40
REVISION = 'b' * 40
REPO = 'Murmansk-SeerWorkshop/seer-unity-assets'
OTHER_REPO_PATH = 'other/repo'


def _png(
    color: tuple[int, int, int, int], size: tuple[int, int], compress_level: int = 6
) -> bytes:
    buffer = io.BytesIO()
    Image.new('RGBA', size, color).save(
        buffer, format='PNG', compress_level=compress_level
    )
    return buffer.getvalue()


def _pixels(data: bytes) -> str:
    with Image.open(io.BytesIO(data)) as image:
        return hashlib.sha256(image.convert('RGBA').tobytes()).hexdigest()


def _payload(corrected: bytes, official: bytes) -> dict[str, object]:
    entry = {
        'path': 'newseer/assets/art/ui/assets/pet/body/1289.png',
        'blob_sha1': 'e' * 40,
        'sha256': hashlib.sha256(corrected).hexdigest(),
        'pixels_sha256': _pixels(corrected),
    }
    return {
        'format': 'seer-portrait-assets/1',
        'snapshot': {
            'repository': REPO,
            'ref': 'portrait-corrected-20261209',
            'revision': REVISION,
        },
        'source': {'base_revision': BASE},
        'entries': {'1289': entry},
    }


def _snapshot(corrected: bytes, official: bytes):
    return verifier.PortraitSnapshot.from_payload(_payload(corrected, official))


def _mirror_map(snapshot, corrected: bytes, official: bytes) -> dict[str, bytes]:
    raw = verifier._url(
        verifier.RAW_URL,
        repository=snapshot.repository,
        revision=snapshot.revision,
        path=snapshot.entries[0].path,
    )
    jsd = verifier._url(
        verifier.JSDELIVR_URL,
        repository=snapshot.repository,
        revision=snapshot.revision,
        path=snapshot.entries[0].path,
    )
    base = verifier._url(
        verifier.RAW_URL,
        repository=snapshot.repository,
        revision=snapshot.base_revision,
        path=snapshot.entries[0].path,
    )
    return {raw: corrected, jsd: corrected, base: official}


def test_verifies_both_mirrors_and_base_original() -> None:
    corrected = _png((1, 2, 3, 255), (2, 2))
    official = _png((0, 0, 0, 255), (2, 2))
    snapshot = _snapshot(corrected, official)
    mapping = _mirror_map(snapshot, corrected, official)

    report = verifier.verify_snapshot(snapshot, fetch_bytes=mapping.__getitem__)

    assert report['verified'] == 1
    assert report['entries'][0]['mirrors'] == ['jsdelivr', 'raw']


def test_rejects_bytes_sha256_mismatch() -> None:
    corrected = _png((1, 2, 3, 255), (2, 2))
    official = _png((0, 0, 0, 255), (2, 2))
    snapshot = _snapshot(corrected, official)
    reencoded = _png((1, 2, 3, 255), (2, 2), compress_level=0)
    mapping = _mirror_map(snapshot, reencoded, official)

    with pytest.raises(verifier.SnapshotReadbackError, match='bytes sha256'):
        verifier.verify_snapshot(snapshot, fetch_bytes=mapping.__getitem__)


def test_rejects_manifest_pixels_that_do_not_match_bytes() -> None:
    corrected = _png((1, 2, 3, 255), (2, 2))
    official = _png((0, 0, 0, 255), (2, 2))
    payload = _payload(corrected, official)
    entries = payload['entries']
    assert isinstance(entries, dict)
    entries['1289']['pixels_sha256'] = '0' * 64
    snapshot = verifier.PortraitSnapshot.from_payload(payload)
    mapping = _mirror_map(snapshot, corrected, official)

    with pytest.raises(verifier.SnapshotReadbackError, match='pixels sha256'):
        verifier.verify_snapshot(snapshot, fetch_bytes=mapping.__getitem__)


def test_rejects_mirror_serving_uncorrected_original() -> None:
    corrected = _png((1, 2, 3, 255), (2, 2))
    official = _png((0, 0, 0, 255), (2, 2))
    snapshot = _snapshot(corrected, official)
    mapping = _mirror_map(snapshot, corrected, official)
    jsd = one_jsdelivr_url(snapshot)
    mapping[jsd] = official

    with pytest.raises(verifier.SnapshotReadbackError, match='bytes sha256'):
        verifier.verify_snapshot(snapshot, fetch_bytes=mapping.__getitem__)


def test_rejects_correction_that_equals_official_pixels() -> None:
    corrected = _png((1, 2, 3, 255), (2, 2))
    snapshot = _snapshot(corrected, corrected)
    mapping = _mirror_map(snapshot, corrected, corrected)

    with pytest.raises(
        verifier.SnapshotReadbackError, match='correction is not installed'
    ):
        verifier.verify_snapshot(snapshot, fetch_bytes=mapping.__getitem__)


def one_jsdelivr_url(snapshot) -> str:
    return verifier._url(
        verifier.JSDELIVR_URL,
        repository=snapshot.repository,
        revision=snapshot.revision,
        path=snapshot.entries[0].path,
    )
