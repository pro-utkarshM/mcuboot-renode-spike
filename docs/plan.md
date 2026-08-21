# Cut the OTA power-loss proof to under 24 hours

## Status — branch `proof-runtime-24h`

Workstream A foundation has landed and is differentially verified.

| Landed | Commit |
| --- | --- |
| `run_fault_suffix` split out of `traced_update` | `5c61004` |
| `controller/build_checkpoint.py`, `controller/persistent_worker.py`, `tests/verify_cutpoint.sh` | `f6f5c16` |
| Renode `@path` resolution fix, measured differential | `96425de` |

**Measured 2026-08-21, stock `boot.resc`, one worker:**

- Post-upload checkpoint built at completed operation 10,165 in 17.71 s.
- Cuts 10,166 / 15,355 / 30,709 and the block 20,000–20,005 produced from it,
  all graded by the unchanged `tests/verify_cutpoint.sh`, all pass.
- All nine rows differ from freshly generated fresh-process rows in exactly one
  column — `uart_raw_hash`, already excluded by `tests/determinism.sh:46-48`.
- Six-cut A/B: **156 s → 76 s, 26.00 → 12.67 s/case, 2.05x**.

This 2.05x is from checkpointing alone and is orthogonal to native RAM + ROMD,
which prior experiments measured at a further ~1.4x.

**Not yet done in A:** switch the worker to `renode/boot-native-ram.resc`,
decide/build ROMD, sweep worker lifetime (24/48/96 branches), and wire the
worker into `tests/run_matrix.sh` behind the opt-in switch. Nothing calls the
worker from `make proof` yet, so the reference path and the verdict are
unchanged.

**Scope limit worth remembering:** the worker only serves cuts after the
checkpoint operation. Upload cuts 1–10,165 (33% of the matrix) still run the
fresh path — that is what Workstreams D and E address.

## Context

`make proof` must execute **153,545 emulated cases** (30,709 cut points × 5 repetitions).
The contract is fixed: `tests/verify_state.py:266` requires matrix row `i` to be cut point
`i` for all `i`, and `tests/finalize_proof.py:52` requires
`deterministic_outcomes == cut_points * repetitions`. No sampling, no dedup, no repetition
reduction. Every case runs.

So the only levers are **cost per case** and **aggregate parallelism**.

**Target rate: 153,545 / 86,400 s = 1.777 cases/s sustained.**

The central finding: **a ~10x speedup is already built, measured, and differentially
verified in this repo — and is not in the production path.** `controller/ota_controller.py:26-27`
reads `RENODE_BOOT_SCRIPT`, but nothing in `Makefile`, `tests/run_matrix.sh`, or
`tests/run_cutpoint.sh` ever sets it, so `make proof` still runs the slow `boot.resc`.
The persistent worker that produced the fast numbers lives in gitignored `artifacts/`
(`DISTRIBUTED_PROOF.md:8-13`). The main job is promotion, not invention.

### Where the time goes

| Configuration | Per case | Rate | Source |
| --- | ---: | ---: | --- |
| Reference fresh-process, isolated | 21.9–35.4 s | — | `artifacts/flash-benchmark/isolated/**/profile.json` |
| Reference fresh-process, `MATRIX_JOBS=8` | — | 0.128 c/s → 13.92 days | `PROOF.md:150-152` |
| Persistent + ROMD, 8 workers, 16 branches | 17.9 s | 0.437 c/s → 4.07 days | `artifacts/runtime-profile/architecture/persistent-worker-throughput-romd-*` |
| Persistent + native RAM, 8 workers | 5.20 s | 1.506 c/s | `artifacts/tlib-profile/native-ram-pool-1786303370/` |
| **Persistent + native RAM + ROMD, 8 workers** | **3.70 s** | **2.106 c/s** | `artifacts/tlib-profile/native-ram-romd-pool-8x6-1786296109/` |
| Same, 1 worker, 24 branches | 2.76 s | 0.360 c/s | `artifacts/runtime-profile/architecture/persistent-worker-native-ram-lifetime-24c-*` |
| Weighted whole-matrix projection, persistent | — | 1.254–1.376 c/s → 31–34 h | `DISTRIBUTED_PROOF.md:437-438` |

