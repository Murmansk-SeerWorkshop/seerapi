"""Fetch original SWFs independently of any reference database."""

import sys, sqlite3, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen
from urllib.error import HTTPError

out = Path(sys.argv[1]).resolve()
raw = out / 'raw/swf'
raw.mkdir(exist_ok=True)
with sqlite3.connect((out / 'v2/enhanced.sqlite').as_uri() + '?mode=ro', uri=True) as c:
    ids = [
        r[0]
        for r in c.execute('select distinct icon_id from soulmark_icon where icon_id>0')
    ]


def fetch(i):
    p = raw / f'{i}.swf'
    if p.exists():
        return True
    for n in range(3):
        try:
            with urlopen(
                f'https://seer.61.com/resource/effectIcon/{i}.swf', timeout=12
            ) as r:
                data = r.read()
                if data[:3] not in (b'FWS', b'CWS', b'ZWS') or len(data) < 8:
                    raise ValueError(i)
                p.write_bytes(data)
                return True
        except HTTPError as e:
            if e.code == 404:
                return False
            if n == 2:
                raise
        except OSError:
            if n == 2:
                raise
        time.sleep(n + 1)


with ThreadPoolExecutor(12) as pool:
    print(sum(pool.map(fetch, ids)), len(ids))
