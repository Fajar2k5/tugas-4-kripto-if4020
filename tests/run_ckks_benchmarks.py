"""Reproduce U07/U09, microbenchmarks, sizes and SIMD comparisons on both profiles.

Usage: uv run python tests/run_ckks_benchmarks.py
Only measurements are saved: no secret/public key material or ciphertext contents.
"""

import argparse
import csv
import json
import tempfile
import time
from pathlib import Path

from support import ROOT_DIR, environment_info, median, percentile_nearest_rank, server_process
from ckks_probes import depth_probe, wrong_relin_probe
from run_bench_e2e import SIMD_ITEMS, SIMD_QUANTITIES

import tenseal as ts

from client.config import load_settings
from client.crypto import ClientCrypto
from client.service import ShopClient
from client.simd import encrypt_batch, decrypt_batch
from server.ckks import evaluate_simd, evaluate_topup, evaluate_transact, load_public_context
from server.config import load_config
from shared.serialization import decode_b64, encode_b64


def measure(fn, warmup, iterations):
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(iterations):
        start = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - start) / 1e9)
    return samples


def run_profile(name, warmup, iterations):
    settings = load_settings()
    profile = load_config().profiles[name]
    crypto, public = ClientCrypto.generate(settings.profiles[name])
    ctx = load_public_context(encode_b64(public), profile, verify_capabilities=True)
    balance, quantity = crypto.encrypt_b64(100000), crypto.encrypt_b64(2)
    amount = crypto.encrypt_b64(1000.25)

    def transact():
        return evaluate_transact(ctx, balance, quantity, unit_price=12500, percent=0.1, fixed_amount=500)

    bill, updated = transact()
    operations = {
        "keygen_export_load": lambda: ClientCrypto.generate(settings.profiles[name]),
        "client_encode_encrypt": lambda: crypto.encrypt(2),
        "client_decrypt_decode": lambda: crypto.decrypt(decode_b64(bill)),
        "server_topup": lambda: evaluate_topup(ctx, balance, amount),
        "server_transact": transact,
    }
    timings, sizes, correctness = {}, [], []

    def size_row(label, blobs):
        binary = sum(len(blob) for blob in blobs)
        base64_size = sum(len(encode_b64(blob).encode("ascii")) for blob in blobs)
        sizes.append([name, label, binary, base64_size, binary / 1024, base64_size / 1024])

    for label, blob in {**crypto.bundle.as_files(), "public_context": public,
                        "balance_fresh": decode_b64(balance), "balance_updated": decode_b64(updated),
                        "quantity": decode_b64(quantity), "bill": decode_b64(bill),
                        "metadata": crypto.encrypt([1, 2, 3])}.items():
        size_row(label, [blob])

    for count in (2, 8):
        quantities = SIMD_QUANTITIES[:count]
        items = SIMD_ITEMS[:count]
        triples = []
        references = []
        for item, q in zip(items, quantities, strict=True):
            product = settings.products[item["product_id"]]
            discount = settings.discounts.get(item["discount_code_id"])
            triples.append((float(product.unit_price), float(discount.percent) if discount else 0,
                            float(discount.fixed_amount) if discount else 0))
            references.append(float(settings.reference_bill(item["product_id"], q, item["discount_code_id"])))
        batch = encrypt_batch(crypto, quantities)
        singles = [crypto.encrypt_b64(q) for q in quantities]

        def packed_eval(batch=batch, triples=triples):
            return evaluate_simd(ctx, profile, batch.quantities, triples)[0]

        def scalar_eval(singles=singles, triples=triples):
            # Same quote operation, same inputs: one bill per call, no extra balance subtraction.
            return [evaluate_simd(ctx, profile, q, [item])[0] for q, item in zip(singles, triples, strict=True)]

        packed = packed_eval()
        scalar = scalar_eval()
        actual = decrypt_batch(crypto, packed, batch)
        tolerance = 0.25 if name == "compact" else 0.01
        for slot, (got, expected, single) in enumerate(zip(actual, references, scalar, strict=True)):
            single_value = crypto.decrypt_scalar_b64(single)
            assert abs(got - expected) <= tolerance and abs(got - single_value) <= tolerance
            correctness.append([name, count, slot, expected, got, single_value, abs(got - expected), tolerance])
        assert len(ts.ckks_vector_from(ctx, decode_b64(batch.quantities)).ciphertext()) == 1
        operations[f"simd_{count}_eval"] = packed_eval
        operations[f"scalar_{count}_eval"] = scalar_eval
        size_row(f"simd_{count}_request_ciphertexts", [decode_b64(batch.quantities)])
        size_row(f"scalar_{count}_request_ciphertexts", [decode_b64(x) for x in singles])
        size_row(f"simd_{count}_response_ciphertexts", [decode_b64(packed)])
        size_row(f"scalar_{count}_response_ciphertexts", [decode_b64(x) for x in scalar])

    for operation, fn in operations.items():
        print(f"[{name}] {operation}", flush=True)
        timings[operation] = measure(fn, warmup, iterations)

    # HTTP plus storage lookup and client crypto; neither quote path writes balance/history.
    with tempfile.TemporaryDirectory() as tmp, server_process(Path(tmp) / "store.db") as url:
        shop = ShopClient(load_settings(data_dir=Path(tmp) / "client", server_url=url))
        try:
            shop.create_account("simd-bench", name)
            for count in (2, 8):
                items, quantities = SIMD_ITEMS[:count], SIMD_QUANTITIES[:count]
                for mode in ("simd", "scalar"):
                    def round_trip(mode=mode):
                        if mode == "simd":
                            return shop.simd_quote("simd-bench", items, quantities)
                        return [shop.simd_quote("simd-bench", [item], [q])
                                for item, q in zip(items, quantities, strict=True)]
                    operation = f"{mode}_{count}_e2e"
                    print(f"[{name}] {operation}", flush=True)
                    timings[operation] = measure(round_trip, warmup, iterations)
        finally:
            shop.close()
    return timings, sizes, correctness


