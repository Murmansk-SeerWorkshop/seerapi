from __future__ import annotations

from pathlib import Path
import re

WORKFLOW = (
    Path(__file__).resolve().parents[1]
    / '.github'
    / 'workflows'
    / 'publish-portrait-snapshot.yml'
)

BASE_REVISION = '6d92239f381309df9d2d6f319e946dafdd8a0f70'


def test_publish_workflow_is_manual_and_read_only() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')

    assert 'workflow_dispatch:' in text
    assert 'permissions:\n  contents: read' in text
    assert 'contents: write' not in text


def test_runner_paths_are_initialized_inside_a_step() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')
    job, steps = text.split('    steps:', 1)
    assert '${{ runner.temp }}' not in job
    assert 'ASSETS_DIR=${RUNNER_TEMP}/seer-unity-assets' in steps
    assert '>> "$GITHUB_ENV"' in steps


def test_publish_workflow_pins_the_base_revision() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')

    assert BASE_REVISION in text
    assert text.count('default: "') == 1


def test_publish_workflow_materializes_then_publishes() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')

    materialize = text.index('patches/portrait-corrections/materialize.py')
    publish = text.index('patches/portrait-corrections/snapshot.py')
    readback = text.index('--published-manifest')
    assert materialize < publish < readback
    assert 'SEERAPI_ASSET_TOKEN: ${{ secrets.SEERAPI_ASSET_TOKEN }}' in text
    assert 'BASE_REVISION: ${{ inputs.base_revision }}' in text
    assert '--base-revision "${BASE_REVISION}"' in text
    assert 'portrait-corrected-${{ steps.config.outputs.version }}' in text
    assert 'actions/upload-artifact@v4' in text


def test_publish_workflow_does_not_pin_an_expired_config_version() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')

    assert not re.search(r'\b\d{14}\b', text), (
        'official ConfigPackage version must be resolved at run time'
    )
    assert 'PackageManifest_ConfigPackage.version' in text


def test_publish_workflow_fails_on_config_drift_and_existing_tag() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')

    assert 'refs/heads/main' in text
    assert 'git ls-remote' in text
    assert 'does not match' in text
    assert 'already exists' in text
