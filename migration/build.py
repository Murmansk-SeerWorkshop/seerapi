"""Build two local databases; never publish or fetch mutable Release assets."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile

if len(sys.argv) != 4:
    raise SystemExit('build.py NEW_DIRECTORY RELEASE_SQLITE IRONSBOT_ROOT')
root = Path(__file__).resolve().parents[1]
base = root.parent
out = Path(sys.argv[1]).resolve()
out.mkdir(exist_ok=False)
source = out / 'source'


def git(repo, *args):
    return subprocess.check_output(['git', '-C', base / repo, *args])


refs = {
    r: git(r, 'rev-parse', ref).decode().strip()
    for r, ref in {
        'config-sources': 'origin/main',
        'patch-sources': 'origin/main',
        'api-data': 'origin/main',
        'seerapi': 'HEAD',
        root.name: 'HEAD',
    }.items()
}
for repo, sub in [
    ('config-sources', ''),
    ('patch-sources', 'patches'),
    ('api-data', 'scripts'),
]:
    data = git(repo, 'archive', refs[repo] + (':' + sub if sub else ''))
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(
            {
                'config-sources': source,
                'patch-sources': source / 'patch',
                'api-data': out / 'scripts',
            }[repo],
            filter='data',
        )
env = dict(
    os.environ,
    PYTHONUTF8='1',
    SOLARIS_API_URL='https://api.seerapi.com',
    SOLARIS_DATA_VERSION=(source / 'unity/.version').read_text().strip(),
    SOLARIS_PATCH_VERSION=refs['patch-sources'],
)
for k in ['config', 'patch']:
    env[f'SOLARIS_{"DATA" if k == "config" else "PATCH"}_SOURCE'] = (
        f'https://github.com/Murmansk-SeerWorkshop/{k}-sources.git'
    )
subprocess.run(
    [sys.executable, 'scripts/patch_unity_only_skills.py', 'source'],
    env=env,
    cwd=out,
    check=True,
)


def digest(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


files = {
    p.relative_to(source).as_posix(): digest(p)
    for p in sorted(source.rglob('*'))
    if p.is_file()
}
(out / 'inputs.json').write_text(json.dumps({'refs': refs, 'files': files}, indent=2))


def build(v):
    wd = out / v
    shutil.copytree(source, wd / 'source')
    exe = (base / 'seerapi' if v == 'v1' else root) / '.venv/Scripts/solaris.exe'
    if v == 'v2':
        for old, new in re.findall(
            r'^\| ([^ |]+\.json) \| ([^ |]+\.json) \|',
            (root / 'docs/迁移指南.md').read_text(encoding='utf8'),
            re.M,
        ):
            p = wd / 'source/unity' / old
            q = p.with_name(new)
            if p.exists() and not q.exists():
                shutil.copyfile(p, q)
    args = (
        ['analyze', 'data', '-m', 'db']
        if v == 'v1'
        else [
            '--package-name',
            'solaris.analyze.analyzers',
            '--package-name',
            'solaris.extra_dango',
            '--package-name',
            'solaris.extra_somua',
            'data',
        ]
    )
    with (wd / 'build.log').open('wb') as log:
        return subprocess.run(
            [
                exe,
                *args,
                '--db-url',
                'sqlite:///base.sqlite',
                '--api-version',
                v,
                '--api-url',
                env['SOLARIS_API_URL'],
            ],
            cwd=wd,
            env=dict(env, SOLARIS_API_VERSION=v),
            stdout=log,
            stderr=subprocess.STDOUT,
        ).returncode


with ThreadPoolExecutor(2) as pool:
    codes = list(pool.map(build, ['v1', 'v2']))
if any(codes):
    sys.exit(1)
for script in ('report', 'compat'):
    subprocess.run(
        [sys.executable, root / 'migration' / (script + '.py'), out, *sys.argv[2:]],
        check=True,
    )
results = json.loads((out / 'diff.json').read_text(encoding='utf8'))['tables']
if any(not r['semantic_equal'] for r in results.values()):
    raise SystemExit('Extension differences detected; inspect diff.md')
