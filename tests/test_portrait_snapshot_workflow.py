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
    assert 'PORTRAIT_REVISION: ${{ needs.plan.outputs.portrait_revision }}' in text
    assert 'ls-remote' not in text[apply : text.index('Read back corrected portraits')]
    assert ' > .build-state/portrait-revision' in text


def test_live_evidence_gate_precedes_database_application() -> None:
    text = WORKFLOW.read_text(encoding='utf-8')
    gate = text.index('Verify active portrait rules against the frozen official inputs')
    apply = text.index('Bind corrected portrait revision into the database')
    assert gate < apply
    assert 'patches/portrait-corrections/refresh.py' in text[gate:apply]
    assert '--package-cache .cache/official-packages' in text[gate:apply]
    assert 'needs.plan.outputs.remote_default_package_version' in text[gate:apply]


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
