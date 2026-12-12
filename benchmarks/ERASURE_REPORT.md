# NOVA Benchmark — Zero-Cost Capability & Effect Erasure

> **Scope & honesty note (Constitution Article XII):** These numbers measure
> NOVA v0.2's **first-order native C backend** (`Int`, `Bool`, `String`, `struct`,
> `while`, `let mut`, `Runtime`, `Clock`, lowered to C99 and compiled with `clang -O2`)
> against equivalent handwritten C99 (`clang -O2`) and NOVA's reference tree-walking
> interpreter. Constructs outside the first-order subset (closures, enums, `match`,
> generics, traits, `List`, `for`) still execute on the reference interpreter
> ([known-issues.md](../docs/known-issues.md) C1).

## Headline Findings

- **Static enforcement before codegen:** Omitting `! {Clock}` on a capability-using function (`benchmarks/erasure/workloads/negative_control_launder.nova`) is rejected statically with **`E0201`** — zero runtime checks needed.
- **Capability & effect erasure overhead:** Across 4 compute-heavy workloads, capability-tracked NOVA (`! {Clock}`) matched handwritten C99 (`clang -O2`) at **0.98x** (within normal LLVM `-O2` code-layout variance), with a mean delta of **+0.48%** vs. pure NOVA (`! {}`).
- **Native C backend vs. reference interpreter:** On identical capability-tracked `.nova` files, compiling via `nova build` ran **49x–320x faster** than pure in-process interpreter evaluation.

## Tier A — Zero-Cost Capability & Effect Erasure (Native Binary vs. Handwritten C99)

Every workload verifies its exact expected integer result and uses an opaque runtime zero from `Clock::now()` / `clock_gettime()` so `clang -O2` cannot constant-fold the computation. Median of 7 runs after 1 warmup.

| Workload | Scale | Handwritten C99 (`-O2`) | NOVA Pure (`! {}`) | NOVA Capability (`! {Clock}`) | Cap vs. Pure | NOVA Cap / C99 |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Recursive Fibonacci** | fib(38) — 126.5M calls | 115.38 ms | 115.10 ms | 115.43 ms | +0.29% | 1.00x |
| **Prime Counter (Trial Div)** | N = 1,000,000 (78,498 primes) | 90.20 ms | 80.09 ms | 79.92 ms | -0.21% | 0.89x |
| **Collatz Stopping-Time Sum** | N = 800,000 (103.3M steps) | 151.40 ms | 151.02 ms | 151.72 ms | +0.46% | 1.00x |
| **Value-Struct Simulation** | 50,000,000 4-field Body steps | 123.04 ms | 122.94 ms | 124.62 ms | +1.37% | 1.01x |

## Tier B — Reference Interpreter vs. Native C Backend (Identical `.nova` Source)

Same capability-tracked `.nova` file executed via (1) `nova run` CLI, (2) pure in-process interpreter evaluation (excluding Python boot & parsing), and (3) `nova build` native binary.

| Workload | Scale | `nova run` (CLI) | Interpreter Eval Only | `nova build` Native | Speedup (vs. Eval) | Binary Size |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Recursive Fibonacci (cap)** | fib(23) | 576.02 ms | 369.24 ms | 3.42 ms | **108x** | 33,544 B |
| **Prime Counter (cap)** | N = 4,000 | 327.43 ms | 165.64 ms | 3.39 ms | **49x** | 33,512 B |
| **Collatz Sum (cap)** | N = 4,000 | 1398.03 ms | 1217.80 ms | 3.80 ms | **320x** | 33,512 B |
| **Struct Simulation (cap)** | 50,000 steps | 770.67 ms | 597.41 ms | 4.35 ms | **137x** | 33,512 B |

## Negative Control — Proof That Erasure Is Not Unchecked

Running `./nova check benchmarks/erasure/workloads/negative_control_launder.nova` rejects the exact same `fib_cap` algorithm when `! {Clock}` is omitted:

```text
error[E0201]: function declares no effects but performs {Clock}
 --> benchmarks/erasure/workloads/negative_control_launder.nova:5:4
  |
5 | fn fib_hidden_effect(n: Int, c: Clock) -> Int {
  |    ^^^^^^^^^^^^^^^^^ declared row is {}
 --> benchmarks/erasure/workloads/negative_control_launder.nova:5:30
  |
5 | fn fib_hidden_effect(n: Int, c: Clock) -> Int {
  |                              -------- capability enters here
  = note: inferred row is {Clock}, declared row is {}
```

## Environment & Reproduction

- **CPU / Arch:** Apple M5 (arm64)
- **OS:** macOS-27.2.1-arm64-arm-64bit
- **Compiler:** Apple clang version 21.0.0 (clang-2100.0.123.102)
- **Python:** 3.11.15
- **Git commit:** `0ca4ab5`

```bash
python3 benchmarks/erasure_bench.py
```