"~3 days" appears nowhere in the repo; it sits between the 4.07-day ROMD-persistent figure
and the 6.2-day 8-way fresh-process figure. Step 0 pins it down.

### Warm-case stage breakdown

From the 48-case `pool-8x6-1786296109` run (mean 3.697 s, median 2.618 s):

| stage | mean | median | % |
| --- | ---: | ---: | ---: |
| **restore_start** | **1.560 s** | 0.706 | **42.2%** |
| recovery_boot | 0.825 | 0.651 | 22.3% |
| fault_hook | 0.419 | 0.385 | 11.3% |
| stability_boot_2 | 0.288 | 0.301 | 7.8% |
| verifier | 0.241 | 0.232 | 6.5% |
| stability_boot_1 | 0.191 | 0.174 | 5.2% |
| everything else | 0.169 | — | 4.7% |

`restore_start` mean 1.560 s against median 0.706 s and max 5.358 s: **the first snapshot
restore per worker costs ~5.4 s, later ones ~0.6 s.** That is amortizable, not intrinsic.

### Already-measured dead ends — do not re-run these

Three plausible-sounding optimizations were already tested and failed. They are recorded
here so nobody spends a day rediscovering them.

- **Event-driven WFI fast path.** Cut `requested_instructions` 13x (1.04e9 → 7.8e7) and
  `wfi_returns` 46x, with **zero wall-clock effect** (7.346 s vs 7.387 s).
  `artifacts/wfi-upload/1786302640/result.json`. The upload is not WFI-dispatch-bound.
  It also needs a Renode patch that is not in this repo.
- **Native *flash* path** (`renode/boot-native-flash.resc`, `NativeFaultInjectingFlash.cs`).
  A **58% regression**: 45.5 M vs 28.6 M cpu_usec.
  `artifacts/native-flash-bench/*/resource.txt`. Only native **RAM** (`boot-native-ram.resc`)
  is the win. Do not confuse the two.
- **`SetGlobalAdvanceImmediately`.** Measured slower (28.38 s vs 26.97 s).

---

## Step 0 — Pin the real baseline (blocking, ~1 h)

1. Record for the run that produced the 3-day figure: which runner (`tests/run_matrix.sh`
   vs `scripts/distributed/proofctl.sh`), the value of `RENODE_BOOT_SCRIPT`,
   `MATRIX_JOBS` / `PROOF_WORKER_JOBS`, and which hosts participated.
2. Re-anchor on the main host:
   ```bash
   MATRIX_BATCH_LIMIT=4 MATRIX_JOBS=8 make matrix                    # reference anchor
   WORKERS=8 BRANCHES=6 ./artifacts/run_native_ram_romd_pool_probe.sh # persistent anchor
   ```
3. Supersede the stale 62.68 s / 13.92-day prose at `PROOF.md:150-153` with both measured
   rates. That figure predates the native-memory work.

---

## Workstream A — Promote the persistent native-RAM(+ROMD) executor

**The main body of work.** ~10x, already differentially verified, just not shipped.

What already exists in-tree:

| Piece | Location |
| --- | --- |
| Checkpoint pause at an op boundary | `renode/FaultInjectingFlash.cs:425-430` (`CHECKPOINT_AFTER_OPERATION`) — **zero call sites** in any `*.py`/`*.sh` |
| Host-handle rebind across serialize | `renode/FaultInjectingFlash.cs:482-488` (`[PostDeserialization]`) |
| Clean-lineage guard | `renode/FaultInjectingFlash.cs:304-315` |
| Native RAM platform | `renode/platform-native-ram.repl`, `renode/boot-native-ram.resc`, `renode/NativePowerLossRam.cs` |
| ROMD patch | `renode/renode-1.16.1-romd.patch` (`tlib_map_range_romd`, `SetMappedMemoryWritesViaIo`) |
| Snapshot round-trip test | `tests/test_native_power_loss_ram.py:85-97` — passing |
| Per-cut checkpoint fields in manifest | `tests/distributed/manifest.py:454-469`, validated by `verify_case_checkpoint` at `:568-590` |
| Executor checkpoint env plumbing | `tests/distributed/run_shard.py:161-162` (`DISTRIBUTED_CHECKPOINT_ID`/`_FILE`, `{checkpoint_file}` template) |

