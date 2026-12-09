"""Bind an independently verified download to each published portrait."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen

CNB_REVISION = 'ca59e8f1b3cbdb566303706786284b9b475b2444'
CNB_ROOT = 'https://cnb.cool/SeerAPI/seer-unity-assets/-/git/raw'
H5_ROOT = 'https://seerh5.61.com/resource/assets/fightResource/pet'


def _download(url: str) -> bytes:
    request = Request(url, headers={'User-Agent': 'seerapi-build/1.0'})
    with urlopen(request, timeout=20) as response:
        if response.geturl() != url:
            raise ValueError(f'Unexpected redirect for portrait fallback: {url}')
        return response.read()


def fallback_url(display_id: str, entry: dict) -> str:
    donor = entry['donor']['id']
    if type(donor) is not int or donor <= 0:
        raise ValueError(f'Invalid donor identity for portrait {display_id}')
    if entry['rule'] == 'desktop_reciprocal_swap':
        url = (
            f'{CNB_ROOT}/{CNB_REVISION}/'
            f'newseer/assets/art/ui/assets/pet/body/{donor}.png'
        )
    elif entry['rule'] in {
        'official_legacy_own_id',
        'official_legacy_shared_model',
    }:
        url = f'{H5_ROOT}/{donor}.png'
    else:
        raise ValueError(f'No independent source for portrait {display_id}')
    return url


def check_bindings(document: dict) -> None:
    for display_id, entry in document['entries'].items():
        if entry.get('fallback_urls') != [fallback_url(display_id, entry)]:
            raise ValueError(f'Invalid bound fallback for portrait {display_id}')


def bind_fallbacks(document: dict, fetch: Callable[[str], bytes] = _download) -> None:
    entries = document['entries']

    def verify(item: tuple[str, dict]) -> tuple[str, str]:
        display_id, entry = item
        url = fallback_url(display_id, entry)
        data = fetch(url)
        if hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError(
                f'Independent source bytes differ for portrait {display_id}'
            )
        return display_id, url

    with ThreadPoolExecutor(max_workers=8) as pool:
        verified = list(pool.map(verify, entries.items()))
    for display_id, url in verified:
        entries[display_id]['fallback_urls'] = [url]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--check-only', action='store_true')
    parser.add_argument(
        '--offline',
        action='store_true',
        help='Check staged URL identities without fetching',
    )
    arguments = parser.parse_args()
    document = json.loads(arguments.manifest.read_bytes())
    if arguments.offline:
        check_bindings(document)
        return
    bind_fallbacks(document)
    if arguments.check_only:
        return
    arguments.manifest.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
        encoding='utf-8',
    )


if __name__ == '__main__':
    main()
