"""Bake the corrected portrait snapshot from the official asset tree.

The corrected snapshot is the official asset tree at a pinned revision with
only ``newseer/assets/art/ui/assets/pet/body/<display_id>.png`` replaced by
the pinned donor bytes.  Nothing is re-encoded: the donor file is copied
verbatim, so ``sha256``, ``blob_sha1`` and ``pixels_sha256`` all describe the
exact bytes that end up in the corrected tree.

Outputs are written to a staging directory that mirrors the corrected tree::

    <output>/portrait-assets.json
    <output>/body/<display_id>.png   (only for entries that change)
    <output>/report.json             (build artifact)
    <output>/index.json              (build artifact)

The staging directory is built in a temporary sibling and swapped into place
atomically, so a failed run never leaves a partial snapshot behind.

Usage::

    uv run python patches/portrait-corrections/materialize.py \
        --assets E:\\Code\\Seer\\seer-unity-assets.git \
        --revision 66da7c9aa63f98e8eaaa785cad3922bfabc81aca \
        --output E:\\IronsBot-history-validation\\arch-20261209\\baked
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
from http.client import HTTPException
import io
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from build import LIMIT
from PIL import Image

ROOT = Path(__file__).resolve().parent
BODY = 'newseer/assets/art/ui/assets/pet/body'
REPOSITORY = 'Murmansk-SeerWorkshop/seer-unity-assets'
FORMAT = 'seer-portrait-assets/1'
DESKTOP_ASSET_PREFIX = 'Assets/Art/Ui/assets/pet/body/'
LEGACY_URL_PREFIX = 'https://seerh5.61.com/resource/assets/fightResource/pet/'
PORTRAIT_RULE_TYPES = {
    'desktop_reciprocal_swap',
    'official_legacy_own_id',
    'official_legacy_shared_model',
}
ATTEMPTS = 3
TIMEOUT = 25
MAX_PIXELS = 16_000_000
SHA1 = re.compile(r'[0-9a-f]{40}\Z')
SHA256 = re.compile(r'[0-9a-f]{64}\Z')
BUNDLE_HASH = re.compile(r'[0-9a-f]{32}\Z')
USER_AGENT = 'seerapi-portrait-materialize/1'


def require_url(url: object, rule_id: int) -> str:
    if not isinstance(url, str):
        raise ValueError(f'rule {rule_id}: donor url is not a string')
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname != 'seerh5.61.com':
        raise ValueError(f'rule {rule_id}: donor url is not an official H5 url: {url}')
    if not url.startswith(LEGACY_URL_PREFIX):
        raise ValueError(
            f'rule {rule_id}: donor url is outside the official pet path: {url}'
        )
    if parsed.username or parsed.password:
        raise ValueError(f'rule {rule_id}: donor url carries credentials')
    return url


def require_sha256(value: object, label: str) -> str:
    if not isinstance(value, str) or not SHA256.match(value):
        raise ValueError(f'{label} is not a lowercase sha256: {value!r}')
    return value


def require_bundle_hash(value: object, label: str) -> str:
    if not isinstance(value, str) or not BUNDLE_HASH.match(value):
        raise ValueError(f'{label} is not a lowercase bundle hash: {value!r}')
    return value


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def blob_sha1(data: bytes) -> str:
    header = f'blob {len(data)}\0'.encode()
    return hashlib.sha1(header + data).hexdigest()


def png_pixels(data: bytes, label: str) -> str:
    """Decode ``data`` as PNG and return the sha256 of its RGBA pixels."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != 'PNG':
                raise ValueError(
                    f'{label} is not a PNG image (format={image.format!r})'
                )
            width, height = image.size
            if width <= 0 or height <= 0:
                raise ValueError(f'{label} has invalid size {width}x{height}')
            if width * height > MAX_PIXELS:
                raise ValueError(f'{label} is too large: {width}x{height}')
            rgba = image.convert('RGBA')
            if rgba.size != (width, height):
                raise ValueError(f'{label} changed size while decoding')
            return hashlib.sha256(rgba.tobytes()).hexdigest()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError(f'{label} is not a decodable PNG: {exc}') from exc


