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


def run(a, b, after=None):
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
    )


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
