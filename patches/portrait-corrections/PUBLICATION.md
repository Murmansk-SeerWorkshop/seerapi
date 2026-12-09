# Portrait publication

See [Current publication: weekly portrait verification](#current-publication-weekly-portrait-verification)
for the active contract. The following legacy distribution notes are retained
as history.

The core SeerAPI database, base `pet_body` data and the correction assets
remain separate. The calculator and other clients opt in to corrections
without rewriting their official portrait caches. No separate patch tag
is required.

## Publish one manifest

1. Check the active rows against the new official release inputs. A missing
   baseline or changed fingerprint does not prove the artwork is fixed.
   Revalidate a changed row before applying it again. Keep `15829` conditional:
   it is absent from the frozen official asset inventory, and only a client with matching
   official portrait and model evidence may apply it.
2. Export the verified directory and attach its unchanged manifest bytes to
   the existing data Release as `portrait-corrections-manifest.json`. Attach
   the referenced `portrait-<id>.png` files beside it. Filenames are additive;
   the database, its checksum and its verification marker are unchanged.
3. After the data release has passed its original verification gate, run
   `publication.py` with the released database SHA256, the local manifest
   and the manifest's HTTPS Release URL. Read back the actual database digest,
   manifest and PNGs. Check file and decoded pixel hashes against the frozen
   inputs before exposing the index.
4. Attach the generated `portrait-corrections-index.json` to that same
   Release and expose **the exact same index bytes** from the API, for example
   `/v1/data/portrait-corrections-index.json` on a static v1 data service.
   The API serves discovery data only; there is one correction manifest,
   not an independent copy of the correction rules.

## Consume and retire

The client can resolve either index to the same manifest revision and SHA256.
When both entry points are available, they must designate the same publication
and manifest digest before the client presents their results as equivalent.
Fetch the manifest and verify its exact digest before trusting its image
references. If the Release tag is updated mid-read, a mismatch is a transient
failure: retain installed data and retry from a fresh index. No new correction
is applied on discovery or when proofs do not match. Show the matching rows
for selection, double-check the assets on install, and retain approved bytes
locally. Missing or stale official proofs fall back to the original rendering.

When the official fix is verified, publish a replacement manifest omitting
that row. An empty manifest can explicitly retire the last correction. Do not
fall back to a previous correction catalog just because a new one is empty.

This contract does not deploy an endpoint. Release workflow wiring and API
hosting are separate deployment steps, and the public SeerAPI host requires
maintainer approval.

## Murmansk-Seer operation

The fork's **Verify Portrait Corrections** workflow runs after a successful
current database workflow, with hourly catch-up at minute 23. For a new digest it verifies the database and both
markers, the released rules and PNGs, the frozen official mirror portraits, and
official model aliases, dependencies, and camera settings. It only changes
both discovery indexes after those checks. An unexpected official change requires
review; even matching replacement pixels alone do not authorize retirement.

The fork's Pages workflow checks for a new verified index at minutes 13 and
43 of each hour. It rechecks the active database digest, release marker,
manifest and PNG digests before deployment. An unchanged index is a no-op;
a mismatch keeps the previous Pages deployment. Follow the current
`seerapi-data-verified.sha256` marker rather than accepting an old index during this interval.
Neither workflow writes to the official portrait cache or changes the current
database. The two published URLs may temporarily disagree during deployment;
clients must not apply new entries from a mismatched pair.

Re-downloading server data replaces only official inputs. Installed corrections
remain in a separate local store keyed by display ID. An installed correction
may be used while the official pixels, bundle, geometry and model still match;
otherwise render the fresh official image and retain the inactive local record
for inspection or removal. If the official image already matches the
replacement, no overlay is necessary. A different replacement for the same ID
requires an explicit override; importing another ID never replaces it.
## Historical unified PNG distribution

The default SQLite includes effective portrait PNGs in
`pet_portrait_correction`, keyed by display ID. Official asset provenance in
`render_asset_manifest` stays unchanged so clients can still compare against
the official original. Consumers that do not read the new table retain their
legacy portrait behavior.

Official portrait and model evidence is checked before writing the release.
The release carries `seer-supplement-index.json`, which binds the database
digest, calculator-compatible projection of the existing Jiuqing restoration,
and the existing per-display-ID portrait rules. The calculator uses one
selection flow; it does not replace its official cache.
## Current publication: weekly portrait verification

The reviewed rules are candidates, not a list of images that must be
overridden. Each database build checks the candidates against its frozen
official inputs. Only verified and materialized corrections belong to the
published mapping, SQLite mapping table, and corrected asset snapshot.
An unproven rule stays in the candidate set for the next build. It does
not carry its last verified image into the new release.

The asset snapshot starts from the current official asset mirror, including
when the active set is empty. Consumers must switch to the revision bound
to the new database. A PNG cached for an older revision is not evidence
that its correction is still valid. Missing official artwork remains missing.

Game source identity, database integrity, and consistency of the published
artifacts are still release requirements. A rule being inapplicable is not
a failed database integrity check. The older PNG/BLOB distribution notes
above describe the previous contract, not an operational fallback.