def safe_join(base: Path, relative: str) -> Path:
    if not relative or posixpath.isabs(relative) or '\\' in relative:
        raise ValueError(f'unsafe output path: {relative!r}')
    if '\0' in relative or ':' in relative:
        raise ValueError(f'unsafe output path: {relative!r}')
    parts = relative.split('/')
    if any(part in ('', '.', '..') for part in parts):
        raise ValueError(f'unsafe output path: {relative!r}')
    target = (base / relative).resolve()
    root = base.resolve()
    if target != root and root not in target.parents:
        raise ValueError(f'output path escapes {base}: {relative!r}')
    return target


def run_git(repository: str, *arguments: str) -> bytes:
    result = subprocess.run(
        ['git', '-C', repository, *arguments],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        stderr = result.stderr.decode('utf-8', 'replace').strip()
        raise RuntimeError(
            f'git {" ".join(arguments)} failed in {repository}: {stderr}'
        )
    return result.stdout


def is_git_repository(path: Path) -> bool:
    result = subprocess.run(
        ['git', '-C', str(path), 'rev-parse', '--git-dir'],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def resolve_revision(assets: Path, revision: str) -> str:
    if not SHA1.match(revision):
        raise ValueError(f'--revision must be a full 40-hex commit, got {revision!r}')
    resolved = run_git(str(assets), 'rev-parse', '--verify', f'{revision}^{{commit}}')
    commit = resolved.decode().strip()
    if commit != revision:
        raise ValueError(
            f'revision {revision} resolved to {commit}, refusing mutable input'
        )
    return commit


@dataclass(frozen=True)
class Base:
    """Pinned official asset source: bare repository, worktree or plain tree."""

    path: Path
    git: bool
    revision: str

    @classmethod
    def open(cls, assets: Path, revision: str) -> Base:
        if not assets.exists():
            raise ValueError(f'asset source does not exist: {assets}')
        git = is_git_repository(assets)
        if git:
            revision = resolve_revision(assets, revision)
        elif not SHA1.match(revision):
            raise ValueError(
                f'--revision must be a full 40-hex commit, got {revision!r}'
            )
        return cls(path=assets, git=git, revision=revision)

    def read(self, relative: str) -> bytes | None:
        if self.git:
            # An unavailable promised blob is not evidence that the official path is absent.
            listing = run_git(
                str(self.path), 'ls-tree', '-z', self.revision, '--', relative
            )
            if not listing:
                return None
            header, name = listing.removesuffix(b'\0').split(b'\t', 1)
            mode, kind, blob = header.decode('ascii').split()
            if name.decode() != relative or kind != 'blob' or mode != '100644':
                raise ValueError(f'Invalid official portrait path: {relative}')
            object_id = blob
            data = run_git(str(self.path), 'cat-file', 'blob', object_id)
            if blob_sha1(data) != object_id:
                raise ValueError(f'blob sha1 mismatch for {relative}: {object_id}')
            return data
        target = self.path / Path(relative)
        if not target.is_file():
            return None
        return target.read_bytes()

    def blob_exists(self, object_id: str) -> bool | None:
        if not self.git:
            return None
        result = subprocess.run(
            ['git', '-C', str(self.path), 'cat-file', '-e', object_id],
            env={**os.environ, 'GIT_NO_LAZY_FETCH': '1'},
            capture_output=True,
            check=False,
        )
        return result.returncode == 0


def new_object_flag(base: Base, object_id: str) -> bool | None:
    """True when the object must be created, False when it is reused, None if unknown."""
    exists = base.blob_exists(object_id)
    return None if exists is None else not exists


@dataclass(frozen=True)
class Rule:
    id: int
    type: str
    source_id: int
    replacement_sha: str
    pixels_sha: str
    source: Mapping[str, Any]
    apply_pixels: str
    apply_bundle: str
    model_hashes: tuple[str, ...]
    original_sha: str
    original_pixels: str
    original_bundle: str
    original_version: str

    @property
    def url(self) -> str | None:
        url = self.source.get('url')
        return url if isinstance(url, str) else None

    @property
    def desktop_asset(self) -> str | None:
        asset = self.source.get('asset')
        return asset if isinstance(asset, str) else None

    @property
    def source_original_sha(self) -> str:
        return require_sha256(
            self.source.get('original_png_sha256'), f'rule {self.id}: source sha'
        )


def _require_mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f'{label} is not an object')
    return value


def _require_strings(value: object, label: str) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) for item in value)
    ):
        raise ValueError(f'{label} is not a non-empty list of strings')
    return tuple(value)


