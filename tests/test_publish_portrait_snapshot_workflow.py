from __future__ import annotations

from pathlib import Path
import re

WORKFLOW = (
    Path(__file__).resolve().parents[1]
    / '.github'
    / 'workflows'
    / 'publish-portrait-snapshot.yml'
)

HELPER = WORKFLOW.with_name('portrait-subset.sh')


def test_manual_workflow_resolves_current_official_inputs() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')
    assert 'workflow_dispatch:' in text
    assert 'permissions:\n  contents: read' in text
    assert 'refs/heads/main' in text
    for package in ('ConfigPackage', 'PetAnimPackage', 'DefaultPackage'):
        assert f'PackageManifest_{package}.version' in text
    assert not re.search(r'\b[0-9a-f]{40}\b', text)
    assert 'bash .github/workflows/portrait-subset.sh' in text
    assert 'SEERAPI_ASSET_TOKEN: ${{ secrets.SEERAPI_ASSET_TOKEN }}' in text


def test_shared_snapshot_pipeline_verifies_then_stages_then_reads_back() -> None:
    text = HELPER.read_text(encoding='utf-8')
    stages = [
        'git clone',
        'rev-parse HEAD',
        'refresh.py',
        'materialize.py',
        '--verification-report',
        '--offline',
        'snapshot.py',
        '--published-manifest',
        'verify_portrait_snapshot.py',
        'verify_portrait_fallbacks.py --offline "$work/portrait-assets-release.json"',
    ]
    offsets = [text.index(stage) for stage in stages]
    assert offsets == sorted(offsets)
    assert '--branch main' in text
    assert 'portrait-corrected-$CONFIG_VERSION-$digest' in text
    assert '--revision "$BASE_REVISION"' in text
    assert '--model-version "$MODEL_VERSION"' in text
    assert 'continue-on-error' not in text
    assert '--check-only' not in text
    assert all(
        '--offline' in line
        for line in text.splitlines()
        if 'verify_portrait_fallbacks.py' in line
    )
