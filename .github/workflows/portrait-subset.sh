#!/usr/bin/env bash
set -euo pipefail
: "${BASE_REVISION:?}" "${CONFIG_VERSION:?}" "${DEFAULT_VERSION:?}" "${MODEL_VERSION:?}" "${PACKAGE_CACHE:?}"
[[ "$BASE_REVISION" =~ ^[0-9a-f]{40}$ ]]
for version in "$CONFIG_VERSION" "$DEFAULT_VERSION"; do
  [[ "$version" =~ ^[0-9]{14}$ ]]
done
[[ "$MODEL_VERSION" == unavailable || "$MODEL_VERSION" =~ ^[0-9]{14}$ ]]
work="$RUNNER_TEMP/corrected-portraits"
mkdir -p "$work"
url=https://github.com/Murmansk-SeerWorkshop/seer-unity-assets.git
git clone --filter=blob:none --no-checkout --depth 1 --branch main "$url" "$work/assets"
test "$(git -C "$work/assets" rev-parse HEAD)" = "$BASE_REVISION"
PYTHONPATH=scripts python patches/portrait-corrections/refresh.py \
  --default-version "$DEFAULT_VERSION" --config-version "$CONFIG_VERSION" \
  --model-version "$MODEL_VERSION" --package-cache "$PACKAGE_CACHE" --report "$work/verification.json"
python patches/portrait-corrections/materialize.py --assets "$work/assets" --revision "$BASE_REVISION" \
  --config "$CONFIG_VERSION" --verification-report "$work/verification.json" --output "$work/staged"
python scripts/verify_portrait_fallbacks.py --offline "$work/staged/portrait-assets.json"
digest="$(sha256sum "$work/staged/portrait-assets.json" | cut -d' ' -f1)"
tag="portrait-corrected-$CONFIG_VERSION-$digest"
python patches/portrait-corrections/snapshot.py --staging "$work/staged" --assets-repository "$work/assets" \
  --base-revision "$BASE_REVISION" --branch portrait-corrected --tag "$tag" \
  --report "$work/snapshot.json" --published-manifest "$work/portrait-assets-release.json"
revision="$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["commit"])' "$work/snapshot.json")"
[[ "$revision" =~ ^[0-9a-f]{40}$ ]]
python scripts/verify_portrait_snapshot.py --manifest "$work/staged/portrait-assets.json" \
  --revision "$revision" --ref "$tag" --no-compare-base --json-report "$work/portrait-readback.json"
python scripts/verify_portrait_fallbacks.py --offline "$work/portrait-assets-release.json"
printf 'revision=%s\nref=%s\n' "$revision" "$tag" >> "$GITHUB_OUTPUT"
