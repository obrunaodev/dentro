# VPS disk reserve and admission evidence

The read-only evaluator reports whether optional work has disk headroom in both
bytes and inodes. Its JSON report contains role names, observed device IDs,
usable space and required reserves. The evaluator leaves application reads,
erasures and other critical operations to their callers.

## Prepare the policy

Identify the actual writable backing paths for PostgreSQL data, PostgreSQL WAL,
Docker storage and backup or restore scratch. Use the effective mount namespace
and account or project quota of the processes writing to them. PostgreSQL WAL
may point to a separate volume through a symlink. Docker’s backing storage can
run low independently of host root space, and the API container’s filesystem
does not expose the PostgreSQL data volume.

Supply a UTF-8 JSON file with exactly these fields. The CLI accepts a regular
file up to 32 KiB. Capacities are integers and timestamps are Unix seconds.

| Field | Value |
|---|---|
| `schema_version` | Integer `1`. |
| `sample_max_age_seconds` | Positive freshness limit for filesystem and quota samples. |
| `policy_max_age_seconds` | Positive freshness limit for measured reserve estimates. |
| `paths` | An object keyed by `postgres_data`, `postgres_wal`, `docker_storage` and `backup_scratch`. Each role has an absolute `directory`, expected integer `device` from `st_dev`, and `quotas`, a list of applicable quota names. An empty list is the operator’s declaration that there is no additional quota for that role. |
| `devices` | An object keyed by the decimal strings of the declared device IDs. Supply one reserve estimate per device, covering all roles on it. |
| `quotas` | An object keyed by the declared quota names. Each quota has `sampled_at`, remaining `available` space, and its own `reserve` estimate. Each quota covers roles on one device. Add every applicable quota when a role is constrained at more than one level. |

A space value is an object with integer `bytes` and `inodes`. A reserve estimate
uses the following fields.

| Field | Measurement or policy |
|---|---|
| `measured_at` | When the estimate’s underlying workload evidence was captured. |
| `overlap_peak` | Peak additional concurrent use during the disconnected-backlog, catch-up and backup exercise. Measure coexistence of WAL growth, temporary files, incoming replay and backup or restore scratch on this device or quota. |
| `replay_daily_growth`, `replay_days` | Measured high-water daily growth of retained state and the approved replay window in days. Account for inbox and outbox, revision and withdrawal floors, requests and deletion markers as applicable. |
| `backup_daily_growth`, `backup_days` | Measured high-water daily growth of additional retained backups on this device or quota and the approved backup window in days. |
| `floor` | Intentional positive reserved bytes and inodes for critical writes, reconciliation and recovery margin. |

The reserve adds the overlapping peak, each daily growth multiplied by its
own horizon, and the floor. Estimate only additional space that still needs to
fit. Measure the growth terms separately from transient overlap to keep the same
allocation out of multiple terms. The tool ships no operational thresholds.

The sampler checks the device through the same directory descriptor it uses for
free blocks and inodes. Several roles on one device produce one check at the
lowest observed available byte and inode counts. Each configured quota adds an
independent check against the actual remaining space of that quota. The
operator supplies those counters for the effective writer. Make the storage
inventory cover any lower allocation limits, such as a shared thin pool, before
using this as a release gate. The sampler inspects only the specified devices
and quotas.

## Read the result

```sh
python3 rebuild/infra/disk_budget.py --policy "$DENTRO_DISK_POLICY_FILE"
```

Exit 0 and `optional_admissions: true` require every device and quota to have
fresh evidence with usable bytes and inodes strictly above its reserve. The
report returns exit 1 and holds optional work on exhaustion, a stale or future
timestamp, a changed storage device, a read-only or missing path, unknown usable
inodes, or invalid policy. An in-process caller can pass a missing sample to
`evaluate` and gets the same hold decision. Refresh filesystem and quota
evidence before its freshness expires. The result describes available space at
the measurement instant. Concurrent writes and admission reservations remain
part of the release integration.

## H2 and H3 checkpoint

Local verification creates four temporary role directories, a WAL symlink and a
Unix socket. It exercises real file and filesystem I/O, shared-device accounting,
independent quota checks, and stale or unavailable evidence. It samples no
production path and establishes no VPS capacity.

```sh
python3 -B -m unittest discover -s rebuild/infra -p 'test_*.py' -v
```

The isolated infra suite returned `Ran 23 tests in 3.249s` and `OK`. The
separate CLI check recorded this role-only checkpoint.

```text
PASS: local shared device covers postgres_data, postgres_wal, docker_storage, backup_scratch
PASS: missing backup_scratch holds optional admissions
```

H2 still needs the disconnected backlog, catch-up, private writes and backup
workload on the capped candidate. H3 still needs an isolated restore with the
compatible receipt watermarks, withdrawal and erasure floors, and private
writes preserved through the recovery boundary.
