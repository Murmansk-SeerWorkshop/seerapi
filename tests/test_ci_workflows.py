from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_BUILD_WORKFLOW = ROOT / '.github/workflows/build-seerapi-data-db.yml'
PYTHON_RELEASE_WORKFLOW = ROOT / '.github/workflows/release-python.yml'
FFDEC_ACTION = ROOT / '.github/actions/setup-ffdec/action.yml'


def test_data_build_is_independent_of_upstream_sync() -> None:
    workflow = DATA_BUILD_WORKFLOW.read_text(encoding='utf-8')
    triggers, jobs = workflow.split('\njobs:\n', 1)

    assert 'workflow_run' not in workflow
    assert 'Sync Upstream' not in workflow
    assert 'types: [api-data-published]' in triggers
    assert '\n  schedule:' in triggers
    assert '\n  workflow_dispatch:' in triggers
    assert '\n  plan:\n    runs-on:' in '\n' + jobs


def test_release_is_verified_before_state_advances_and_outcome_is_explicit() -> None:
    workflow = DATA_BUILD_WORKFLOW.read_text(encoding='utf-8')
    assert workflow.index('id: verify_release') < workflow.index(
        'name: Record data source checksums'
    )
    assert 'cmp seerapi-data.sqlite.sha256' in workflow
    assert 'release_contract.py --database "$directory/seerapi-data.sqlite"' in workflow
    assert 'report-update@1fc783cec97c4d049f528f354067b5a36deceb51' in workflow
    assert 'needs.report.outputs.label' in workflow
    assert 'CONFIG_SOURCE_COMMIT: ${{ needs.plan.outputs.config_source }}' in workflow
    assert '${CONFIG_SOURCE_COMMIT}/unity/${filename}' in workflow
    assert (
        '--official-source-dir "${RUNNER_TEMP}/release-regression-source"' in workflow
    )


def test_data_build_runs_for_release_contract_changes() -> None:
    workflow = DATA_BUILD_WORKFLOW.read_text(encoding='utf-8')

    assert '- "scripts/release_*.py"' in workflow
    assert '- "packages/**"' in workflow
    assert 'python scripts/release_build_fingerprint.py' in workflow
    assert (
        '"${generator_fingerprint}" != "${previous_generator_fingerprint}"' in workflow
    )
    assert workflow.index('id: verify_release') < workflow.index(
        '> .build-state/generator-fingerprint'
    )


def test_data_build_has_no_legacy_release_fallback() -> None:
    workflow = DATA_BUILD_WORKFLOW.read_text(encoding='utf-8')

    assert 'name: Build SeerAPI Data DB' in workflow
    assert 'ironsbot-data-latest' not in workflow
    assert 'ironsbot-data.sqlite' not in workflow


def test_data_build_pins_api_data_release_asset() -> None:
    workflow = DATA_BUILD_WORKFLOW.read_text(encoding='utf-8')

    assert 'release_api_data_source.py resolve' in workflow
    assert 'release_api_data_source.py download' in workflow
    assert (
        'api_data_asset_id: ${{ steps.source_check.outputs.api_data_asset_id }}'
        in workflow
    )
    assert 'API_DATA_ASSET_ID: ${{ needs.plan.outputs.api_data_asset_id }}' in workflow
    assert 'releases/download/latest/seerapi-data.sqlite.sha256' not in workflow


def test_data_build_uses_isolated_verified_state_checkpoints() -> None:
    workflow = DATA_BUILD_WORKFLOW.read_text(encoding='utf-8')

    assert 'python scripts/push_build_state.py' not in workflow
    assert 'git add .build-state' not in workflow
    assert 'pipeline-state@cccb759837236ebbf810215b1416f9bcc4a7ed36' in workflow
    assert 'git push origin main' not in workflow


def test_data_build_is_independent_of_icon_generation() -> None:
    workflow = DATA_BUILD_WORKFLOW.read_text(encoding='utf-8')
    action = FFDEC_ACTION.read_text(encoding='utf-8')

    for forbidden in (
        'setup-ffdec',
        'effect-icon-cache',
        'render_flash_mount_images',
        'SEERAPI_ICON_',
        'SEERAPI_DATA_EFFECT_ICON_',
        'soulmark_icon_render_issue',
        'push origin HEAD:generated-render-assets',
    ):
        assert forbidden not in workflow
    assert 'name: release-diagnostics' in workflow
    assert 'tests/test_pet_effect_branch_artwork.py' in workflow
    assert 'scripts/build_new_content_index.py' in workflow
    assert 'actions/setup-java' not in workflow
    assert 'jpexs-decompiler/releases/download' not in workflow
    assert 'default: "26.2.1"' in action
    assert (
        'default: "0333b56998a55bd83f4e0deb678a811fcdc45607582b4f5dd438309c8c3ad5ce"'
        in action
    )
    assert 'uses: actions/cache@v4' in action
    assert 'sha256sum --check' in action


def test_mount_refresh_retries_outside_the_database_workflow() -> None:
    workflow = DATA_BUILD_WORKFLOW.read_text(encoding='utf-8')
    refresh = (ROOT / '.github/workflows/refresh-mount-images.yml').read_text(
        encoding='utf-8'
    )
    assert 'schedule:' in refresh
    assert 'release_current_state.py download' in refresh
    assert 'steps.plan.outputs.needs_render' in refresh
    assert 'git push origin HEAD:generated-render-assets' in refresh
    assert 'mount-revision' in workflow
    assert 'using Unity inventory only' in workflow


def test_python_release_excludes_source_consumed_models() -> None:
    workflow = PYTHON_RELEASE_WORKFLOW.read_text(encoding='utf-8')

    assert '- "seerapi-models/v*"' not in workflow
    assert 'TARGETS_JSON="[\\"seerapi-models\\"' not in workflow
    assert 'uses: actions/upload-artifact@v4' in workflow
    assert 'uses: actions/download-artifact@v4' in workflow
    assert 'uses: softprops/action-gh-release@v2' in workflow
    assert 'github-release:' in workflow
    assert 'needs: [parse-tag, release]' in workflow
    assert 'uv publish' not in workflow
    assert 'environment:\n      name: pypi' not in workflow
    assert 'id-token: write' not in workflow


def test_full_portrait_refresh_keeps_skip_and_planner_wiring() -> None:
    workflow = DATA_BUILD_WORKFLOW.read_text(encoding='utf-8')
    assert 'cron: "0 18 * * 5"' in workflow
    assert 'inputs.full_portrait_refresh == true' in workflow
    assert '[ "${FULL_PORTRAIT_REFRESH}" != "true" ]' in workflow
    assert (
        'full_portrait_refresh: ${{ steps.source_check.outputs.full_portrait_refresh }}'
        in workflow
    )
    assert 'needs.plan.outputs.full_portrait_refresh' in workflow
    assert 'if grep -q \'^blocked=true$\' "$GITHUB_OUTPUT";' in workflow
