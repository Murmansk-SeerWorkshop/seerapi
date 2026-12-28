import hashlib
from pathlib import Path
import json
import pytest
from migration.mapping_registry import load_output_hashes
from solaris.analyze.source_references import official_pet_ids


def test_unsorted_forms():
    source = {
        'monsters': {'monster': [{'id': x} for x in [17000, 13311, 1, 5, 4, 9000]]}
    }
    assert official_pet_ids(source, [5, 13311]) == {1, 4, 5, 13311}
    with pytest.raises(ValueError, match='13312'):
        official_pet_ids(source, [5, 13312])


def test_portrait_rules():
    rules = Path(__file__).with_name('portrait_rules.json').read_bytes()
    digest = hashlib.sha256(rules).hexdigest()
    assert len(load_output_hashes(rules, digest)) == 31
    with pytest.raises(ValueError, match='digest'):
        load_output_hashes(rules + b' ', digest)


def test_inventory():
    inventory = json.loads(Path(__file__).with_name('tables.json').read_bytes())
    assert len(set(inventory)) == 73
    assert {'pet_portrait_mapping', 'new_content_item', 'soulmark_icon'} <= set(
        inventory
    )
