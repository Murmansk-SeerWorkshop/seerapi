"""Verify a mapping publication and return its declared output hashes."""

import hashlib
import hmac
import json
import re


def hex_digest(value: str, length: int) -> str:
    if not isinstance(value, str) or not re.fullmatch(rf'[a-f0-9]{{{length}}}', value):
        raise ValueError('Invalid portrait fingerprint')
    return value


def load_output_hashes(payload: bytes, expected_sha256: str) -> dict[int, str]:
    if not 0 < len(payload) <= 1024 * 1024:
        raise ValueError('Invalid portrait mapping size')
    if not hmac.compare_digest(
        hashlib.sha256(payload).hexdigest(), hex_digest(expected_sha256, 64)
    ):
        raise ValueError('Portrait mapping digest mismatch')
    manifest = json.loads(payload)
    if (
        manifest.get('format') != 'portrait-mapping-evidence-candidate'
        or manifest.get('version') != 1
    ):
        raise ValueError('Unsupported portrait mapping format')
    rows = manifest['rows']
    if not isinstance(rows, list) or len(rows) > 1024:
        raise ValueError('Invalid portrait mapping row count')
    rules = {}
    for row in rows:
        ident = row['display_id']
        if type(ident) is not int or not 0 < ident < 10**10 or ident in rules:
            raise ValueError('Invalid or duplicate display ID')
        gate = row['apply_if']
        expected = row['expected']
        hashes = tuple(hex_digest(h, 32) for h in gate['model_bundle_hashes'])
        if not hashes or len(set(hashes)) != len(hashes):
            raise ValueError('Invalid model bundle evidence')
        hex_digest(gate['official_portrait_pixels_sha256'], 64)
        hex_digest(gate['official_portrait_bundle_hash'], 32)
        hex_digest(expected['decoded_rgba_pixels_sha256'], 64)
        rules[ident] = hex_digest(expected['png_bytes_sha256'], 64)
    return rules
