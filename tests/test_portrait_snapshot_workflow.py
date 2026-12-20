from __future__ import annotations

from pathlib import Path

WORKFLOW = (
    Path(__file__).resolve().parents[1]
    / '.github'
    / 'workflows'
    / 'build-seerapi-data-db.yml'
)


def test_workflow_bakes_portrait_snapshot_instead_of_embedding_blobs() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')

    assert 'scripts/apply_portrait_snapshot.py' in text
    assert 'scripts/verify_portrait_snapshot.py' in text
    assert 'patches/portrait-corrections/embed.py' not in text
    upload = text.split('- name: Upload to Release', 1)[1]
    assert 'portrait-corrections-manifest.json' not in upload.split('files: |', 1)[1]
    assert 'portrait-assets.json' in text


def test_workflow_verifies_published_portrait_manifest() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')
    verify_step = text.split('- name: Verify actual published database', 1)[1]

    assert 'cmp portrait-assets.json "$directory/portrait-assets.json"' in verify_step
    assert '--manifest "$directory/portrait-assets.json"' in verify_step
    assert 'portrait-assets.json' in text.split('- name: Upload to Release', 1)[1]


def test_snapshot_changes_trigger_build_with_one_frozen_revision() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')
    freeze = text.index('id: portrait_ref')
    check = text.index('id: source_check')
    apply = text.index('id: portrait_snapshot')
    assert freeze < check < apply
    assert 'PORTRAIT_REVISION: ${{ steps.portrait_ref.outputs.revision }}' in text
    assert '"${PORTRAIT_REVISION}" != "$(cat .build-state/portrait-revision' in text
    assert 'BASE_REVISION: ${{ needs.plan.outputs.portrait_revision }}' in text
    assert 'refs/heads/main' in text[freeze:check]
    assert 'refs/heads/portrait-corrected' not in text[freeze:check]
    assert ' > .build-state/portrait-revision' in text
    assert ' > .build-state/portrait-model-version' in text


def test_same_subset_is_bound_before_mapping_publication() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')
    gate = text.index('bash .github/workflows/portrait-subset.sh')
    bind = text.index('Bind corrected portrait revision into the database')
    mapping = text.index('--snapshot-manifest portrait-assets.json')
    checksum = text.index('- name: Generate SHA256 checksum')
    history = text.index('Stage versioned historical data snapshot')
    assert gate < bind < mapping < history < checksum
    assert 'portrait-assets-release.json" portrait-assets.json' in text[gate:bind]
    assert '--verify-remote' in text[bind:mapping]
    checks = [
        line.strip()
        for line in text.splitlines()
        if 'python scripts/verify_portrait_fallbacks.py' in line
    ]
    assert checks == [
        'python scripts/verify_portrait_fallbacks.py --offline "$directory/portrait-assets.json"'
    ]
    assert '--no-compare-base' in text[text.index('Verify actual published database') :]


def test_failed_cutover_restores_verified_release_before_checkpoint() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')
    backup = text.index('id: backup_release')
    upload = text.index('id: upload_release')
    restore = text.index('Restore last verified release on cutover failure')
    assert (
        backup
        < upload
        < restore
        < text.index('Publish verified publication checkpoint')
    )
    assert 'sha256sum --check seerapi-data-verified.sha256' in text[backup:upload]
    rollback = text[restore : text.index('Publish verified publication checkpoint')]
    assert "steps.advertise_release.outcome != 'success'" in rollback
    assert rollback.index('gh release edit') < rollback.index(
        '--clobber "$backup/assets/seerapi-data-verified.sha256"'
    )
    assert 'diff -qr "$backup"/assets "$restore"' in rollback