def checked_rule(
    rule: Mapping[str, Any], proof: Mapping[str, Any], evidence: Mapping[str, Any]
) -> Rule:
    rule_id = rule.get('id')
    if not isinstance(rule_id, int) or rule_id <= 0:
        raise ValueError(f'invalid correction id: {rule_id!r}')
    if proof.get('id') != rule_id:
        raise ValueError(f'manifest/evidence id mismatch: {rule_id}')

    replacement = _require_mapping(
        rule.get('replacement'), f'rule {rule_id}: replacement'
    )
    proof_replacement = dict(
        _require_mapping(proof.get('replacement'), f'rule {rule_id}: proof replacement')
    )
    proof_replacement.pop('input_path', None)
    if replacement != proof_replacement:
        raise ValueError(f'rule {rule_id}: manifest and evidence replacement disagree')

    replacement_type = replacement.get('type')
    if replacement_type not in PORTRAIT_RULE_TYPES:
        raise ValueError(
            f'rule {rule_id}: unsupported replacement type {replacement_type!r}'
        )
    replacement_sha = require_sha256(
        replacement.get('sha256'), f'rule {rule_id}: replacement sha256'
    )
    pixels_sha = require_sha256(
        replacement.get('pixels_sha256'), f'rule {rule_id}: replacement pixels'
    )
    replacement_path = replacement.get('path')
    if (
        not isinstance(replacement_path, str)
        or posixpath.basename(replacement_path) != f'{rule_id}.png'
    ):
        raise ValueError(f'rule {rule_id}: replacement path does not name its portrait')
    source = _require_mapping(
        replacement.get('source'), f'rule {rule_id}: replacement source'
    )

    apply_if = _require_mapping(rule.get('apply_if'), f'rule {rule_id}: apply_if')
    apply_pixels = require_sha256(
        apply_if.get('official_portrait_pixels_sha256'),
        f'rule {rule_id}: apply_if pixels',
    )
    apply_bundle = require_bundle_hash(
        apply_if.get('official_portrait_bundle_hash'),
        f'rule {rule_id}: apply_if bundle',
    )
    model_hashes = _require_strings(
        apply_if.get('model_bundle_hashes'), f'rule {rule_id}: apply_if model hashes'
    )
    model = _require_mapping(
        rule.get('official_model'), f'rule {rule_id}: official_model'
    )
    if model.get('hashes') != list(model_hashes):
        raise ValueError(
            f'rule {rule_id}: official_model hashes disagree with apply_if'
        )
    proof_model = _require_mapping(proof.get('model'), f'rule {rule_id}: proof model')
    if proof_model.get('hashes') != list(model_hashes):
        raise ValueError(f'rule {rule_id}: proof model hashes disagree with apply_if')

    original = _require_mapping(
        proof.get('original'), f'rule {rule_id}: proof original'
    )
    original_pixels = require_sha256(
        original.get('pixels_sha256'), f'rule {rule_id}: original pixels'
    )
    original_sha = require_sha256(
        original.get('sha256'), f'rule {rule_id}: original sha256'
    )
    original_bundle = require_bundle_hash(
        original.get('bundle_hash'), f'rule {rule_id}: original bundle'
    )
    if original_pixels != apply_pixels:
        raise ValueError(
            f'rule {rule_id}: evidence original pixels disagree with apply_if'
        )
    if original_bundle != apply_bundle:
        raise ValueError(
            f'rule {rule_id}: evidence original bundle disagrees with apply_if'
        )
    original_version = str(original.get('version'))

    source_id = replacement.get('source_id')
    if not isinstance(source_id, int) or source_id <= 0:
        raise ValueError(f'rule {rule_id}: invalid source_id {source_id!r}')
    if replacement_sha != require_sha256(
        source.get('original_png_sha256'), f'rule {rule_id}: source sha'
    ):
        raise ValueError(
            f'rule {rule_id}: replacement sha256 disagrees with its donor source'
        )

    if replacement_type == 'desktop_reciprocal_swap':
        package = source.get('package')
        asset = source.get('asset')
        if 'url' in source:
            raise ValueError(
                f'rule {rule_id}: desktop swap must not carry an H5 donor url'
            )
        if not isinstance(package, str) or not isinstance(asset, str):
            raise ValueError(
                f'rule {rule_id}: desktop donor source lacks package/asset'
            )
        reference = evidence.get('reference_manifests')
        if not isinstance(reference, Mapping) or reference.get(package) != source.get(
            'version'
        ):
            raise ValueError(
                f'rule {rule_id}: donor asset version is not the reviewed manifest'
            )
        if asset != f'{DESKTOP_ASSET_PREFIX}{source_id}.png':
            raise ValueError(
                f'rule {rule_id}: donor asset path disagrees with source_id'
            )
        require_bundle_hash(source.get('bundle_hash'), f'rule {rule_id}: donor bundle')
    else:
        if 'asset' in source:
            raise ValueError(
                f'rule {rule_id}: legacy donor must not carry a desktop asset'
            )
        url = require_url(source.get('url'), rule_id)
        if not url.endswith(f'/{source_id}.png'):
            raise ValueError(f'rule {rule_id}: donor url does not match source_id')
    if replacement_type == 'official_legacy_own_id' and source_id != rule_id:
        raise ValueError(
            f'rule {rule_id}: legacy own-id donor must reuse the same pet id'
        )

    return Rule(
        id=rule_id,
        type=replacement_type,
        source_id=source_id,
        replacement_sha=replacement_sha,
        pixels_sha=pixels_sha,
        source=source,
        apply_pixels=apply_pixels,
        apply_bundle=apply_bundle,
        model_hashes=model_hashes,
        original_sha=original_sha,
        original_pixels=original_pixels,
        original_bundle=original_bundle,
        original_version=original_version,
    )


