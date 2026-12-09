# One current SeerAPI data feed

SeerAPI maintains one current runtime dataset. Do not assign it a release
number, add a numbered channel, or select SQLite readers by a schema version.
The release tag, verification marker, cache path, and pipeline checkpoint
must not encode a runtime version. Old runtime releases and their fallback
logic can be retired after every live consumer passes the cutover.

An official configuration timestamp and a SHA-256 digest identify the data
that was built. They support freshness checks, reproducibility, and weekly
comparisons; they do not select a runtime format. If the SQLite structure
changes, coordinate the required tables and columns between the producer
and live consumers before publishing. Keep integrity, schema fingerprint,
and checksum verification.

This policy applies to the organization runtime dataset, not upstream
Solaris or Python package versions. Keep weekly comparison snapshots,
maintenance boundaries, and their original bindings and checksums.

## Cutover

The runtime producer publishes to `seerapi-data-latest`. The verified digest
is `seerapi-data-verified.sha256`. Publication checks SQLite integrity, the
required tables and columns, schema fingerprint, and content digests. A runtime
schema version is no longer written.

Before enabling this on main, seed the current runtime release with the
verified predecessor and its portrait assets. Copy the verified pipeline
checkpoint to the `current` namespace and verify it against the published
database. Update all live consumers, Pages and the catch-up probe together.
Current consumer builds that require the old version field must be migrated
before the unnumbered database replaces their data source.

Keep the existing historical releases and period-bound maintenance snapshots
with their original checksums. Their original tags and metadata identify
historical inputs, not valid alternative runtime feeds. Do not delete an old
runtime release until production consumers have passed the cutover.

## History audit

- `54ac2d5` introduces database metadata and verification coverage.
- The change originating in `d91ff6d` adds structured effect icon references,
  models, and resolution tests.
- `09aac05` adds a structural-effect exclusion gate, while `65882c3` changes
  release verification and the weekly baseline workflow.
- `175fd9e` integrates effect artwork and release checks across both parents.

These commits mix runtime version handling with functional work. Any local
history rewrite must isolate only the runtime numbering changes, retain the
effect relationships, checksum validation, weekly comparisons, and merge
parents, and reproduce the approved candidate tree exactly before replacing
local main. Verify a complete backup and preserve the original local main
head separately before making that replacement. This document does not
authorize pushing a rewritten main.