Untracked, must be promoted: `artifacts/persistent_snapshot_worker.py` (the executor),
`artifacts/native_upload_checkpoint.py` (checkpoint builder),
`artifacts/compare_native_branches.py` (differential comparator).

Tasks:

1. **Move the three prototypes into the tracked tree** as `controller/persistent_worker.py`,
   `controller/build_checkpoint.py`, `tests/compare_branches.py`. Gate behind one opt-in env
   switch so `make proof` is byte-identical when it is absent — mirror how
   `DISTRIBUTED_PROOF_ID` gates the distributed finalizer in `tests/finalize_proof.py`.
2. **Reuse the verifier chain unchanged.** The worker must still call
   `tests/verify_state.py verify-run`, `tests/check_fault_snapshot.py`, and
   `tests/summarize_cutpoint.py` exactly as `tests/run_cutpoint.sh:35-57` does. The evidence
   contract is what makes the speedup admissible at all.
3. **Keep trace re-basing** from `artifacts/branch_experiment.py:102-135` (`normalize_trace`
   re-bases `op=` by `cut-1`) so rows still carry original indices 1..30,709.
4. **Raise worker lifetime to ≥24 branches.** `native-ram-lifetime-24c` ran 24 branches with
   `all_checks_pass=True`, `restore_start` falling to 0.728 mean / 0.584 median, and beat the
   5-branch config (0.360 vs 0.333 c/s). Sweep 24 / 48 / 96 branches per worker watching
   `process_metrics.fd_count` and `rss_kib` for leaks. **Cheapest win in the whole plan** —
   it attacks the single largest warm-case stage.
5. **Decide on ROMD explicitly.** It is worth ~30% in the pool (5.20 s → 3.70 s mean case)
   but requires rebuilding Renode from source with `renode/renode-1.16.1-romd.patch`; the
   pinned `antmicro/renode:1.16.1` image (digest `sha256:fc2a8c1b…`, `PROOF.md:22`) does not
   have it. That changes a pinned proof input, so `PROOF.md` must record the new build
   identity and hash. `DISTRIBUTED_PROOF.md:136-144` already reserves manifest fields for
   exactly this (`renode_builds.build_identity`). **Recommendation: take it** — 30% is the
   difference between making 24 h and not, and the manifest schema already anticipates it.
6. **Differential gate before adoption.** Run `compare_branches.py` on cuts
   1, 9000, 10166, 15355, 20000, 30695, 30708, 30709 against fresh-process references. All of
   `flash_hash`, `trace_hash`, `uart_semantic_hash`, `mcumgr_hash`, `fault_snapshot_hash`
   must match — the same five columns `tests/determinism.sh:46-48` compares. `uart_raw_hash`
   is expected to differ and is already excluded (`PROOF.md:81-83`).

Expected: 0.128 → ~1.3 c/s whole-matrix. **13.92 days → 31–34 h.** Steps 4 and 5 are what
push it further.

---

## Workstream B — Warm-case micro-costs

At 28 s/case these were noise. At 2.6–3.7 s/case they are not.

1. **Controller poll granularity.** `controller/ota_controller.py:45-50` polls at
   `time.sleep(0.05)`; `:192` sleeps 0.5 s between mcumgr attempts. Python CPU is only
   0.06–0.22 s per case (`artifacts/runtime-profile/cut-*/process-profile.json`), so these
   are pure added latency. With ~10 waits per case that is up to 0.5 s against a 2.6 s warm
   case — **~19%**. Drop to 5 ms. Trivial change, no contract surface.