def load_documents(
    rules_dir: Path,
) -> tuple[Mapping[str, Any], Mapping[str, Any], bytes, bytes]:
    manifest_bytes = (rules_dir / 'manifest.json').read_bytes()
    evidence_bytes = (rules_dir / 'evidence.json').read_bytes()
    manifest = json.loads(manifest_bytes)
    evidence = json.loads(evidence_bytes)
    if not isinstance(manifest, Mapping) or not isinstance(evidence, Mapping):
        raise ValueError('manifest and evidence must be JSON objects')
    if manifest.get('format') != 'seer-portrait-calibration-patch':
        raise ValueError(f'unexpected manifest format {manifest.get("format")!r}')
    if manifest.get('reference_manifests') != evidence.get('reference_manifests'):
        raise ValueError('manifest and evidence reference manifests disagree')
    return manifest, evidence, manifest_bytes, evidence_bytes


def checked_rules(
    manifest: Mapping[str, Any], evidence: Mapping[str, Any]
) -> tuple[dict[int, Rule], dict[int, Mapping[str, Any]]]:
    corrections = manifest.get('corrections')
    verified = evidence.get('verified')
    if not isinstance(corrections, list) or not isinstance(verified, list):
        raise ValueError('manifest.corrections and evidence.verified must be lists')
    by_id: dict[int, Mapping[str, Any]] = {}
    proofs: dict[int, Mapping[str, Any]] = {}
    for item in corrections:
        item = _require_mapping(item, 'manifest correction')
        rule_id = item.get('id')
        if not isinstance(rule_id, int):
            raise ValueError(f'manifest correction has invalid id {rule_id!r}')
        if rule_id in by_id:
            raise ValueError(f'duplicate correction id {rule_id}')
        by_id[rule_id] = item
    for item in verified:
        item = _require_mapping(item, 'evidence row')
        rule_id = item.get('id')
        if not isinstance(rule_id, int):
            raise ValueError(f'evidence row has invalid id {rule_id!r}')
        if rule_id in proofs:
            raise ValueError(f'duplicate evidence id {rule_id}')
        proofs[rule_id] = item
    if set(by_id) != set(proofs):
        only_rules = sorted(set(by_id) - set(proofs))
        only_evidence = sorted(set(proofs) - set(by_id))
        raise ValueError(
            f'manifest and evidence id sets differ: rules only {only_rules}, '
            f'evidence only {only_evidence}'
        )
    rules = {
        rule_id: checked_rule(by_id[rule_id], proofs[rule_id], evidence)
        for rule_id in by_id
    }
    return rules, proofs


