# Master vote rounds

The SQLite release includes `peak_master_vote` alongside the existing
`peak_cost_pool` and `peak_pool_vote` tables. Only `pvpCostMode_vote.bytes`
from the verified ConfigPackage supplies master vote rounds. Neither the cost
pool, cost adjustments, previous results nor a calendar date can supply a missing
round key. The table contains **configuration, not live scores**.

| Column | Contract (all fields NOT NULL) |
| --- | --- |
| id | Official integer row ID. Not a round key; it may recur in another round. |
| subkey | Positive integer from the configuration, shared by both groups. |
| type | Integer direction: 1 increase, 2 decrease. Primary key: (subkey, type). |
| start_time, end_time | UTC TEXT, `YYYY-MM-DD HH:MM:SS.ffffff`, from Unix seconds time1 and time2. |
| candidate_ids_json | JSON array of positive integer IDs, unique within the group, in votepet order. |
| vote_number | Integer votenumber from the config. Not a score, count of candidates or voter count. |

Both groups must use the same time window. Incomplete pairs, duplicate groups,
overlapping rounds and malformed candidate lists fail publication. Non-overlapping
rounds are retained separately, independent of the machine clock. The lookup
window is start-inclusive and end-exclusive. Never combine different subkeys or
use another round to replace missing group data.

Read the table and `seerapi_metadata` in one SQLite snapshot. Metadata key
`peak_master_vote_source` contains a JSON object with `schema_version: 1`,
`config_version` matching `config_package_version`, `source` matching
`config_bundle_url`, the original `rows` array and its `sha256`. The hash covers
UTF-8 JSON with sorted object keys, no ASCII escaping and compact separators;
the original array order is significant. The final release validator reopens
the size- and digest-checked official bundle and compares both evidence and SQL
projection. A missing asset fails the build, unlike a decoded empty array.

Publish and verify the new database before enabling readers. For old databases
without the table or marker, report that the configuration is unavailable and
retain the master vote link. A verified empty table or a snapshot outside the
configured window means no active round. Invalid evidence is a data error.
Only a successful live response for a verified active round can yield an empty
ranking. Never turn a failed request into zero scores. Live values represent
popularity, not unique voters.

Example: ConfigPackage `20261211145553` has subkey `20261204`, ten increase and
twelve decrease candidates, both with vote_number 5. The UTC window runs from
2026-12-04 02:00 to 2026-12-09 16:00. These are regression facts, not defaults.