2. **`String.CompareOrdinal` at 6.89% exclusive CPU** — *more than `TlibExecute` at 4.58%*
   (`artifacts/native-flash-profile-current/top-exclusive.txt`). String comparison should not
   outrank the actual emulation. Likely Renode monitor/log string handling in a hot loop.
   Timebox one investigation with the already-downloaded `artifacts/tools/dotnet-trace`; if
   it is log-path related, `--hide-log` may already be set but the log sink still formatting.
3. **UART PTY polling**: `Console!Interop+Sys.Read` + `Syscall.read` = 10.65% combined.
   Related to (2); investigate together.

Expected: 15–25% on the warm path. Low risk, small diffs.

---

## Workstream C — Fix the scheduling structure

Contract-neutral, mechanical.

1. **Batch-of-8 barrier.** `tests/run_matrix.sh:111-150` schedules a contiguous batch,
   `wait`s for every PID, and discards all 8 rows if any one fails (`:134-137`). Case cost
   varies 24.1 s → 35.4 s by cut (cut 9000 is the worst), a **~45% straggler spread**, so
   every batch pays `max` instead of `mean`, and one flake wastes 8 cases. Replace with a
   rolling work queue: keep `jobs` in flight, start the next cut as each finishes. Rows are
   already validated individually at `:139-147`; buffer them and append in cut order to
   preserve the `wc -l`-based resume at `:96`.
2. **Serial repetitions.** `tests/determinism.sh:24-32` is a bare `for repetition in 2 3 4 5`
   over full matrices. They are independent by construction. On a saturated main host this
   changes nothing directly, but it is what lets repetitions shard across hosts —
   prerequisite for Workstream F.
3. **Re-benchmark concurrency.** `MATRIX_JOBS=8` (`Makefile:2`) was tuned by commit `bd77e2e`
   against the fresh-process path at 411 MB RSS and two processes per case. Persistent
   workers are 347 MB and one process. The old 16-worker regression was severe (per-case
   23.5 s → 37.5 s) but was measured on the *old* path. Re-sweep 8 / 12 / 16 with
   `artifacts/run_native_ram_romd_pool_probe.sh` and re-pin.

Expected: 10–25% on top of A.

---

## Workstream D — The upload prefix (only if still short)

After A, the 20,530 swap cuts (67%) start from a post-upload checkpoint, but the 10,165
upload cuts (33%) still pay the full ~15 s serial upload
(`artifacts/timing-cut1/mcumgr-commands.log`: `elapsed_seconds=14.914`). That Amdahl ceiling
is why the persistent projection lands at 31–34 h rather than 8 h.

**D1. Raise the emulated UART baud rate.** 136,000 UART characters at 115200 baud is ~11.8
emulated seconds. Raise it in `renode/platform.repl` and in the connstring at
`controller/ota_controller.py:155-158` (`baud=115200`) to 1,000,000 — a rate the real
nRF52840 UARTE genuinely supports, so fidelity holds.

*Caveat, stated honestly:* the WFI result above shows wall time did **not** track
`requested_instructions`, so the mechanism here is not "less spinning" — it is fewer
time-framework quanta and fewer PTY read syscalls, which is where the profile actually shows
the cost (64% blocking in `Monitor.Wait` / semaphores, 10.65% in `read`). **This is a
hypothesis with a cheap test, not a known win.** Measure a single clean trace before
building anything on it.

Why it is contract-neutral if it works: baud is a transport parameter. Same bytes, same SMP
packets, so trace, `flash_hash`, `uart_semantic_hash`, `mcumgr_hash`, and
`fault_snapshot_hash` are unchanged; only `uart_raw_hash` timing shifts, and that column is
already excluded (`tests/determinism.sh:46-48`).

**Hard gate:** the clean trace must remain exactly 30,709 ops with an identical
`clean_trace_sha256`. `tests/run_matrix.sh:61-85` already refuses an unsafe resume when the
hash moves, so drift surfaces immediately. If the count or hash changes, abandon D1.

