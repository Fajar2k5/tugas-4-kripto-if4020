"""
Accuracy test: 5 sequential transaction series per CKKS profile.

Every balance change is decrypted on the client and compared with an exact
Decimal reference. Raw rows go to tests/results/accuracy_raw.csv and a summary
to tests/results/accuracy_summary.md.

Usage: uv run python tests/run_accuracy.py [--profiles compact standard] [--server-url URL]
"""

from __future__ import annotations

import argparse
import csv
import tempfile
from contextlib import nullcontext
from decimal import Decimal
from pathlib import Path

from support import ROOT_DIR, environment_info, server_process

from client.config import load_settings
from client.service import ShopClient

RESULTS_DIR = ROOT_DIR / "tests" / "results"

# ("topup", amount) or ("transact", product_id, quantity, discount_code_id)
SERIES: list[list[tuple]] = [
    [
        ("topup", "100000"),
        ("transact", "kopi-gayo-250g", 2, "COMBO10-500"),
        ("transact", "teh-melati-100g", 1, None),
        ("topup", "2500.75"),
        ("transact", "gula-aren-500g", 2, "HEMAT5K"),
    ],
    [
        ("topup", "50000.50"),
        ("transact", "cokelat-bubuk-200g", 1, "PROMO10"),
        ("transact", "keripik-singkong-150g", 3, None),
        ("transact", "kopi-gayo-250g", 1, "PROMO10"),
        ("topup", "0.25"),
    ],
    [
        ("topup", "150000"),
        ("transact", "gula-aren-500g", 4, "COMBO10-500"),
        ("transact", "teh-melati-100g", 5, "PROMO10"),
        ("transact", "keripik-singkong-150g", 2, "HEMAT5K"),
        ("topup", "1234.56"),
        ("transact", "cokelat-bubuk-200g", 2, None),
    ],
    [
        ("topup", "75000"),
        ("transact", "kopi-gayo-250g", 3, "HEMAT5K"),
        ("transact", "teh-melati-100g", 2, None),
        ("transact", "gula-aren-500g", 1, "PROMO10"),
        ("topup", "999.99"),
    ],
    [
        ("transact", "cokelat-bubuk-200g", 3, "COMBO10-500"),
        ("transact", "keripik-singkong-150g", 1, None),
        ("topup", "20000"),
        ("transact", "kopi-gayo-250g", 4, "PROMO10"),
        ("transact", "teh-melati-100g", 1, "HEMAT5K"),
        ("topup", "100000"),
    ],
]

FIELDS = ["profile", "series", "step", "operation", "detail", "quantity", "reference", "decrypted", "e_abs", "e_rel"]


def error_row(
    profile: str, series: int, step: int, op: str, detail: str, quantity: str, y: Decimal, y_hat: float
) -> dict:
    measured = Decimal(repr(y_hat))
    e_abs = abs(measured - y)
    return {
        "profile": profile,
        "series": series,
        "step": step,
        "operation": op,
        "detail": detail,
        "quantity": quantity,
        "reference": str(y),
        "decrypted": repr(y_hat),
        "e_abs": f"{float(e_abs):.6E}",
        "e_rel": f"{float(e_abs / abs(y)):.6E}" if y != 0 else "undefined",
    }


def run_profile(profile: str, server_url: str | None) -> list[dict]:
    rows: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        server = nullcontext(server_url) if server_url else server_process(Path(tmp) / "shop.db")
        with server as url:
            shop = ShopClient(load_settings(data_dir=Path(tmp) / "client", server_url=url))
            user = f"accuracy-{profile}"
            created = shop.create_account(user, profile)
            balance = Decimal(0)
            rows.append(error_row(profile, 0, 0, "activate", "Enc(0)", "balance", balance, created["balance"]["raw"]))

            step = 0
            for series_no, series in enumerate(SERIES, start=1):
                for op in series:
                    step += 1
                    if op[0] == "topup":
                        amount = Decimal(op[1])
                        result = shop.topup(user, op[1])
                        balance += amount
                        rows.append(
                            error_row(
                                profile, series_no, step, "topup", op[1], "balance", balance, result["balance"]["raw"]
                            )
                        )
                        continue
                    _, product_id, qty, discount = op
                    bill = shop.settings.reference_bill(product_id, qty, discount)
                    result = shop.transact(user, product_id, qty, discount)
                    balance -= bill
                    detail = f"{product_id} x{qty} {discount or 'no-discount'}"
                    rows.append(
                        error_row(profile, series_no, step, "transact", detail, "bill", bill, result["bill"]["raw"])
                    )
                    rows.append(
                        error_row(
                            profile, series_no, step, "transact", detail, "balance", balance, result["balance"]["raw"]
                        )
                    )

            final = shop.check_balance(user)
            rows.append(
                error_row(
                    profile,
                    len(SERIES),
                    step + 1,
                    "check_balance",
                    "final",
                    "balance",
                    balance,
                    final["balance"]["raw"],
                )
            )
            shop.close()
    return rows


def summarize(rows: list[dict], env: dict[str, str]) -> str:
    lines = [
        "# Accuracy Summary",
        "",
        "Reference values use Python `Decimal`; errors are computed on the raw decrypted value before any rounding.",
        "",
        "Environment: " + ", ".join(f"{k}={v}" for k, v in env.items()),
        "",
        "| Profile | Series | Operations | Compared values | max e_abs | mean e_abs | max e_rel |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for profile in dict.fromkeys(r["profile"] for r in rows):
        for series in range(1, len(SERIES) + 1):
            subset = [
                r
                for r in rows
                if r["profile"] == profile and r["series"] == series and r["operation"] != "check_balance"
            ]
            abs_errors = [Decimal(r["e_abs"]) for r in subset]
            rel_errors = [Decimal(r["e_rel"]) for r in subset if r["e_rel"] != "undefined"]
            lines.append(
                f"| {profile} | {series} | {len(SERIES[series - 1])} | {len(subset)} | {float(max(abs_errors)):.3E} | "
                f"{float(sum(abs_errors) / len(abs_errors)):.3E} | {float(max(rel_errors)):.3E} |"
            )
        all_rows = [r for r in rows if r["profile"] == profile]
        abs_all = [Decimal(r["e_abs"]) for r in all_rows]
        rel_all = [Decimal(r["e_rel"]) for r in all_rows if r["e_rel"] != "undefined"]
        total_ops = sum(len(s) for s in SERIES)
        lines.append(
            f"| **{profile} (all)** | - | {total_ops} | {len(all_rows)} | **{float(max(abs_all)):.3E}** | "
            f"{float(sum(abs_all) / len(abs_all)):.3E} | **{float(max(rel_all)):.3E}** |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profiles", nargs="+", default=["compact", "standard"])
    parser.add_argument("--server-url", help="Use a running server instead of starting one.")
    args = parser.parse_args()

    rows: list[dict] = []
    for profile in args.profiles:
        print(f"[accuracy] profile={profile}")
        rows.extend(run_profile(profile, args.server_url))

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    with (RESULTS_DIR / "accuracy_raw.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    summary = summarize(rows, environment_info())
    (RESULTS_DIR / "accuracy_summary.md").write_text(summary, encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
