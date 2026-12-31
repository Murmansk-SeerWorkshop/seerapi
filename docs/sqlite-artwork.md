# Runtime SQLite and soulmark artwork

The release reads ConfigPackage/effectIcon.bytes and publishes only
`soulmark_icon(soulmark_id, pet_id, effect_id, icon_id, source, updated_at)`.
The four IDs form the key. Multiple bindings can share an icon; retain all
bindings and use **icon_id** (not soulmark_id or effect_id) for image lookup.
There is no PNG, download status, renderer preference or
`soulmark_icon_png` render-manifest entry in SQLite.

- Unity: one `render_asset_manifest` row per distinct icon ID. Kind
  `soulmark_icon`, decimal asset key, repository path
  `newseer/assets/art/ui/assets/effecticon/{icon_id}.png`. Use the existing
  official artwork metadata and pinned repository source. An unavailable
  Unity entry does not imply that the Flash version is missing.
- Flash: read `manifest.json` at the root of
  `Murmansk-SeerWorkshop/seer-flash-assets` on `main`. Look up the decimal key
  in `icons`. Resolve the case-sensitive path in the same repository snapshot
  and verify PNG bytes against the mandatory SHA-256 before use.
  Example shape (digest abbreviated):

```json
{"icons":{"307":{"sha256":"...","path":"effectIcon/307.png","swf_sha256":null}}}
```

The initial import of legacy PNGs may have a null SWF digest.
New conversions record the source SWF SHA-256. The database build
does not fetch this manifest or run image generators. The conversion modules
remain available separately; legacy shard CLI: `scripts/effect_icon_cache_tools.py`.

## Build evidence

CI retains the `release-diagnostics` artifact for 14 days: rejected effect
candidates (JSON Lines), weekly preview HTTP probe (JSON), and unresolved
skin references (Markdown). Local builds use `SEERAPI_DIAGNOSTICS_DIR` or
`.artifacts/release-diagnostics`. Soulmark download and render issues belong
to the independent image job, not to SQLite or release attachments.

The pinned DefaultPackage version (`default_package_version`) remains needed
for official artwork verification. The independent `refresh-mount-images.yml`
job retries missing mounts every two hours using the verified current release.
The DB build notices changes to `generated-render-assets` on its next poll;
if that snapshot cannot be read it still publishes Unity inventory.

Weekly source snapshots, comparison baselines, preview URLs, business facts
and portrait verification stay in the normal data pipeline. Previous releases
are checked against their own schema fingerprints; new releases reject
diagnostic tables and extra icon columns and run VACUUM before publication.
