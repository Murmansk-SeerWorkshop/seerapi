from hashlib import sha256

import pytest

from scripts.verify_portrait_fallbacks import (
    CNB_ROOT,
    H5_ROOT,
    bind_fallbacks,
    check_bindings,
)


def test_bind_independent_sources_only_after_each_entry_passes() -> None:
    png = b'published bytes'
    entries = {
        '1289': {
            'donor': {'id': 1287},
            'rule': 'desktop_reciprocal_swap',
            'sha256': sha256(png).hexdigest(),
        },
        '15829': {
            'donor': {'id': 70},
            'rule': 'official_legacy_shared_model',
            'sha256': sha256(png).hexdigest(),
        },
    }
    document = {'entries': entries}
    with pytest.raises(ValueError, match='15829'):
        bind_fallbacks(
            document, lambda url: png if url.startswith(CNB_ROOT) else b'old'
        )
    assert all('fallback_urls' not in entry for entry in entries.values())

    bind_fallbacks(document, lambda _: png)
    assert '1287.png' in entries['1289']['fallback_urls'][0]
    assert entries['15829']['fallback_urls'] == [f'{H5_ROOT}/70.png']


def test_offline_gate_checks_exact_bound_url_without_fetching() -> None:
    check_bindings({'entries': {}})
    row = {'rule': 'official_legacy_shared_model', 'donor': {'id': 70}}
    document = {'entries': {'15829': row}}
    for urls in ([], [f'{H5_ROOT}/15829.png'], ['https://example.invalid/70.png']):
        row['fallback_urls'] = urls
        with pytest.raises(ValueError, match='15829'):
            check_bindings(document)
    row['fallback_urls'] = [f'{H5_ROOT}/70.png']
    check_bindings(document)
