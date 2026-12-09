"""Fail-closed checks for rebinding a v5 portrait publication."""

from email.message import Message
import json
from urllib.error import HTTPError, URLError

import pytest
import refresh
from refresh import ROOT, check_aliases, check_baseline, source_revision


def test_source_requires_the_official_repository_exact_id_and_pinned_blob():
    commit, blob = 'a' * 40, 'b' * 40
    source = f'Murmansk-SeerWorkshop/seer-unity-assets@{commit}:newseer/assets/art/ui/assets/pet/body/823.png#blob:{blob}'
    assert source_revision(source, 823) == commit
    with pytest.raises(ValueError, match='Missing pinned'):
        source_revision(source, 824)
    with pytest.raises(ValueError, match='Missing pinned'):
        source_revision(source.replace('Murmansk-Seer', 'other-owner'), 823)


def test_shared_model_must_still_be_explicitly_linked():
    rows = [{'id': 15829, 'official_model': {'id': 70}}]
    check_aliases(rows, {15829: 70})
    with pytest.raises(ValueError, match='mapping changed'):
        check_aliases(rows, {15829: 15829})


def test_released_manifest_must_match_reviewed_git_rows(tmp_path):
    manifest = json.loads((ROOT / 'manifest.json').read_bytes())
    manifest['corrections'].pop()
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='reviewed Git rules'):
        check_baseline(tmp_path / 'unused.sqlite', path, 'a' * 40)


@pytest.mark.parametrize(
    ('error', 'expected_attempts'),
    [
        (URLError(TimeoutError()), 3),
        (HTTPError('https://example.test', 404, 'Not found', Message(), None), 1),
    ],
)
def test_only_transient_download_errors_retry(monkeypatch, error, expected_attempts):
    attempts = []

    def fail(*_args, **_kwargs):
        attempts.append(True)
        raise error

    monkeypatch.setattr(refresh, 'urlopen', fail)
    monkeypatch.setattr(refresh, 'sleep', lambda _: None)
    with pytest.raises(type(error)):
        refresh.download('https://example.test')
    assert len(attempts) == expected_attempts
