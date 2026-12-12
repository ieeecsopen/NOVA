# Benchmarks

## What this measures

```bash
python3 benchmarks/challenge_suite.py          # human-readable
python3 benchmarks/challenge_suite.py --json    # machine-readable
```

`challenge_suite.py` times the operations the toolchain actually performs
today, on the real example programs:

| Measurement | What it covers |
| :--- | :--- |
| `nova check` median | lex + parse + type / effect / capability checking |
| `nova run` median | the above + execution via the reference interpreter |
| `nova build hello.nova` (clean) | + native C codegen + `clang` link |
| `nova build hello.nova` (cached) | SHA-256 cache hit in `.nova_cache/` |

Results are written to `results.json`.

### Zero-Cost Capability & Effect Erasure (`erasure_bench.py`)

```bash
python3 benchmarks/erasure_bench.py            # human-readable + writes report
python3 benchmarks/erasure_bench.py --json     # machine-readable
```

Tests RFC 0001 §9 empirically on NOVA's **first-order native C backend**
(`Int`, `Bool`, `String`, `struct`, `while`, `let mut`, `Runtime`, `Clock`,
compiled via `clang -O2`):

1. **Static authority gate (negative control):** confirms omitting `! {Clock}`
   is statically rejected with `E0201` before any C code is generated.
2. **Tier A (Zero-cost erasure):** compares Pure NOVA (`! {}`) vs.
   Capability-Tracked NOVA (`! {Clock}`) vs. equivalent handwritten C99
   (`clang -O2`) across 4 non-constant-foldable workloads.
3. **Tier B (Interpreter vs. native C backend):** runs the exact same
   capability-tracked `.nova` source via `nova run`, pure in-process
   interpreter evaluation, and `nova build` native binary.

Results are written to `erasure_results.json` and summarized in
[ERASURE_REPORT.md](ERASURE_REPORT.md).

## What this is NOT

**`challenge_suite.py` is a toolchain timing harness, not a general
cross-language benchmark, and any earlier table pitting NOVA against
Rust / Go / C++ on tasks, channels, or higher-order workloads has been
removed.** Outside the first-order C99 comparison in `erasure_bench.py`,
NOVA does not yet have a native code path for closures, enums, generics,
traits, `List`, tasks, channels, or real I/O
([docs/known-issues.md](../docs/known-issues.md) C1, I4). Publishing a
broader cross-language comparison before Milestone 3/4 would be misleading.

`concurrency_bench.py` is a stub. It used to benchmark Python's own
threading primitives and label the numbers "NOVA"; it no longer does
anything. NOVA has no concurrency runtime yet (ROADMAP Milestone 4).

## Methodology

- Wall-clock, `time.perf_counter()`, median of N runs per operation.
- Single machine, no isolation from other load — treat the numbers as
  order-of-magnitude, not precise.
- The interpreter is CPython-bound; these are not the numbers a
  production NOVA implementation would post, and are not claimed to be.
