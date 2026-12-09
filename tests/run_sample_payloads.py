"""
Capture example JSON exchanged with the server for each service (Base64 truncated for readability),
showing that balances, amounts, quantities, and bills only travel as ciphertext.

Usage: uv run python tests/run_sample_payloads.py [--profile compact]
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from support import ROOT_DIR, server_process

from client.config import load_settings
from client.service import ShopClient

RESULTS_DIR = ROOT_DIR / "tests" / "results"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", default="compact")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp, server_process(Path(tmp) / "shop.db") as url:
        shop = ShopClient(load_settings(data_dir=Path(tmp) / "client", server_url=url))
        user = "sample-user"
        steps = {
            "Activate (POST /activate)": shop.create_account(user, args.profile),
            "Topup (POST /topup) amount=100000": shop.topup(user, "100000"),
            "Transact (POST /transact) kopi-gayo-250g x2 COMBO10-500": shop.transact(
                user, "kopi-gayo-250g", 2, "COMBO10-500"
            ),
            "CheckBalance (GET /check-balance)": shop.check_balance(user),
            "GetTransact (GET /get-transact)": shop.history(user),
        }
        shop.close()

    samples = {}
    for name, result in steps.items():
        decrypted = {k: result[k] for k in ("balance", "bill", "negative") if k in result}
        if "transactions" in result:
            decrypted["transactions"] = [
                {"transaction_id": t["transaction_id"], "bill": t["bill"], "metadata": t["metadata"]}
                for t in result["transactions"]
            ]
        samples[name] = {**result["exchange"], "decrypted_on_client": decrypted}

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / "sample_payloads.json"
    out.write_text(json.dumps(samples, indent=2), encoding="utf-8")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
