"""
End-to-end latency: client encryption -> HTTP -> server evaluation + SQLite -> client decryption.

Each operation runs 5 warm-up iterations followed by 30 measured iterations using
time.perf_counter (monotonic). The server runs as a separate uvicorn process.
Raw samples go to tests/results/e2e_raw.csv and a summary to tests/results/e2e_summary.md.

Usage: uv run python tests/run_bench_e2e.py [--profiles compact standard] [--warmup 5] [--iterations 30]
"""

from __future__ import annotations

import argparse
import csv
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from support import ROOT_DIR, environment_info, median, percentile_nearest_rank, server_process

from client.config import load_settings
from client.service import ShopClient

RESULTS_DIR = ROOT_DIR / "tests" / "results"
TOPUP_AMOUNT = "1000"
TRANSACT = ("teh-melati-100g", 1, None)
SIMD_ITEMS = [
    {"product_id": "kopi-gayo-250g", "discount_code_id": "COMBO10-500"},
    {"product_id": "teh-melati-100g", "discount_code_id": None},
    {"product_id": "gula-aren-500g", "discount_code_id": "HEMAT5K"},
    {"product_id": "cokelat-bubuk-200g", "discount_code_id": "PROMO10"},
    {"product_id": "keripik-singkong-150g", "discount_code_id": None},
    {"product_id": "kopi-gayo-250g", "discount_code_id": None},
    {"product_id": "teh-melati-100g", "discount_code_id": "PROMO10"},
    {"product_id": "gula-aren-500g", "discount_code_id": "COMBO10-500"},
]
SIMD_QUANTITIES = [2, 1, 3, 1, 4, 1, 2, 2]


def simd_round_trip(shop: ShopClient, user: str, size: int) -> Callable[[], None]:
    crypto = shop.session(user)
    items, quantities = SIMD_ITEMS[:size], SIMD_QUANTITIES[:size]

    def run() -> None:
        response = shop.api.simd_quote(user, items, crypto.encrypt_b64(quantities))
        crypto.decrypt_b64(response["bill"])

    return run


def measure(fn: Callable[[], object], warmup: int, iterations: int) -> list[float]:
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(iterations):
        start = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - start)
    return samples


def run_profile(profile: str, warmup: int, iterations: int) -> dict[str, list[float]]:
    with tempfile.TemporaryDirectory() as tmp, server_process(Path(tmp) / "shop.db") as url:
        shop = ShopClient(load_settings(data_dir=Path(tmp) / "client", server_url=url))
        user = f"bench-{profile}"
        shop.create_account(user, profile)
        product_id, qty, discount = TRANSACT
        operations = {
            "topup": lambda: shop.topup(user, TOPUP_AMOUNT),
            "transact": lambda: shop.transact(user, product_id, qty, discount),
            "simd_quote_2": simd_round_trip(shop, user, 2),
            "simd_quote_8": simd_round_trip(shop, user, 8),
        }
        results = {}
        for name, fn in operations.items():
            print(f"[e2e] profile={profile} op={name}")
            results[name] = measure(fn, warmup, iterations)
        shop.close()
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profiles", nargs="+", default=["compact", "standard"])
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--iterations", type=int, default=30)
    args = parser.parse_args()

    all_results = {profile: run_profile(profile, args.warmup, args.iterations) for profile in args.profiles}

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    with (RESULTS_DIR / "e2e_raw.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["profile", "operation", "iteration", "seconds"])
        for profile, ops in all_results.items():
            for op, samples in ops.items():
                writer.writerows([profile, op, i, f"{s:.9f}"] for i, s in enumerate(samples, start=1))

    env = environment_info()
    lines = [
        "# End-to-End Latency Summary",
        "",
        f"Warm-up {args.warmup}, measured {args.iterations} iterations, timer `time.perf_counter`.",
        "Scope: client encode + encrypt, JSON/Base64 over HTTP (localhost), server evaluation + SQLite write, "
        "client decrypt + decode.",
        "P95 uses the nearest-rank method: the value at position ceil(0.95 n) of the sorted samples (1-based).",
        "",
        "Environment: " + ", ".join(f"{k}={v}" for k, v in env.items()),
        "",
        "| Profile | Operation | Median (ms) | P95 (ms) | Min (ms) | Max (ms) |",
        "| :--- | :--- | ---: | ---: | ---: | ---: |",
    ]
    for profile, ops in all_results.items():
        for op, samples in ops.items():
            ms = [s * 1000 for s in samples]
            p95 = percentile_nearest_rank(ms, 0.95)
            lines.append(f"| {profile} | {op} | {median(ms):.2f} | {p95:.2f} | {min(ms):.2f} | {max(ms):.2f} |")
    summary = "\n".join(lines) + "\n"
    (RESULTS_DIR / "e2e_summary.md").write_text(summary, encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