def rules_revision(
    rules: Mapping[int, Rule], proofs: Mapping[int, Mapping[str, Any]]
) -> str:
    identity = []
    for rule_id in sorted(rules):
        rule = rules[rule_id]
        identity.append(
            {
                'id': rule_id,
                'replacement_source': dict(rule.source),
                'sha256': rule.replacement_sha,
                'pixels_sha256': rule.pixels_sha,
                'apply_if': {
                    'official_portrait_pixels_sha256': rule.apply_pixels,
                    'official_portrait_bundle_hash': rule.apply_bundle,
                    'model_bundle_hashes': list(rule.model_hashes),
                },
                'original': dict(proofs[rule_id]['original']),
            }
        )
    payload = json.dumps(
        identity, sort_keys=True, ensure_ascii=False, separators=(',', ':')
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def fetch(url: str) -> bytes:
    """Download an official H5 portrait with bounded retries."""
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    last_error: Exception | None = None
    for attempt in range(ATTEMPTS):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                if response.geturl() != url:
                    raise ValueError(f'Unexpected redirect for portrait donor: {url}')
                data = response.read(LIMIT + 1)
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in (408, 429, 500, 502, 503, 504):
                raise
        except (TimeoutError, urllib.error.URLError) as exc:
            last_error = exc
        else:
            if len(data) > LIMIT:
                raise ValueError(f'donor download exceeds {LIMIT} bytes: {url}')
            return data
        if attempt + 1 < ATTEMPTS:
            time.sleep(2**attempt)
    raise RuntimeError(
        f'donor download failed after {ATTEMPTS} attempts: {url}: {last_error}'
    )


def checked_donor(
    rule: Rule, base: Base, offline: bool, cache: dict[str, bytes]
) -> tuple[bytes, str, str]:
    """Return donor bytes plus their sha256/pixels identities, verified against the rule."""
    if rule.url is not None:
        if offline:
            raise ValueError(
                f'--offline forbids the H5 donor download needed by rule {rule.id}'
            )
        data = cache.get(rule.url)
        if data is None:
            data = fetch(rule.url)
            cache[rule.url] = data
        actual_sha = sha256_of(data)
        actual_pixels = png_pixels(data, rule.url)
        if actual_pixels != rule.pixels_sha:
            raise ValueError(
                f'rule {rule.id}: H5 donor pixels changed: {actual_pixels} != {rule.pixels_sha}'
            )
        return data, actual_sha, actual_pixels

    relative = f'{BODY}/{rule.source_id}.png'
    data = base.read(relative)
    if data is None:
        raise ValueError(f'rule {rule.id}: donor body is absent at {relative}')
    actual_pixels = png_pixels(data, relative)
    if actual_pixels != rule.pixels_sha:
        raise ValueError(
            f'rule {rule.id}: desktop donor pixels changed: {actual_pixels} != {rule.pixels_sha}'
        )
    return data, sha256_of(data), actual_pixels


@dataclass(frozen=True)
class Decision:
    display_id: int
    decision: str
    target: str
    reason: str
    entry: dict[str, Any] | None
    data: bytes | None
    report_entry: dict[str, Any]


def describe(relative: str, data: bytes) -> dict[str, str]:
    return {
        'path': relative,
        'sha256': sha256_of(data),
        'pixels_sha256': png_pixels(data, relative),
        'blob_sha1': blob_sha1(data),
    }


def corrected_entry(
    rule: Rule,
    base: Base,
    data: bytes,
    donor_sha: str,
    donor_pixels: str,
    *,
    target_missing: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    donor = {
        'id': rule.source_id,
        'blob_sha1': blob_sha1(data),
        'sha256': donor_sha,
        'pixels_sha256': donor_pixels,
    }
    entry = {
        'path': f'{BODY}/{rule.id}.png',
        'blob_sha1': donor['blob_sha1'],
        'sha256': donor_sha,
        'pixels_sha256': donor_pixels,
        'rule': rule.type,
        **({'target_missing': True} if target_missing else {}),
        'donor': donor,
    }
    return entry, donor


def skipped(rule: Rule, original: bytes, relative: str, reason: str) -> Decision:
    report = {
        'display_id': rule.id,
        'decision': 'skipped',
        'target': 'present',
        'reason': reason,
        'original': {
            'path': relative,
            'sha256': sha256_of(original),
            'blob_sha1': blob_sha1(original),
        },
    }
    return Decision(rule.id, 'skipped', 'present', reason, None, None, report)


def already_correct(rule: Rule, original: bytes, relative: str) -> Decision:
    reason = 'official body already carries the corrected pixels'
    report = {
        'display_id': rule.id,
        'decision': 'already_correct',
        'target': 'present',
        'reason': reason,
        'original': describe(relative, original),
    }
    return Decision(rule.id, 'already_correct', 'present', reason, None, None, report)


def decide(
    rule: Rule,
    proof: Mapping[str, Any],
    base: Base,
    offline: bool,
    cache: dict[str, bytes],
) -> Decision:
    relative = f'{BODY}/{rule.id}.png'
    original = base.read(relative)

    if original is None:
        if rule.type != 'official_legacy_shared_model':
            raise ValueError(
                f'rule {rule.id}: official body is missing and the rule does not share a legacy model'
            )
        data, donor_sha, donor_pixels = checked_donor(rule, base, offline, cache)
        entry, donor = corrected_entry(
            rule, base, data, donor_sha, donor_pixels, target_missing=True
        )
        reason = 'official body absent; corrected body synthesized from the shared legacy donor'
        report = {
            'display_id': rule.id,
            'decision': 'corrected',
            'target': 'missing',
            'reason': reason,
            'probed': [relative, rule.url],
            'evidence': {
                'original': dict(proof['original']),
                'apply_if': {
                    'official_portrait_pixels_sha256': rule.apply_pixels,
                    'official_portrait_bundle_hash': rule.apply_bundle,
                    'model_bundle_hashes': list(rule.model_hashes),
                },
            },
            'donor': donor,
            'new_object': new_object_flag(base, donor['blob_sha1']),
        }
        return Decision(rule.id, 'corrected', 'missing', reason, entry, data, report)

    try:
        actual_pixels = png_pixels(original, relative)
    except ValueError as exc:
        return skipped(
            rule,
            original,
            relative,
            f'official portrait is not a decodable PNG; re-audit {rule.id}: {exc}',
        )
    if actual_pixels == rule.pixels_sha:
        return already_correct(rule, original, relative)
    if actual_pixels != rule.apply_pixels:
        reason = f'official portrait changed; re-audit {rule.id}: {actual_pixels} != {rule.apply_pixels}'
        return skipped(rule, original, relative, reason)

    data, donor_sha, donor_pixels = checked_donor(rule, base, offline, cache)
    entry, donor = corrected_entry(rule, base, data, donor_sha, donor_pixels)
    reason = 'official body replaced by its reciprocal donor bytes'
    report = {
        'display_id': rule.id,
        'decision': 'corrected',
        'target': 'present',
        'reason': reason,
        'original': describe(relative, original),
        'probed': [relative],
        'donor': donor,
        'new_object': new_object_flag(base, donor['blob_sha1']),
    }
    return Decision(rule.id, 'corrected', 'present', reason, entry, data, report)


def encode_json(document: object) -> bytes:
    text = json.dumps(document, indent=2, ensure_ascii=False, sort_keys=False)
    return (text + '\n').encode('utf-8')


def verify_staged(staging: Path, entries: Mapping[str, Mapping[str, Any]]) -> None:
    for display_id, entry in entries.items():
        path = safe_join(staging, f'body/{display_id}.png')
        data = path.read_bytes()
        if sha256_of(data) != entry['sha256']:
            raise ValueError(f'staged body {display_id} does not match its sha256')
        if blob_sha1(data) != entry['blob_sha1']:
            raise ValueError(f'staged body {display_id} does not match its blob sha1')
        if png_pixels(data, f'staged body {display_id}') != entry['pixels_sha256']:
            raise ValueError(f'staged body {display_id} does not match its pixels')
    parsed = json.loads((staging / 'portrait-assets.json').read_text(encoding='utf-8'))
    if parsed.get('format') != FORMAT or parsed.get('entries') != entries:
        raise ValueError('staged portrait-assets.json does not round-trip')


def publish(staging: Path, output: Path) -> None:
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    retired = Path(
        tempfile.mkdtemp(dir=output.parent, prefix=f'.{output.name}.retired-')
    )
    retired.rmdir()
    try:
        if output.exists():
            os.replace(output, retired)
        os.replace(staging, output)
    except OSError:
        if not output.exists() and retired.exists():
            os.replace(retired, output)
        raise
    finally:
        if retired.exists():
            shutil.rmtree(retired, ignore_errors=True)


def verified_subset(report: dict, config: str, known: set[int]) -> set[int]:
    if (report.get('format'), report.get('version'), report.get('config_version')) != (
        'seer-portrait-verification',
        1,
        config,
    ):
        raise ValueError('Verification report does not match this configuration')
    active = report['active_ids']
    results = report['results']
    if not isinstance(active, list) or not isinstance(results, list):
        raise ValueError('Invalid verification report lists')
    statuses = {}
    for row in results:
        ident = row['id']
        if (
            type(ident) is not int
            or ident in statuses
            or row['status'] not in ('verified', 'disabled')
        ):
            raise ValueError('Invalid verification result')
        statuses[ident] = row['status']
    if (
        statuses.keys() != known
        or any(type(i) is not int for i in active)
        or len(active) != len(set(active))
        or set(active) != {i for i, status in statuses.items() if status == 'verified'}
    ):
        raise ValueError('Incomplete or inconsistent verification report')
    return set(active)


def build(
    *,
    rules_dir: Path = ROOT,
    assets: Path,
    revision: str,
    output: Path,
    config: str | None = None,
    offline: bool = False,
    verification_report: Path | None = None,
) -> dict[str, Any]:
    manifest, evidence, manifest_bytes, evidence_bytes = load_documents(rules_dir)
    rules, proofs = checked_rules(manifest, evidence)
    reference = evidence.get('reference_manifests')
    resolved_config = config or str((reference or {}).get('DefaultPackage'))
    active = set(rules)
    verification: dict[str, Any] = {}
    verification_bytes = b''
    if verification_report is not None:
        verification_bytes = verification_report.read_bytes()
        verification = json.loads(verification_bytes)
        active = verified_subset(verification, resolved_config, active)
        if verification.get('manifest_sha256') != sha256_of(
            manifest_bytes
        ) or verification.get('evidence_sha256') != sha256_of(evidence_bytes):
            raise ValueError('Verification report does not match the rule evidence')
    base = Base.open(assets, revision)

    cache: dict[str, bytes] = {}
    decisions = []
    bind_verified = None
    if verification_report is not None:
        sys.path.insert(0, str(ROOT.parents[1] / 'scripts'))
        from verify_portrait_fallbacks import bind_fallbacks

        bind_verified = bind_fallbacks

    def independent_source(url: str) -> bytes:
        if url not in cache:
            if offline:
                raise ValueError('Offline: independent portrait source is unavailable')
            cache[url] = fetch(url)
        return cache[url]

    for rule_id in sorted(active):
        try:
            decision = decide(rules[rule_id], proofs[rule_id], base, offline, cache)
            if bind_verified is not None and decision.entry is not None:
                bind_verified(
                    {'entries': {str(rule_id): decision.entry}}, independent_source
                )
        except (OSError, HTTPException, ValueError, RuntimeError) as exc:
            if verification_report is None:
                raise
            record = {'display_id': rule_id, 'decision': 'skipped', 'reason': str(exc)}
            decision = Decision(
                rule_id, 'skipped', 'unverified', str(exc), None, None, record
            )
        decisions.append(decision)
    entries = {str(d.display_id): d.entry for d in decisions if d.entry is not None}
    changed = [d for d in decisions if d.entry is not None]
    missing = [d for d in decisions if d.target == 'missing']
    counts = {
        'corrected': len(changed),
        'already_correct': sum(1 for d in decisions if d.decision == 'already_correct'),
        'skipped': sum(1 for d in decisions if d.decision == 'skipped'),
        'missing_target': len(missing),
        'new_objects': sum(
            1 for d in changed if d.report_entry.get('new_object') is True
        ),
    }

    document = {
        'format': FORMAT,
        'snapshot': {
            'repository': REPOSITORY,
            'ref': None,
            'revision': None,
            'tree': None,
        },
        'source': {'config': resolved_config, 'base_revision': base.revision},
        'entries': entries,
    }
    report = {
        'format': 'seer-portrait-materialize-report/1',
        'mode': 'git' if base.git else 'tree',
        'official': {'repository': REPOSITORY, 'revision': base.revision},
        'source': {'config': resolved_config, 'base_revision': base.revision},
        'rules': {
            'manifest_sha256': sha256_of(manifest_bytes),
            'evidence_sha256': sha256_of(evidence_bytes),
            'revision': rules_revision(rules, proofs),
            'count': len(rules),
        },
        'entries': [d.report_entry for d in decisions],
        'counts': counts,
        'open_questions': [
            '15829 has no official desktop body; its entry is synthesized from the shared '
            'legacy H5 donor 70 and is the only entry allowed to add a new path'
        ]
        if any(d.display_id == 15829 for d in missing)
        else [],
    }
    if verification_report is not None:
        by_id = {d.display_id: d for d in decisions}
        document['source'].update(
            default_version=verification['default_version'],
            model_version=verification['model_version'],
            verification_sha256=sha256_of(verification_bytes),
        )
        report['verification'] = {
            'sha256': sha256_of(verification_bytes),
            'results': [
                {
                    **row,
                    'materialization': (
                        'disabled'
                        if row['id'] not in active
                        else 'baked'
                        if by_id[row['id']].entry is not None
                        else 'verified_not_baked'
                    ),
                    'materialization_reason': (
                        by_id[row['id']].reason
                        if row['id'] in active
                        else row.get('reason')
                    ),
                }
                for row in verification['results']
            ],
        }
    index = {
        'changed': [
            {
                'display_id': d.display_id,
                'path': entries[str(d.display_id)]['path'],
                'blob_sha1': entries[str(d.display_id)]['blob_sha1'],
                'sha256': entries[str(d.display_id)]['sha256'],
                'pixels_sha256': entries[str(d.display_id)]['pixels_sha256'],
                'new_object': d.report_entry.get('new_object'),
                'target': d.target,
            }
            for d in changed
        ],
        'new_objects': [
            {
                'display_id': d.display_id,
                'blob_sha1': entries[str(d.display_id)]['blob_sha1'],
            }
            for d in changed
            if d.report_entry.get('new_object') is True
        ],
        'reused_objects': [
            {
                'display_id': d.display_id,
                'blob_sha1': entries[str(d.display_id)]['blob_sha1'],
            }
            for d in changed
            if d.report_entry.get('new_object') is False
        ],
        'summary': counts,
    }

    document_bytes = encode_json(document)
    report_bytes = encode_json(report)
    index_bytes = encode_json(index)

    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(dir=output.parent, prefix=f'.{output.name}.staging-')
    )
    try:
        (staging / 'portrait-assets.json').write_bytes(document_bytes)
        (staging / 'body').mkdir()
        (staging / 'report.json').write_bytes(report_bytes)
        (staging / 'index.json').write_bytes(index_bytes)
        for decision in changed:
            assert decision.data is not None
            safe_join(staging, f'body/{decision.display_id}.png').write_bytes(
                decision.data
            )
        verify_staged(staging, entries)
        publish(staging, output)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    return {
        'corrected': counts['corrected'],
        'already_correct': counts['already_correct'],
        'skipped': counts['skipped'],
        'missing_target': counts['missing_target'],
        'new_objects': counts['new_objects'],
        'output': str(output),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='Materialize the corrected portrait snapshot.'
    )
    parser.add_argument(
        '--assets',
        required=True,
        type=Path,
        help='bare repository, worktree or plain tree',
    )
    parser.add_argument('--revision', required=True, help='pinned 40-hex base commit')
    parser.add_argument(
        '--output', required=True, type=Path, help='staging directory to populate'
    )
    parser.add_argument(
        '--config', help='config package version recorded in the manifest'
    )
    parser.add_argument(
        '--offline', action='store_true', help='forbid H5 donor downloads'
    )
    parser.add_argument(
        '--rules-dir',
        type=Path,
        default=ROOT,
        help='directory holding manifest/evidence',
    )
    parser.add_argument('--verification-report', type=Path)
    arguments = parser.parse_args(argv)
    try:
        result = build(
            rules_dir=arguments.rules_dir,
            assets=arguments.assets,
            revision=arguments.revision,
            output=arguments.output,
            config=arguments.config,
            offline=arguments.offline,
            verification_report=arguments.verification_report,
        )
    except (ValueError, RuntimeError, OSError) as exc:
        sys.stderr.write(f'error: {exc}\n')
        return 1
    sys.stdout.write(
        f'corrected={result["corrected"]} already_correct={result["already_correct"]} '
        f'skipped={result["skipped"]} missing_target={result["missing_target"]} '
        f'new_objects={result["new_objects"]} output={result["output"]}\n'
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
