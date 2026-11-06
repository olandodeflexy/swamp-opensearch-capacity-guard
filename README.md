# OpenSearch Capacity Guard for Swamp

A typed Swamp behavior and a workflow that warn you before an OpenSearch cluster runs out of memory.

An OpenSearch cluster can be short of memory for weeks before it refuses its first request. Every shard takes some heap on the node that holds it, so a new index a day with too many shards fills the heap while the disks are half empty. More heap buys time. Fewer shards fix it. The guard reads the numbers that show it coming, and says which ones to act on now and which this week.

## What's Here

| Path | What it is |
|---|---|
| `extensions/behaviors/opensearch_capacity.ts` | Behavior type `@olandodeflexy/opensearch-capacity`. Method `snapshot` reads `/_nodes/stats/jvm,breaker` and `/_cluster/health` and writes one typed `capacity` resource. |
| `staging/indexer-capacity-guard.body.yaml` | Workflow body: a `collect` job runs the snapshot, then a `verify` job runs six asserts against the stored data. |
| `mock/opensearch_mock.py` | Local mock of the two endpoints. It plays one made-up cluster in three states: `overloaded`, `more-memory` and `fewer-shards`. |
| `setup.sh` / `reset.sh` | Builds the local Swamp repo around the source, and removes it again. |

## The Checks

| Assert | Severity | Rule |
|---|---|---|
| `cluster-not-red` | high | Cluster status is not red |
| `retained-heap-critical` | high | Old generation below 85% of heap on the worst node |
| `breaker-trips-not-increasing` | high | Parent breaker trips have not risen since the previous snapshot |
| `retained-heap-warning` | medium | Old generation below 70% of heap |
| `shard-density` | medium | No more than 20 active shards per GiB of heap, per node. [AWS advises](https://docs.aws.amazon.com/opensearch-service/latest/developerguide/bp-sharding.html) 25 at most, so this warns while there's still room |
| `all-replicas-assigned` | medium | No unassigned shards |

The workflow runs every 5 minutes. Run it with `--fail-on high` to page, or with `--fail-on medium` in CI or a weekly review.

## Design Choices

- **A typed behavior, not `command/shell`.** The asserts read numbers such as `maxOldGenPercent` because the output schema promises numbers. If the API response changes shape, the run fails at the boundary, not in a dashboard later.
- **The password can only come from a vault.** The `password` global argument is marked `sensitive`, and the definition stores only `${{ vault.get(default, opensearch-password) }}`. `swamp doctor secrets` stays clean.
- **Old generation as a proxy for retained heap.** `heap_used_percent` swings with every young-generation collection. The old-generation pool is close to what stays after GC, and that's the part that fills a cluster.
- **Shard density is measured against the smallest heap.** The node with the least heap fails first, so the budget is checked there.
- **Every run is versioned data.** Each snapshot is a version of `indexer/capacity`, so the breaker check compares it with the previous one, and the run history is the evidence.

## Run It

You need [Swamp](https://swamp-club.com/manual) installed and `swamp auth login` done once. Use two terminals, and type the same made-up password in both.

**Terminal 1: the mock cluster**

```bash
read -s "MOCK_OPENSEARCH_PASSWORD?Mock password: " && export MOCK_OPENSEARCH_PASSWORD   # zsh; in bash: read -rsp "Mock password: " MOCK_OPENSEARCH_PASSWORD
python3 mock/opensearch_mock.py --scenario overloaded
```

**Terminal 2: Swamp**

```bash
./setup.sh                                                    # repo init, vault secret, definition, workflow, validate
swamp behavior run indexer snapshot                           # one snapshot by hand
swamp workflow run indexer-capacity-guard --fail-on high      # overloaded: 4 asserts fail, exit 1
```

Restart the mock with `--scenario more-memory`. Then:

```bash
swamp workflow run indexer-capacity-guard --fail-on high      # passes, exit 0; 2 medium findings recorded
```

Restart the mock with `--scenario fewer-shards`. Then:

```bash
swamp workflow run indexer-capacity-guard --fail-on medium    # all 6 pass, exit 0
```

To inspect what was recorded:

```bash
swamp doctor secrets
swamp data versions indexer capacity
swamp workflow history list indexer-capacity-guard
```

`./reset.sh` removes the generated repo files, the local vault and the run history.

## Expected Results

| Scenario | Heap per node | Shards (active) | Worst old gen | Shards per GiB | Result at `--fail-on high` |
|---|---|---|---|---|---|
| `overloaded` | 4 GiB | 900 | 93% | 75 | Fails: old gen critical and warning, shard density, unassigned replicas |
| `more-memory` | 8 GiB | 900 | 46% | 37.5 | Passes; shard density and unassigned replicas recorded as medium |
| `fewer-shards` | 8 GiB | 180 | 14% | 7.5 | Passes all six, also at `--fail-on medium` |

The example is one new index a day, kept for about 90 days, on three nodes. With five shards and a copy of each, that's ten shards a day. With one shard and one copy, it's two.

## Limits

- It has been run in local mode against the mock, not against a live cluster.
- Breaker counters reset when a node restarts, so the trip check catches increases between snapshots, not a total since the node started.
- The mock fills in only the fields the behavior reads.
