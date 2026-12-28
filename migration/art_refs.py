import hashlib, io, subprocess, re
from PIL import Image
from urllib.request import urlopen
from pathlib import Path


def references(entries, raw):
    mirror = Path(__file__).resolve().parents[2] / 'seer-unity-assets.git'
    refs = {}
    with subprocess.Popen(
        ['git', '--no-lazy-fetch', '-C', mirror, 'cat-file', '--batch'],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:
        try:
            for e in entries:
                if not e.available or e.asset_kind not in (
                    'pet_head',
                    'pet_body',
                    'element_type',
                ):
                    continue
                match = re.fullmatch(
                    r'([\w.-]+/[\w.-]+)@([a-f0-9]{40}):(newseer/[\w./-]+\.png)#blob:([a-f0-9]{40})',
                    e.source,
                )
                if not match:
                    continue
                repo, rev, path, h = match.groups()
                local = raw / (h + '.png')
                if e.asset_kind == 'pet_body' and not local.exists():
                    continue
                if local.exists():
                    data = local.read_bytes()
                else:
                    proc.stdin.write((h + '\n').encode())
                    proc.stdin.flush()
                    header = proc.stdout.readline().split()
                    if header[-1] == b'missing':
                        with urlopen(
                            f'https://raw.githubusercontent.com/{repo}/{rev}/{path}',
                            timeout=30,
                        ) as r:
                            data = r.read()
                    else:
                        data = proc.stdout.read(int(header[-1]))
                        proc.stdout.read(1)
                if hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest() != h:
                    raise ValueError(h)
                with Image.open(io.BytesIO(data)) as im:
                    refs[e.source] = [
                        *im.size,
                        hashlib.sha256(im.convert('RGBA').tobytes()).hexdigest(),
                    ]
        finally:
            proc.stdin.close()
    return refs
