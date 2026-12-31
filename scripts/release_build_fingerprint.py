"""Fingerprint committed database-generator inputs, excluding build state."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import subprocess


def build_fingerprint(repository: Path) -> str:
    tree = subprocess.check_output(
        [
            'git',
            'ls-tree',
            '-r',
            'HEAD',
            '--',
            '.github/workflows/portrait-subset.sh',
            'scripts',
            'packages',
            'patches/portrait-corrections',
            'patches/portrait-mappings',
            'pyproject.toml',
            'uv.lock',
            '.github/workflows/build-seerapi-data-db.yml',
        ],
        cwd=repository,
    )
    # git ls-tree does not support exclude pathspecs.
    independent = (
        b'scripts/effect_icon_',
        b'scripts/render_flash_mount_images.py',
        b'scripts/flash_',
        b'scripts/build_flash_',
    )
    inputs = (
        line
        for line in tree.splitlines(keepends=True)
        if not line.partition(b'\t')[2].startswith(independent)
    )
    return sha256(b''.join(inputs)).hexdigest()


if __name__ == '__main__':
    print(build_fingerprint(Path.cwd()))  # noqa: T201