**D2. MTU.** `mtu=256` at `controller/ota_controller.py:157`.
`artifacts/timing-cut1-mtu512/uart.log` is 6,373 bytes vs 11,240 for the 256 run — MTU 512
roughly halved UART traffic but was never carried through to a wall-clock number. Finish the
sweep at 512 and 1024 under the same trace-hash gate.

**D3. Quantum.** `artifacts/persistent_snapshot_worker.py:32-38` exposes `RENODE_QUANTUM`
(→ `emulation SetGlobalQuantum`) with no recorded measurement. Default is 100 µs; sweep
0.5 / 1 / 5 ms. Cheap to try alongside D1 since it is the same mechanism.

---

## Workstream E — Checkpoint density in the swap phase

Only if still short after A+C+D. Today there is a single checkpoint at cut 10,166, so a cut
at 30,000 replays ~19,800 swap operations.

The swap phase is highly regular: 22 erases at `op = 10166, 10174, 10175, 11201, 12227,
13253, …, 29669`, period 1,026 ops, alternating secondary `0x8X000` and primary `0x0X000`.
Placing checkpoints on those erase boundaries drops the mean replayed prefix from ~10,000
ops to ~500.

- Build with `CHECKPOINT_AFTER_OPERATION` (`renode/FaultInjectingFlash.cs:425-430`) via the
  promoted `controller/build_checkpoint.py`.
- Register per-cut; the manifest fields already exist (`tests/distributed/manifest.py:454-469`)
  and are validated at dispatch (`:568-590`).
- Respect the lineage rule — checkpoints are per-repetition and per-architecture, never
  shared (`DISTRIBUTED_PROOF.md:214-219`). 22 × 5 repetitions × 2 architectures ≈ 220 blobs;
  budget the disk.
- Hash-verify each checkpoint against the clean trace before use.

---

## Workstream F — Make the cluster contribute

`DISTRIBUTED_PROOF.md:15-19,42-43` records that neither auxiliary was reachable, so the
spare-x86 and Pi rates in the projection table are still blank.

1. **Spare 4-core x86** (`scripts/distributed/setup-x86-worker.sh`): qualify, then sweep with
   `scripts/distributed/benchmark-worker.sh --worker-counts 1,2,3,4`. Note
   `tests/distributed/benchmark_worker.py` **shells out to `PROOF_BENCHMARK_HARNESS`, which
   does not exist in this repo** (`:27-31` defines the required metrics but nothing produces
   them) — the promoted `controller/persistent_worker.py` from Workstream A should become
   that harness. Small integration task, easy to miss.
2. **Pi 5** (`scripts/distributed/setup-pi-worker.sh`): needs the pinned ARM64 Renode portable
   package (`renode-1.16.1.linux-arm64-portable-dotnet.tar.gz`, SHA-256
   `fff3a098c96ed0a4ffbdff3f028c9c5fde432db09587c7bd7c99406180f90007`), since the `Dockerfile`
   asserts amd64 at build. **If ROMD is adopted in A5, the patched Renode must also be built
   natively on ARM64** — that is real work. Run the full cross-architecture qualification set
   (`DISTRIBUTED_PROOF.md:385-389`) before any proof work.
3. **Re-fit shard cost model.** `tests/distributed/generate_shards.py:37-44` (`_cost()`) and
   its 1800 s target at `:125,305` use phase rates that A/D will invalidate. Re-measure the
   upload/swap ratio or the greedy assignment will mis-balance.

Honest expectation: a 4-core x86 plus a Pi 5 add roughly 0.3–0.5 c/s against a 16-core main
host — precisely the scenario-C gap in `DISTRIBUTED_PROOF.md:456`. **Necessary for 24 h only
if A+B+C fall short.** The Pi is the single largest unqualified risk in the system; if the
main host alone clears 1.777 c/s, skip it.

---

## Does this reach 24 h?