def write_csv(path, header, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", nargs="+", choices=["compact", "standard"], default=["compact", "standard"])
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--output", type=Path, default=ROOT_DIR / "tests/results/ckks_benchmarks")
    args = parser.parse_args()
    if args.warmup < 5 or args.iterations < 30:
        parser.error("Require at least 5 warmups and 30 measured iterations.")
    args.output.mkdir(parents=True, exist_ok=True)
    environment = environment_info()
    (args.output / "environment.json").write_text(json.dumps(environment, indent=2), encoding="utf-8")
    diagnostics = {}
    for name in args.profiles:
        diagnostics[name] = {"U07": depth_probe(name), "U09": wrong_relin_probe(name)}
        assert diagnostics[name]["U07"][-1]["status"] in ("rejected", "inaccurate")
        assert diagnostics[name]["U09"]["status"] in ("rejected", "incorrect")
    (args.output / "diagnostics.json").write_text(json.dumps(diagnostics, indent=2), encoding="utf-8")
    all_timings, all_sizes, all_correctness = {}, [], []
    for name in args.profiles:
        timings, sizes, correctness = run_profile(name, args.warmup, args.iterations)
        all_timings[name] = timings
        all_sizes.extend(sizes)
        all_correctness.extend(correctness)
    write_csv(args.output / "micro_raw.csv", ["profile", "operation", "iteration", "seconds"],
              ([name, op, i, value] for name, ops in all_timings.items()
               for op, samples in ops.items() for i, value in enumerate(samples, 1)))
    write_csv(args.output / "artifact_sizes.csv", ["profile", "artifact", "binary_bytes", "base64_bytes", "binary_KiB", "base64_KiB"], all_sizes)
    write_csv(args.output / "simd_correctness.csv", ["profile", "count", "slot", "expected", "actual", "scalar_actual", "absolute_error", "tolerance"], all_correctness)
    lines = ["# Pengukuran CKKS dan SIMD", "", f"Warmup: {args.warmup}; iterasi terukur: {args.iterations}; timer: perf_counter_ns.",
             "P95: nearest-rank, urutkan lalu ambil posisi ceil(0.95*n), indeks mulai 1.", "",
             "Keygen mencakup parameter/sk/pk/rk, ekspor dan pemuatan konteks klien. Encoding/encryption dan decryption/decoding digabung oleh TenSEAL.",
             "Evaluasi mencakup serialisasi/Base64 dan enkripsi konstanta; tanpa HTTP/DB. Mult menggabungkan relin/rescale otomatis.",
             "E2E SIMD/scalar memakai endpoint quote yang sama: termasuk crypto klien, HTTP localhost, dan pembacaan akun/katalog di SQLite; tidak memperbarui saldo.",
             "Ukuran ciphertext perbandingan tidak mencakup envelope JSON/HTTP. Ukuran key adalah berkas konteks TenSEAL, termasuk parameter pembungkus.",
             "Base64 secret.key hanya dihitung panjangnya secara lokal, tidak dikirim atau disimpan.", "",
             "Environment: " + ", ".join(f"{k}={v}" for k, v in environment.items()), "",
             "| Profil | Operasi | Median ms | P95 ms |", "| --- | --- | ---: | ---: |"]
    for name, ops in all_timings.items():
        for op, samples in ops.items():
            lines.append(f"| {name} | {op} | {1000 * median(samples):.3f} | {1000 * percentile_nearest_rank(samples, 0.95):.3f} |")
    lines += ["", "| Profil | Tagihan | Speedup eval scalar/SIMD | Speedup E2E scalar/SIMD |", "| --- | ---: | ---: | ---: |"]
    for name, ops in all_timings.items():
        for count in (2, 8):
            ratios = [median(ops[f"scalar_{count}_{scope}"]) / median(ops[f"simd_{count}_{scope}"]) for scope in ("eval", "e2e")]
            lines.append(f"| {name} | {count} | {ratios[0]:.2f} | {ratios[1]:.2f} |")
    (args.output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved results to {args.output}", flush=True)


if __name__ == "__main__":
    main()
