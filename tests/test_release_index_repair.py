import hashlib
import importlib
from pathlib import Path

import pytest


@pytest.fixture
def release(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / 'patches' / 'portrait-mappings')
    )
    job = importlib.import_module('repair_indexes')

    uploads = []
    content = {name: name.encode() for name in job.INDEXES}

    def snapshot():
        return 1, {
            name: (
                1,
                'sha256:' + hashlib.sha256(data).hexdigest(),
                len(data),
                'uploaded',
            )
            for name, data in content.items()
        }

    def download(folder, assets, names):
        if job.DB not in names:
            for name in names:
                (folder / name).write_bytes(content[name])

    def generate(folder):
        for name in job.INDEXES:
            (folder / name).write_bytes(name.encode())

    def upload(args, *, check):
        assert check
        assert args[1:3] == ['release', 'upload']
        path = Path(args[-2])
        uploads.append(path.name)
        content[path.name] = path.read_bytes()

    monkeypatch.setattr(job, 'snapshot', snapshot)
    monkeypatch.setattr(job, 'download', download)
    monkeypatch.setattr(job, 'generate', generate)
    monkeypatch.setattr(job.subprocess, 'run', upload)
    return job, content, uploads


@pytest.mark.parametrize(
    ('missing', 'broken'), [(False, False), (True, False), (False, True), (True, True)]
)
def test_selective_repair(tmp_path, release, missing, broken):
    job, content, uploads = release
    first, second = job.INDEXES
    if missing:
        del content[first]
    if broken:
        content[second] = b'invalid'
    job.repair(tmp_path, apply=False)
    assert not uploads
    job.repair(tmp_path, apply=True)
    job.repair(tmp_path, apply=True)
    assert uploads == ([first] if missing else []) + ([second] if broken else [])


def test_generation_changed(tmp_path, release, monkeypatch):
    job, content, uploads = release
    content.clear()
    snapshots = iter([(1, {}), (2, {})])
    monkeypatch.setattr(job, 'snapshot', lambda: next(snapshots))
    with pytest.raises(RuntimeError, match='changed before'):
        job.repair(tmp_path, apply=True)
    assert not uploads


def test_unknown_digest(tmp_path, release, monkeypatch):
    job, _, uploads = release
    monkeypatch.setattr(
        job, 'snapshot', lambda: (1, {job.INDEXES[0]: (1, None, 0, 'uploaded')})
    )
    with pytest.raises(ValueError, match='Cannot verify'):
        job.repair(tmp_path, apply=True)
    assert not uploads


def test_source_download_mismatch(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / 'patches' / 'portrait-mappings')
    )
    job = importlib.import_module('repair_indexes')

    monkeypatch.setattr(job.subprocess, 'run', lambda *args, **kwargs: None)
    (tmp_path / job.DB).write_bytes(b'bad')
    with pytest.raises(ValueError, match='Unverified download'):
        job.download(
            tmp_path, {job.DB: (1, 'sha256:' + '0' * 64, 3, 'uploaded')}, [job.DB]
        )
