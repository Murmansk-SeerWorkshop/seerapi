# Restore the normal 4543 pet archive

Status: locally implemented and verified; publication follows linked PRs.

## Goal

Restore Jiuqing as the ordinary pet resource 4543, including its verified base
details, learnable skills and soulmark. Do not add a historical display label,
alternate pet number, separate query command or server-side gameplay claim.
Preserve provenance internally and exclude restoration from weekly new-content
announcements. Publish through the normal API-data and runtime SQLite chain.

## Evidence And Ownership

The official petInfo/4543.swf panel survives and establishes the displayed base
stats and five main skill descriptions. Official effectIcon configuration still
contains soulmark 1753, effect 2145 and icon 1730 linked to pet 4543. Icon IDs are
not soulmark primary keys. Historical client dumps must be pinned by immutable
commit and content digest and cross-checked against the official SWF and surviving
configuration. Third-party wiki pages are discovery aids, not authoritative
replacement records. Hidden SWF templates are not evidence of visible values.

Solaris owns the reviewed, source-bound supplemental records. Raw official
configuration must not be rewritten. The producer overlays a supplement only
when its target is missing, rejects conflicts and preserves ordinary resource
identity. The API-data source verifier must validate raw plus explicitly reviewed
supplements without weakening validation of other records or missing references.

## Acceptance And Publication

- Preserve real pet, skill, effect and soulmark identifiers; never infer IDs from
  similar names or fill unsupported fields merely to pass a model.
- Recover complete old learnsets where immutable snapshots permit, cross-check
  main skills and base stats against the official panel, and document conflicts.
- Verify standard list/detail/name-query output, SQLite relations, schemas and
  generated clients; rebuild twice to prove persistence without duplicates.
- Ensure this source restoration never appears as a newly released weekly pet,
  skill or soulmark and does not overwrite independent live official records.
- Run producer and caller regressions, complete tests and lint/type/diff checks.
- The user's latest delivery request is PRs for all required changes and merging
  them after verification. Commit only this work with bilingual evidence, publish
  development branches and open linked PRs. Merge the producer first, then pin
  callers to its verified merged SHA. Verify the normal generated API and runtime
  data releases and digests. No IronsBot command changes or manual deployment.

## Recovered source snapshot

Nattsu39/seer_data commit 6b739dd661f68807cc3710159ba510c5ff1cfd2f
(2023-09-04) is a third-party automated archive of official H5 configuration,
not the official repository or SeerAPI-generated data. Its monster record has
16 ordinary learning entries and fifth skill 36802. The five sequential skill
IDs 36798-36802 include two moves absent from the panel's recommended loadout;
the panel instead shows shared skills 28411 and 28412. Preserve the complete
learnset rather than treating the recommended five cards as the whole skill list.
The official SWF confirms HP 165 and total 725; conflicting wiki transcriptions
must not replace these original values.

## Workspace

Implementation uses an isolated checkout. Preserve the original effect-artwork
work in progress and all existing artifacts. Generated probes and reports stay in
ignored cache or the external validation directory, not in published packages.

## Reproducible evidence and results

- [Official visible introduction panel](https://seer.61.com/resource/pet/petInfo/4543.swf),
  SHA256 `67134f0b709d3b163cc9d6d3574be97c7643d7fc292d8379345da6917569c274`.
- [Immutable archived client configuration](https://github.com/Nattsu39/seer_data/tree/6b739dd661f68807cc3710159ba510c5ff1cfd2f/resource/config/xml).
  The packaged review catalog includes each input URL, file checksum, original
  records and a canonical records checksum. Re-extract with
  `python scripts/extract_jiuqing_archive.py --help`; this is offline tooling,
  not a runtime network dependency.
- Confirmed base stats: HP 165, attack 140, defense 110, special attack 70,
  special defense 110, speed 130, total 725; element type 100, gender 2,
  height 162 cm, weight 56 kg. Original pet-book introduction is retained.
- Complete learnset (skill ID at learning level): 10047@1, 22660@5, 14897@9,
  10313@13, 14935@17, 36798@21, 22662@25, 14898@29, 22637@33,
  22053@37, 24558@41, 36799@45, 28411@49, 36800@53, 28412@57,
  36801@61, fifth skill 36802@76. Do not substitute the recommended five
  for this full list. Parameters retain order, zero and negative values.
- Local full suite: 812 passed. Focused source/weekly regressions: 57 passed.
  Ruff, formatting, BasedPyright and whitespace checks passed.
- Full generation used config-sources `f4c33b98cdacbf92d89c8d2d6c3331c048c35b02`
  and patch-sources `6faee7c650436eb2106414d211abf1d244986999`.
  Ordinary ID and name JSON contain 4543; SQLite has all 17 skill links,
  one fifth skill and soulmark 1753. Integrity is `ok`, foreign-key violations
  are empty; effective-source exact-set validation passed.
- A second complete JSON generation reproduced pet 4543, its book entry,
  skill 36798 and soulmark 1753 without changed values. Raw source checkout
  remained clean. No model/schema/client shape changed.
- Local candidate SQLite SHA256:
  `7a2c811633bc42a6ddd8b1cade3b2ec9da9d77afa688c15076bacf987e112081`.
  This is a local candidate, not a production release checksum.

This restoration does not establish current obtainability or server-side
availability. Current official rows take precedence; missing rows alone use
reviewed originals. Live identifier conflicts fail rather than being overwritten.