| After | Main-host rate | Full matrix |
| --- | ---: | ---: |
| Today (reference path) | 0.128 c/s | 13.9 days |
| A (promote persistent + native RAM + ROMD) | 1.254–1.376 c/s | 31–34 h |
| A + B (poll granularity, restore amortization) | ~1.5–1.6 c/s | ~27–28 h |
| A + B + C (work queue, re-tuned concurrency) | ~1.7–1.8 c/s | **~24 h** |
| \+ spare x86 (F1) | ~2.0–2.1 c/s | **~20 h** |
| \+ D1 if the baud hypothesis holds | materially better | — |

**24 h is reachable without touching the proof contract**, and probably without the Pi.
A is most of it; B and C are what close the gap.

---

## Explicitly out of scope (contract is fixed)

Recorded so they are not rediscovered mid-implementation:

- Sampling the 10 symmetric ~2,053-op swap cycles — forbidden by `tests/verify_state.py:266`.
- Deduping repetitions 2–5 — forbidden by `tests/finalize_proof.py:52` and deliberately by
  `DISTRIBUTED_PROOF.md:214-219`.
- Dropping the two stability reboots at `controller/ota_controller.py:471-475`. They are
  0.479 s of a 3.697 s warm case (~13%) and are a bare `for _ in range(2)` not traceable to
  any contract line — but they set the `boots` column value of 5 in every matrix row, so
  cutting them changes recorded evidence. **Worth a separate decision; not taken here.**
- Replacing the emulated NVMC write path, one-to-zero programming
  (`renode/FaultInjectingFlash.cs:371-377`), or `machine.RequestReset()` with a faster model.
  That is the model under test.

---

## Verification

Nothing ships without the existing gates passing unchanged.

1. **Differential equivalence** (A6): promoted executor vs fresh-process references on cuts
   1, 9000, 10166, 15355, 20000, 30695, 30708, 30709 — all five compared hash columns
   identical.
2. **Trace invariance** — gate for every D/E change:
   ```bash
   python3 controller/ota_controller.py trace --output-dir /tmp/trace-check
   grep -c '^op=' /tmp/trace-check/flash-operations.log   # must be 30709
   sha256sum /tmp/trace-check/flash-operations.log
   ```
   Expected `clean_trace_sha256`
   `72f0ce2f7c649192090c8ed8ccbe68cbec8b6af9de0c2ddcb3e080f74030e21e`
   (`artifacts/cutpoints/standalone/clean-trace/matrix-inputs.json`).
   `tests/run_matrix.sh:76-80` enforces this automatically on resume.
3. **Unit tests:** `python3 -m unittest tests.test_distributed_proof tests.test_ota_controller
   tests.test_native_power_loss_ram` plus `python3 tests/verify_state.py self-test`.
4. **Bounded end-to-end:** `MATRIX_BATCH_LIMIT=4 make matrix`, then
   `MATRIX_BATCH_LIMIT=4 make determinism` — both must exit 75 with contiguous passing
   partial matrices, matching `PROOF.md:110-115`.
5. **Leak watch** when raising worker lifetime (A4): `process_metrics.fd_count`, `rss_kib`,
   and `threads` must be flat across 96 branches.
6. **Rate re-measure** after each workstream, appended to `PROOF.md`. Measurements only —
   `PROOF.md:146-147` explicitly forbids substituting estimates for measured totals.
7. **Full run** only once the projected rate exceeds 1.777 c/s with margin.

---

## Sequencing

```text
Step 0   pin the real baseline                                ~1 h,  blocking
A        promote persistent worker + native RAM + ROMD         the main build,  ~10x
A4/A5    worker lifetime sweep; ROMD build decision            inside A, biggest deltas
B        poll granularity + CompareOrdinal investigation       ~1 day,  15-25%
C        work queue + parallel repetitions + re-benchmark      ~1 day,  10-25%
---- re-measure; if >= 1.777 c/s, stop and run the proof ----
D        baud / MTU / quantum experiments                      only if short
E        swap-phase checkpoint density                         only if short
F        qualify spare x86, then Pi                            only if short
```

Do not start D–F before re-measuring after A+B+C. On the projection above they are not
needed, and F in particular carries the ARM64 qualification risk for a ~0.3–0.5 c/s return.
