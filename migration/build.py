"""Build v2 from two raw source revisions. No SQLite input or publishing."""

from pathlib import Path
import subprocess, sys

if len(sys.argv) != 4:
    raise SystemExit('build.py NEW_DIRECTORY CURRENT_CONFIG_REV PRE_CYCLE_CONFIG_REV')
out = Path(sys.argv[1]).resolve()
prior = out / 'baseline'


def run(name, *args):
    subprocess.run(
        [sys.executable, Path(__file__).with_name(name + '.py'), *args], check=True
    )


import os

renderer = os.environ.pop('SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_FFDEC_JAR', None)
run('prepare', out, sys.argv[2])
run('prepare', prior, sys.argv[3], '--baseline')
for directory in [prior, out]:
    run('fetch_inputs', directory)
    run('enrich', directory, *(['--baseline'] if directory == prior else []))
run('seal', out, prior)
if renderer:
    os.environ['SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_FFDEC_JAR'] = renderer
    run('fetch_flash', out)
    run('render_flash', out)
