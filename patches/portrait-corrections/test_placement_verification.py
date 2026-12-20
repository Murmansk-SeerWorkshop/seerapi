from types import SimpleNamespace

from placement_verification import unchanged_camera, verify_rows
import pytest


def fixture(placement, second=None):
    assets = ['camera', 'placement', 'body/1.png', 'body/2.png']
    return SimpleNamespace(
        bundles=[
            SimpleNamespace(file_hash=h)
            for h in ['camera', placement, '1', second or '2']
        ],
        asset_dependencies={path: (i,) for i, path in enumerate(assets)},
    )


def tree(ids):
    return {
        'm_Script': {'m_FileID': 0, 'm_PathID': 987},
        'm_Name': 'PetAnimTransformConfig',
        'm_Enabled': 1,
        'petIds': ids,
        'scales': [1.0] * len(ids),
        'offsetX': [0] * len(ids),
        'offsetY': [0] * len(ids),
    }


def run(a, b, after=None, *, swap=False, loader=None, changed_camera=False):
    old, new = fixture('old'), after or fixture('new')
    rows = [
        {
            'id': i,
            'official_model': {'id': i, 'asset': 'model'},
            'apply_if': {
                'model_bundle_hashes': ['m'],
                'official_portrait_bundle_hash': str(i),
            },
            'replacement': {'source': {}},
        }
        for i in [1, 2]
    ]
    if swap:
        rows[0]['replacement']['type'] = 'desktop_reciprocal_swap'
    if changed_camera:
        new.bundles[0].file_hash = 'other'
    for manifest in (old, new):
        manifest.assets = {
            path: manifest.bundles[i]
            for path, (i,) in manifest.asset_dependencies.items()
        }
    rows[1]['apply_if']['official_portrait_pixels_sha256'] = 'reviewed'
    return verify_rows(
        rows,
        {1: 1, 2: 2},
        old,
        new,
        {'model': ['m']},
        {'model': ['m']},
        ('camera', 'placement'),
        lambda m, _: a if m is old else b,
        'body/',
        load_bundle=loader,
    )


def test_camera_changes_only_block_projection_dependent_rules(monkeypatch):
    monkeypatch.setattr(
        'placement_verification.camera_signature', lambda bundle, _: bundle.file_hash
    )
    results = run(
        tree([1, 2]), tree([1, 2]), swap=True, loader=lambda b: b, changed_camera=True
    )
    assert [r['status'] for r in results] == ['verified', 'disabled']
    monkeypatch.setattr('placement_verification.camera_signature', lambda *_: 'same')
    assert all(
        r['status'] == 'verified'
        for r in run(
            tree([1, 2]), tree([1, 2]), loader=lambda b: b, changed_camera=True
        )
    )


@pytest.mark.parametrize(
    ('digest', 'status'), [('reviewed', 'verified'), ('different', 'disabled')]
)
def test_repacked_portrait_requires_reviewed_pixels(monkeypatch, digest, status):
    monkeypatch.setattr(
        'placement_verification.portrait_pixels',
        lambda bundle, _: [
            ('Sprite', (10, 10), 'reviewed' if bundle.file_hash == '2' else digest)
        ],
    )
    results = run(tree([1, 2]), None, fixture('old', 'repacked'), loader=lambda b: b)
    assert [r['status'] for r in results] == ['verified', status]


def test_changed_row_only_disables_affected_pet():
    old, new = tree([1, 2]), tree([2, 1])
    new['offsetX'][0] = 4
    assert [r['status'] for r in run(old, new)] == ['verified', 'disabled']


@pytest.mark.parametrize(
    'new',
    [
        tree([]),
        tree([2]),
        tree([1, 1]),
        dict(tree([1]), unknownDefault=1),
        dict(tree([1]), m_Enabled=False),
        dict(tree([1]), scales=[]),
        dict(tree([1]), scales=[float('nan')]),
    ],
)
def test_implicit_defaults_unknown_structure_or_changed_metadata_do_not_pass(new):
    assert all(r['status'] == 'disabled' for r in run(tree([1]), new))


def test_unchanged_placement_inputs_do_not_exempt_changed_portrait():
    assert [
        r['status'] for r in run(tree([1, 2]), None, fixture('old', 'changed'))
    ] == [
        'verified',
        'disabled',
    ]


def test_absent_overrides_require_proven_identical_full_configuration():
    assert all(r['status'] == 'verified' for r in run(tree([3]), tree([3])))
    assert all(r['status'] == 'disabled' for r in run(tree([3]), tree([4])))
    assert all(
        r['status'] == 'disabled' for r in run(tree([3]), dict(tree([3]), m_Script={}))
    )


def test_camera_dependency_exception_requires_both_verified_font_bundles():
    old, new = fixture('old'), fixture('new')
    for m in (old, new):
        m.asset_dependencies['camera'] = (0, 1)
        m.bundles[1].name = 'game_font'
    assert unchanged_camera(old, new, 'camera', lambda _: True)
    assert not unchanged_camera(old, new, 'camera', lambda b: b.file_hash == 'old')
    new.bundles[1].name = 'game_ui'
    assert not unchanged_camera(old, new, 'camera', lambda _: True)
