#!/usr/bin/env python3
"""NOVA Zero-Cost Capability & Effect Erasure Benchmark Suite.

Tests RFC 0001 §9 empirically on NOVA's native C backend (supported first-order
subset) against equivalent handwritten C99 (both compiled with `clang -O2`) and
against NOVA's reference tree-walking interpreter.

Three verified measurements:
  1. Static Authority Gate (Negative Control):
     Confirms omitting `! {Clock}` on a capability-using function is rejected
     statically with E0201 before any C code is generated.
  2. Tier A — Zero-Cost Capability & Effect Erasure (Native C backend):
     Compares Pure NOVA (`! {}`) vs. Capability-Tracked NOVA (`! {Clock}`,
     threading an explicit `Clock` token through every hot call) vs. equivalent
     handwritten C99 across 4 non-constant-foldable workloads.
  3. Tier B — Reference Interpreter vs. Native C Backend:
     Runs the exact same capability-tracked `.nova` files on the reference
     interpreter (both end-to-end `nova run` and pure in-process eval) vs. the
     native binary emitted by `nova build`.

Honesty note (Constitution Article XII / docs/known-issues.md C1):
  This benchmark measures NOVA's first-order native C subset (`Int`, `Bool`,
  `String`, `struct`, `while`, `let mut`, `Runtime`, `Clock`). Enums, `match`,
  closures, generics, traits, `List`, and `for` still run on the reference
  interpreter (Milestone 3).

Usage:
  python3 benchmarks/erasure_bench.py [--repeats 7] [--json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time

REPO_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

NOVA = os.path.join(REPO_ROOT, "nova")
WORKLOADS_DIR = os.path.join(REPO_ROOT, "benchmarks", "erasure", "workloads")
RESULTS_JSON = os.path.join(REPO_ROOT, "benchmarks", "erasure_results.json")
REPORT_MD = os.path.join(REPO_ROOT, "benchmarks", "ERASURE_REPORT.md")


TIER_A_WORKLOADS = [
    {
        "id": "fib_recursive",
        "label": "Recursive Fibonacci",
        "scale": "fib(38) — 126.5M calls",
        "pure_nova": "fib_pure.nova",
        "cap_nova": "fib_cap.nova",
        "c_ref": "fib.c",
    },
    {
        "id": "prime_count",
        "label": "Prime Counter (Trial Div)",
        "scale": "N = 1,000,000 (78,498 primes)",
        "pure_nova": "prime_pure.nova",
        "cap_nova": "prime_cap.nova",
        "c_ref": "prime.c",
    },
    {
        "id": "collatz_sum",
        "label": "Collatz Stopping-Time Sum",
        "scale": "N = 800,000 (103.3M steps)",
        "pure_nova": "collatz_pure.nova",
        "cap_nova": "collatz_cap.nova",
        "c_ref": "collatz.c",
    },
    {
        "id": "struct_sim",
        "label": "Value-Struct Simulation",
        "scale": "50,000,000 4-field Body steps",
        "pure_nova": "struct_sim_pure.nova",
        "cap_nova": "struct_sim_cap.nova",
        "c_ref": "struct_sim.c",
    },
]

TIER_B_WORKLOADS = [
    {
        "id": "interp_fib",
        "label": "Recursive Fibonacci (cap)",
        "scale": "fib(23)",
        "nova": "interp_fib.nova",
    },
    {
        "id": "interp_prime",
        "label": "Prime Counter (cap)",
        "scale": "N = 4,000",
        "nova": "interp_prime.nova",
    },
    {
        "id": "interp_collatz",
        "label": "Collatz Sum (cap)",
        "scale": "N = 4,000",
        "nova": "interp_collatz.nova",
    },
    {
        "id": "interp_struct_sim",
        "label": "Struct Simulation (cap)",
        "scale": "50,000 steps",
        "nova": "interp_struct_sim.nova",
    },
]


def _capture_cmd(cmd: list[str]) -> str:
    try:
        res = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
        if res.returncode == 0:
            return res.stdout.strip().splitlines()[0]
    except Exception:
        pass
    return "unknown"


def _git_is_dirty() -> bool | None:
    try:
        res = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        if res.returncode == 0:
            return bool(res.stdout.strip())
    except Exception:
        pass
    return None


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()[:16]


def _workloads_sha256() -> str:
    h = hashlib.sha256()
    for name in sorted(os.listdir(WORKLOADS_DIR)):
        full = os.path.join(WORKLOADS_DIR, name)
        if os.path.isfile(full):
            h.update(name.encode("utf-8"))
            with open(full, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()[:16]


def _environment_info() -> dict:
    cpu = platform.processor() or "unknown"
    if sys.platform == "darwin":
        brand = _capture_cmd(["sysctl", "-n", "machdep.cpu.brand_string"])
        if brand != "unknown":
            cpu = brand
    codegen_path = os.path.join(
        REPO_ROOT, "compiler", "nova_compiler", "codegen_c.py"
    )
    return {
        "os": platform.platform(),
        "arch": platform.machine(),
        "cpu": cpu,
        "python": sys.version.split()[0],
        "clang": _capture_cmd(["clang", "--version"]),
        "git_commit": _capture_cmd(["git", "rev-parse", "--short", "HEAD"]),
        "git_dirty": _git_is_dirty(),
        "source_hashes": {
            "codegen_c_sha256": _file_sha256(codegen_path),
            "workloads_sha256": _workloads_sha256(),
        },
    }


def _time_exec(cmd: list[str], repeats: int, warmup: int = 1) -> dict:
    for _ in range(warmup):
        res = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(
                f"Command failed during warmup: {' '.join(cmd)}\n"
                f"rc={res.returncode}\nstdout={res.stdout}\nstderr={res.stderr}"
            )
    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        res = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if res.returncode != 0:
            raise RuntimeError(
                f"Command failed: {' '.join(cmd)} (rc={res.returncode})"
            )
        samples.append(elapsed_ms)
    return {
        "median_ms": round(statistics.median(samples), 2),
        "min_ms": round(min(samples), 2),
        "max_ms": round(max(samples), 2),
        "stdev_ms": round(statistics.stdev(samples), 2) if len(samples) > 1 else 0.0,
        "samples_ms": [round(s, 2) for s in samples],
    }


def _build_nova_native(nova_path: str, out_bin: str) -> dict:
    t0 = time.perf_counter()
    res = subprocess.run(
        [NOVA, "build", nova_path, "-o", out_bin, "--clean"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    build_ms = (time.perf_counter() - t0) * 1000.0
    combined = res.stdout + "\n" + res.stderr
    if res.returncode != 0:
        raise RuntimeError(f"nova build failed for {nova_path}:\n{combined}")
    if "native binary" not in combined:
        raise RuntimeError(
            f"Expected native C backend for {nova_path}, got:\n{combined}"
        )
    return {
        "build_clean_ms": round(build_ms, 2),
        "binary_bytes": os.path.getsize(out_bin),
        "backend": "native-c",
    }


def _build_c_ref(c_path: str, out_bin: str) -> dict:
    t0 = time.perf_counter()
    res = subprocess.run(
        ["clang", "-O2", c_path, "-o", out_bin],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    build_ms = (time.perf_counter() - t0) * 1000.0
    if res.returncode != 0:
        raise RuntimeError(f"clang failed for {c_path}:\n{res.stderr}")
    return {
        "build_ms": round(build_ms, 2),
        "binary_bytes": os.path.getsize(out_bin),
    }


def run_negative_control() -> dict:
    rel_path = os.path.relpath(
        os.path.join(WORKLOADS_DIR, "negative_control_launder.nova"),
        REPO_ROOT,
    )
    t0 = time.perf_counter()
    res = subprocess.run(
        [NOVA, "check", rel_path],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    check_ms = (time.perf_counter() - t0) * 1000.0
    combined = (res.stdout + "\n" + res.stderr).strip()
    rejected = res.returncode != 0 and "E0201" in combined
    if not rejected:
        raise RuntimeError(
            f"Negative control was NOT rejected with E0201:\n{combined}"
        )
    return {
        "file": rel_path,
        "rejected_statically": True,
        "diagnostic_code": "E0201",
        "check_cli_ms": round(check_ms, 2),
        "diagnostic_excerpt": "\n".join(combined.splitlines()[:10]),
    }


def run_tier_a(build_dir: str, repeats: int) -> list[dict]:
    results = []
    for item in TIER_A_WORKLOADS:
        wid = item["id"]
        pure_path = os.path.join(WORKLOADS_DIR, item["pure_nova"])
        cap_path = os.path.join(WORKLOADS_DIR, item["cap_nova"])
        c_path = os.path.join(WORKLOADS_DIR, item["c_ref"])

        pure_bin = os.path.join(build_dir, f"{wid}_pure")
        cap_bin = os.path.join(build_dir, f"{wid}_cap")
        c_bin = os.path.join(build_dir, f"{wid}_c99")

        pure_build = _build_nova_native(pure_path, pure_bin)
        cap_build = _build_nova_native(cap_path, cap_bin)
        c_build = _build_c_ref(c_path, c_bin)

        pure_run = _time_exec([pure_bin], repeats=repeats)
        cap_run = _time_exec([cap_bin], repeats=repeats)
        c_run = _time_exec([c_bin], repeats=repeats)

        cap_vs_pure_pct = (
            (cap_run["median_ms"] - pure_run["median_ms"])
            / pure_run["median_ms"]
            * 100.0
        )
        cap_vs_c_ratio = cap_run["median_ms"] / c_run["median_ms"]
        pure_vs_c_ratio = pure_run["median_ms"] / c_run["median_ms"]

        results.append({
            "id": wid,
            "label": item["label"],
            "scale": item["scale"],
            "nova_pure": {**pure_build, **pure_run},
            "nova_cap": {**cap_build, **cap_run},
            "handwritten_c99": {**c_build, **c_run},
            "cap_vs_pure_delta_pct": round(cap_vs_pure_pct, 2),
            "cap_vs_c99_ratio": round(cap_vs_c_ratio, 3),
            "pure_vs_c99_ratio": round(pure_vs_c_ratio, 3),
        })
    return results


def _time_interpreter_in_process(nova_path: str, repeats: int) -> dict:
    from verifier.refspec.driver import compile_source
    from verifier.refspec.eval import Interpreter

    with open(nova_path, "r", encoding="utf-8") as fh:
        source = fh.read()

    t_check0 = time.perf_counter()
    unit = compile_source(source, name=nova_path, with_prelude=True)
    check_in_proc_ms = (time.perf_counter() - t_check0) * 1000.0

    # Warmup
    val = Interpreter(unit.result).run_main()
    if val != 0:
        raise RuntimeError(f"In-process interpreter returned {val} for {nova_path}")

    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        val = Interpreter(unit.result).run_main()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if val != 0:
            raise RuntimeError(f"In-process interpreter returned {val} for {nova_path}")
        samples.append(elapsed_ms)

    return {
        "check_in_process_ms": round(check_in_proc_ms, 2),
        "median_ms": round(statistics.median(samples), 2),
        "min_ms": round(min(samples), 2),
        "samples_ms": [round(s, 2) for s in samples],
    }


def run_tier_b(build_dir: str, repeats_interp: int, repeats_native: int) -> list[dict]:
    results = []
    for item in TIER_B_WORKLOADS:
        wid = item["id"]
        nova_path = os.path.join(WORKLOADS_DIR, item["nova"])
        native_bin = os.path.join(build_dir, f"{wid}_native")

        native_build = _build_nova_native(nova_path, native_bin)
        native_run = _time_exec([native_bin], repeats=repeats_native)
        interp_cli = _time_exec([NOVA, "run", nova_path], repeats=repeats_interp, warmup=1)
        interp_eval = _time_interpreter_in_process(nova_path, repeats=repeats_interp)

        speedup_vs_cli = interp_cli["median_ms"] / native_run["median_ms"]
        speedup_vs_eval = interp_eval["median_ms"] / native_run["median_ms"]

        results.append({
            "id": wid,
            "label": item["label"],
            "scale": item["scale"],
            "file": os.path.relpath(nova_path, REPO_ROOT),
            "native_c": {**native_build, **native_run},
            "interpreter_cli": interp_cli,
            "interpreter_eval_only": interp_eval,
            "speedup_vs_cli_x": round(speedup_vs_cli, 1),
            "speedup_vs_eval_x": round(speedup_vs_eval, 1),
        })
    return results


def render_markdown_report(summary: dict) -> str:
    env = summary["environment"]
    neg = summary["negative_control"]
    tier_a = summary["tier_a_zero_cost_erasure"]
    tier_b = summary["tier_b_interpreter_vs_native"]

    avg_cap_vs_c = statistics.mean(r["cap_vs_c99_ratio"] for r in tier_a)
    avg_delta_pct = statistics.mean(r["cap_vs_pure_delta_pct"] for r in tier_a)
    max_speedup_eval = max(r["speedup_vs_eval_x"] for r in tier_b)
    min_speedup_eval = min(r["speedup_vs_eval_x"] for r in tier_b)

    lines = [
        "# NOVA Benchmark — Zero-Cost Capability & Effect Erasure",
        "",
        "> **Scope & honesty note (Constitution Article XII):** These numbers measure",
        "> NOVA v0.2's **first-order native C backend** (`Int`, `Bool`, `String`, `struct`,",
        "> `while`, `let mut`, `Runtime`, `Clock`, lowered to C99 and compiled with `clang -O2`)",
        "> against equivalent handwritten C99 (`clang -O2`) and NOVA's reference tree-walking",
        "> interpreter. Constructs outside the first-order subset (closures, enums, `match`,",
        "> generics, traits, `List`, `for`) still execute on the reference interpreter",
        "> ([known-issues.md](../docs/known-issues.md) C1).",
        "",
        "## Headline Findings",
        "",
        f"- **Static enforcement before codegen:** Omitting `! {{Clock}}` on a capability-using function (`{neg['file']}`) is rejected statically with **`{neg['diagnostic_code']}`** — zero runtime checks needed.",
        f"- **Capability & effect erasure overhead:** Across 4 compute-heavy workloads, capability-tracked NOVA (`! {{Clock}}`) averaged **{avg_cap_vs_c:.2f}x** handwritten C99 (`clang -O2`), with a mean delta of **{avg_delta_pct:+.2f}%** vs. pure NOVA (`! {{}}`).",
        f"- **Native C backend vs. reference interpreter:** On identical capability-tracked `.nova` files, compiling via `nova build` ran **{min_speedup_eval:.0f}x–{max_speedup_eval:.0f}x faster** than pure in-process interpreter evaluation.",
        "",
        "## Tier A — Zero-Cost Capability & Effect Erasure (Native Binary vs. Handwritten C99)",
        "",
        "Every workload verifies its exact expected integer result and uses an opaque runtime zero from `Clock::now()` / `clock_gettime()` so `clang -O2` cannot constant-fold the computation. Median of "
        f"{summary['config']['tier_a_repeats']} runs after 1 warmup.",
        "",
        "| Workload | Scale | Handwritten C99 (`-O2`) | NOVA Pure (`! {}`) | NOVA Capability (`! {Clock}`) | Cap vs. Pure | NOVA Cap / C99 |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in tier_a:
        lines.append(
            f"| **{r['label']}** | {r['scale']} | "
            f"{r['handwritten_c99']['median_ms']:.2f} ms | "
            f"{r['nova_pure']['median_ms']:.2f} ms | "
            f"{r['nova_cap']['median_ms']:.2f} ms | "
            f"{r['cap_vs_pure_delta_pct']:+.2f}% | "
            f"{r['cap_vs_c99_ratio']:.2f}x |"
        )

    lines += [
        "",
        "## Tier B — Reference Interpreter vs. Native C Backend (Identical `.nova` Source)",
        "",
        "Same capability-tracked `.nova` file executed via (1) `nova run` CLI, (2) pure in-process interpreter evaluation (excluding Python boot & parsing), and (3) `nova build` native binary.",
        "",
        "| Workload | Scale | `nova run` (CLI) | Interpreter Eval Only | `nova build` Native | Speedup (vs. Eval) | Binary Size |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in tier_b:
        lines.append(
            f"| **{r['label']}** | {r['scale']} | "
            f"{r['interpreter_cli']['median_ms']:.2f} ms | "
            f"{r['interpreter_eval_only']['median_ms']:.2f} ms | "
            f"{r['native_c']['median_ms']:.2f} ms | "
            f"**{r['speedup_vs_eval_x']:.0f}x** | "
            f"{r['native_c']['binary_bytes']:,} B |"
        )

    lines += [
        "",
        "## Negative Control — Proof That Erasure Is Not Unchecked",
        "",
        f"Running `./nova check {neg['file']}` rejects the exact same `fib_cap` algorithm when `! {{Clock}}` is omitted:",
        "",
        "```text",
        neg["diagnostic_excerpt"],
        "```",
        "",
        "## Environment & Reproduction",
        "",
        f"- **CPU / Arch:** {env['cpu']} ({env['arch']})",
        f"- **OS:** {env['os']}",
        f"- **Compiler:** {env['clang']}",
        f"- **Python:** {env['python']}",
        f"- **Git commit:** `{env['git_commit']}` (`dirty={env['git_dirty']}`)",
        f"- **Input hashes:** `codegen_c.py={env['source_hashes']['codegen_c_sha256']}`, `workloads={env['source_hashes']['workloads_sha256']}`",
        "",
        "```bash",
        "python3 benchmarks/erasure_bench.py",
        "```",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Run NOVA Zero-Cost Capability & Effect Erasure benchmarks."
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=7,
        help="Timed runs per Tier A native binary (default: 7)",
    )
    parser.add_argument(
        "--interp-repeats",
        type=int,
        default=3,
        help="Timed runs per Tier B interpreter case (default: 3)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print JSON results to stdout instead of formatted tables",
    )
    args = parser.parse_args(argv)

    env = _environment_info()
    if not args.json:
        print("=== NOVA Zero-Cost Capability & Effect Erasure Benchmark ===")
        print(f"CPU: {env['cpu']} ({env['arch']}) | {env['clang']}")
        print(f"Tier A repeats: {args.repeats} (1 warmup) | Tier B interp repeats: {args.interp_repeats}\n")

    neg = run_negative_control()
    with tempfile.TemporaryDirectory(prefix="nova_erasure_") as build_dir:
        tier_a = run_tier_a(build_dir, repeats=args.repeats)
        tier_b = run_tier_b(
            build_dir,
            repeats_interp=args.interp_repeats,
            repeats_native=args.repeats,
        )

    summary = {
        "benchmark": "nova-zero-cost-capability-effect-erasure",
        "environment": env,
        "config": {
            "tier_a_repeats": args.repeats,
            "tier_b_interp_repeats": args.interp_repeats,
            "warmup_runs": 1,
            "opt_level": "-O2",
        },
        "negative_control": neg,
        "tier_a_zero_cost_erasure": tier_a,
        "tier_b_interpreter_vs_native": tier_b,
        "honesty_note": (
            "Measures NOVA v0.2 first-order native C backend (clang -O2) vs "
            "handwritten C99 (clang -O2) and the reference tree-walking "
            "interpreter. Higher-order constructs (closures, enums, generics, "
            "List) remain interpreter-only (docs/known-issues.md C1)."
        ),
    }

    with open(RESULTS_JSON, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
        fh.write("\n")

    report_md = render_markdown_report(summary)
    with open(REPORT_MD, "w", encoding="utf-8") as fh:
        fh.write(report_md)

    if args.json:
        json.dump(summary, sys.stdout, indent=2)
        print()
    else:
        print("[1/3] Static Authority Gate (Negative Control)")
        print(f"  PASS  {neg['file']} rejected statically with {neg['diagnostic_code']} ({neg['check_cli_ms']:.2f} ms CLI)\n")

        print("[2/3] Tier A — Zero-Cost Capability & Effect Erasure (median ms, lower is better)")
        print(f"  {'Workload':<26} {'C99 -O2':>10} {'NOVA Pure':>11} {'NOVA Cap':>11} {'Cap vs Pure':>12} {'Cap / C99':>10}")
        print("  " + "-" * 84)
        for r in tier_a:
            print(
                f"  {r['label']:<26} "
                f"{r['handwritten_c99']['median_ms']:>8.2f}ms "
                f"{r['nova_pure']['median_ms']:>9.2f}ms "
                f"{r['nova_cap']['median_ms']:>9.2f}ms "
                f"{r['cap_vs_pure_delta_pct']:>+11.2f}% "
                f"{r['cap_vs_c99_ratio']:>9.2f}x"
            )
        print()

        print("[3/3] Tier B — Reference Interpreter vs. Native C Backend (same .nova source)")
        print(f"  {'Workload':<26} {'nova run':>10} {'Eval only':>11} {'Native':>10} {'vs Eval':>10} {'Size':>10}")
        print("  " + "-" * 81)
        for r in tier_b:
            print(
                f"  {r['label']:<26} "
                f"{r['interpreter_cli']['median_ms']:>8.2f}ms "
                f"{r['interpreter_eval_only']['median_ms']:>9.2f}ms "
                f"{r['native_c']['median_ms']:>8.2f}ms "
                f"{r['speedup_vs_eval_x']:>9.0f}x "
                f"{r['native_c']['binary_bytes']:>8,} B"
            )
        print()
        print(f"Wrote {os.path.relpath(RESULTS_JSON, REPO_ROOT)} and {os.path.relpath(REPORT_MD, REPO_ROOT)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
