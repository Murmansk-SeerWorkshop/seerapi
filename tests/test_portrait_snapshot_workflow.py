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
