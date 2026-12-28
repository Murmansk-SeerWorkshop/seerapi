"""Pin public official inputs to local files, without a release database."""

import hashlib, time
from pathlib import Path
import sys
from urllib.request import urlopen
from engine.config_package_sources import parse_package_manifest

out = Path(sys.argv[1]).resolve()
for name in ['ConfigPackage', 'DefaultPackage']:
    dest = out / 'raw' / name
    dest.mkdir(parents=True, exist_ok=True)

    def fetch(filename):
        path = dest / filename
        if path.exists():
            return path.read_bytes()
        with urlopen(
            'https://newseer.61.com/Assets/StandaloneWindows64/'
            + name
            + '/'
            + filename
            + ('?t=' + str(int(time.time())) if filename.endswith('.version') else ''),
            timeout=60,
        ) as r:
            data = r.read()
        path.write_bytes(data)
        return data

    prefix = 'PackageManifest_' + name
    version = (
        (out / 'source/unity/.version').read_text().strip()
        if name == 'ConfigPackage'
        else fetch(prefix + '.version').decode().strip()
    )
    raw = fetch(prefix + '_' + version + '.bytes')
    manifest = parse_package_manifest(raw)
    if name == 'ConfigPackage':
        bundle = next(b for b in manifest.bundles if b.name == 'pgame_configs_bytes')
        data = fetch(bundle.file_hash)
        if (
            len(data) != bundle.file_size
            or hashlib.md5(data).hexdigest() != bundle.file_hash
        ):
            raise ValueError('bad bundle')
        (dest / (prefix + '.version')).write_text(version)
    else:
        for h in {
            bundle.file_hash
            for path, bundle in manifest.assets.items()
            if 'effecticon/' in path.lower()
        } | {
            b.file_hash
            for b in manifest.bundles
            if b.name == 'game_dll_gamelogic_dll_bytes'
        }:
            if hashlib.md5(fetch(h)).hexdigest() != h:
                raise ValueError('bad asset')
    print(name, version, len(raw))
