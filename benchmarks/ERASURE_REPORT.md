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
- **Capability & effect erasure overhead:** Across 4 compute-heavy workloads, capability-tracked NOVA (`! {Clock}`) averaged **0.99x** handwritten C99 (`clang -O2`), with a mean delta of **-3.52%** vs. pure NOVA (`! {}`).
- **Native C backend vs. reference interpreter:** On identical capability-tracked `.nova` files, compiling via `nova build` ran **38x–274x faster** than pure in-process interpreter evaluation.

## Tier A — Zero-Cost Capability & Effect Erasure (Native Binary vs. Handwritten C99)

Every workload verifies its exact expected integer result and uses an opaque runtime zero from `Clock::now()` / `clock_gettime()` so `clang -O2` cannot constant-fold the computation. Median of 7 runs after 1 warmup.

| Workload | Scale | Handwritten C99 (`-O2`) | NOVA Pure (`! {}`) | NOVA Capability (`! {Clock}`) | Cap vs. Pure | NOVA Cap / C99 |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Recursive Fibonacci** | fib(38) — 126.5M calls | 115.84 ms | 138.33 ms | 113.96 ms | -17.62% | 0.98x |
| **Prime Counter (Trial Div)** | N = 1,000,000 (78,498 primes) | 89.68 ms | 81.40 ms | 81.55 ms | +0.18% | 0.91x |
| **Collatz Stopping-Time Sum** | N = 800,000 (103.3M steps) | 150.76 ms | 154.42 ms | 157.97 ms | +2.30% | 1.05x |
| **Value-Struct Simulation** | 50,000,000 4-field Body steps | 124.79 ms | 125.40 ms | 126.73 ms | +1.06% | 1.02x |

## Tier B — Reference Interpreter vs. Native C Backend (Identical `.nova` Source)

Same capability-tracked `.nova` file executed via (1) `nova run` CLI, (2) pure in-process interpreter evaluation (excluding Python boot & parsing), and (3) `nova build` native binary.

| Workload | Scale | `nova run` (CLI) | Interpreter Eval Only | `nova build` Native | Speedup (vs. Eval) | Binary Size |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Recursive Fibonacci (cap)** | fib(23) | 670.71 ms | 391.69 ms | 7.05 ms | **56x** | 33,544 B |
| **Prime Counter (cap)** | N = 4,000 | 318.76 ms | 167.09 ms | 4.42 ms | **38x** | 33,512 B |
| **Collatz Sum (cap)** | N = 4,000 | 1403.60 ms | 1216.12 ms | 4.44 ms | **274x** | 33,512 B |
| **Struct Simulation (cap)** | 50,000 steps | 760.66 ms | 606.20 ms | 4.48 ms | **135x** | 33,512 B |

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
- **Git commit:** `0622cb0` (`dirty=False`)
- **Input hashes:** `codegen_c.py=3a110064c66b167b`, `workloads=3c49c29cff20f00f`

```bash
python3 benchmarks/erasure_bench.py
```
