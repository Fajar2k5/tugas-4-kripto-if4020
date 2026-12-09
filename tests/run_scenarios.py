"""
Record input, expected value, and actual decrypted value for scenarios U01, U02, U04, U05, U06
on both CKKS profiles, against a real server process. Output: tests/results/scenarios.md

Usage: uv run python tests/run_scenarios.py [--profiles compact standard]
"""

from __future__ import annotations

import argparse
import tempfile
from decimal import Decimal
from pathlib import Path

from support import ROOT_DIR, server_process

from client.config import load_settings
from client.keystore import read_zip
from client.service import ShopClient

RESULTS_DIR = ROOT_DIR / "tests" / "results"
TOLERANCE = {"compact": Decimal("0.5"), "standard": Decimal("0.01")}


class Recorder:
    def __init__(self, profile: str) -> None:
        self.profile = profile
        self.rows: list[str] = []

    def check(self, scenario: str, step: str, expected: Decimal, actual: float, note: str = "") -> None:
        error = abs(Decimal(repr(actual)) - expected)
        status = "OK" if error <= TOLERANCE[self.profile] else "FAIL"
        cells = [scenario, self.profile, step, expected, repr(actual), f"{float(error):.3E}", status, note]
        self.rows.append("| " + " | ".join(str(c) for c in cells) + " |")

    def flag(self, scenario: str, step: str, expected: str, actual: str, ok: bool) -> None:
        self.rows.append(
            f"| {scenario} | {self.profile} | {step} | {expected} | {actual} | - | {'OK' if ok else 'FAIL'} | |"
        )


def run_profile(profile: str) -> list[str]:
    rec = Recorder(profile)
    with tempfile.TemporaryDirectory() as tmp:
        db, data_dir = Path(tmp) / "shop.db", Path(tmp) / "client"
        user = f"scenario-{profile}"

        with server_process(db) as url:
            shop = ShopClient(load_settings(data_dir=data_dir, server_url=url))
            created = shop.create_account(user, profile)
            rec.check("U01", "Activate Enc(0)", Decimal(0), created["balance"]["raw"])
            rec.check("U01", "CheckBalance", Decimal(0), shop.check_balance(user)["balance"]["raw"])

            balance = Decimal(0)
            for amount in ("100000", "2500.75", "0.5", "12345"):
                balance += Decimal(amount)
                result = shop.topup(user, amount)
                rec.check("U04", f"Topup {amount}", balance, result["balance"]["raw"])

            cases = [
                ("kopi-gayo-250g", 2, "PROMO10", "persentase 10%"),
                ("gula-aren-500g", 3, "HEMAT5K", "potongan tetap 5000"),
                ("kopi-gayo-250g", 2, "COMBO10-500", "kombinasi 10% + 500"),
                ("keripik-singkong-150g", 4, None, "tanpa diskon"),
            ]
            for product_id, qty, discount, note in cases:
                bill = shop.settings.reference_bill(product_id, qty, discount)
                result = shop.transact(user, product_id, qty, discount)
                balance -= bill
                label = f"Transact {product_id} x{qty} {discount or '-'}"
                rec.check("U05", f"{label} (tagihan)", bill, result["bill"]["raw"], note)
                rec.check("U05", f"{label} (saldo)", balance, result["balance"]["raw"])

            history = shop.history(user)["transactions"]
            consistent = all(tx["metadata_consistent"] for tx in history)
            rec.flag(
                "U05", "GetTransact", f"{len(cases)} rekaman, metadata pulih", f"{len(history)} rekaman", consistent
            )

            bill = shop.settings.reference_bill("cokelat-bubuk-200g", 4, None)
            result = shop.transact(user, "cokelat-bubuk-200g", 4, None)
            balance -= bill
            rec.check("U06", "Transact melebihi saldo (saldo)", balance, result["balance"]["raw"])
            rec.flag(
                "U06",
                "Deteksi saldo negatif di klien",
                "negative = true",
                str(result["negative"]).lower(),
                result["negative"],
            )

            bundle = shop.store.export_zip(user)
            shop.close()

        with server_process(db) as url:
            reloaded = ShopClient(load_settings(data_dir=data_dir, server_url=url))
            rec.check(
                "U02", "Restart klien+server, CheckBalance", balance, reloaded.check_balance(user)["balance"]["raw"]
            )
            history = reloaded.history(user)["transactions"]
            rec.flag(
                "U02", "Restart, GetTransact", f"{len(cases) + 1} rekaman", f"{len(history)} rekaman", len(history) == 5
            )

            imported = ShopClient(load_settings(data_dir=Path(tmp) / "device-2", server_url=url))
            meta, files = read_zip(bundle)
            result = imported.import_account(files, meta)
            rec.check("U02", "Impor bundel di direktori baru", balance, result["balance"]["raw"])
            reloaded.close()
            imported.close()
    return rec.rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profiles", nargs="+", default=["compact", "standard"])
    args = parser.parse_args()

    lines = [
        "# Scenario Results (U01, U02, U04, U05, U06)",
        "",
        f"Acceptance: |e_abs| <= {TOLERANCE['compact']} (compact), <= {TOLERANCE['standard']} (standard).",
        "Actual values are raw decryptions before display rounding.",
        "",
        "| ID | Profile | Step | Expected | Actual (decrypted) | e_abs | Status | Note |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | :---: | :--- |",
    ]
    for profile in args.profiles:
        print(f"[scenarios] profile={profile}")
        lines.extend(run_profile(profile))

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / "scenarios.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
