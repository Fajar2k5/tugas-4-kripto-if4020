from __future__ import annotations

import base64
import math
import os
from pathlib import Path

import pytest
import tenseal as ts
from fastapi.testclient import TestClient

os.environ["DB_PATH"] = ":memory:"

from server.config import load_config  # noqa: E402
from server.main import create_app  # noqa: E402

COMPACT_TOLERANCE = 0.25   # scale 2^40 accumulates ~0.02 per bill over 5 tx
STANDARD_TOLERANCE = 0.05  # scale 2^50 precision is ~10^-4


class LocalTestClient:
    """Trusted local CKKS client used only in tests (sk never leaves this helper)."""

    def __init__(self, profile_name: str = "compact") -> None:
        cfg = load_config().profiles[profile_name]
        self.profile = profile_name
        self.slot_count = cfg.slot_count
        self.ctx = ts.context(
            ts.SCHEME_TYPE.CKKS,
            poly_modulus_degree=cfg.poly_modulus_degree,
            coeff_mod_bit_sizes=cfg.coeff_mod_bit_sizes,
        )
        self.ctx.global_scale = cfg.scale
        self.ctx.generate_relin_keys()
        self.ctx.auto_relin = True
        self.ctx.auto_rescale = True
        self.ctx.auto_mod_switch = True

        self.public_context_b64 = base64.b64encode(
            self.ctx.serialize(
                save_public_key=True,
                save_secret_key=False,
                save_galois_keys=False,
                save_relin_keys=True,
            )
        ).decode("ascii")
        self.private_context_b64 = base64.b64encode(
            self.ctx.serialize(save_secret_key=True)
        ).decode("ascii")

    def encrypt(self, values: float | list[float]) -> str:
        vec = [float(values)] if isinstance(values, (int, float)) else [float(v) for v in values]
        ct = ts.ckks_vector(self.ctx, vec)
        return base64.b64encode(ct.serialize()).decode("ascii")

    def decrypt(self, b64: str) -> list[float]:
        ct = ts.ckks_vector_from(self.ctx, base64.b64decode(b64))
        return list(ct.decrypt())

    def decrypt_scalar(self, b64: str) -> float:
        return self.decrypt(b64)[0]

    def activation_body(self, user_id: str, initial_balance: float = 0.0) -> dict:
        return {
            "user_id": user_id,
            "profile": self.profile,
            "public_context": self.public_context_b64,
            "balance": self.encrypt(initial_balance),
        }


def approx_equal(actual: float, expected: float, tol: float) -> bool:
    return math.isfinite(actual) and abs(actual - expected) <= tol


@pytest.fixture(scope="module")
def env(tmp_path_factory: pytest.TempPathFactory):
    db_path = tmp_path_factory.mktemp("ckks_db") / "shop.db"
    app = create_app(db_path=db_path)
    http = TestClient(app)
    alice = LocalTestClient("compact")
    bob = LocalTestClient("compact")
    yield {"app": app, "http": http, "db_path": db_path, "alice": alice, "bob": bob}
    app.state.db.close()


def test_u10_unactivated_account_returns_404(env):
    http, alice = env["http"], env["alice"]
    responses = [
        http.get("/check-balance", params={"user_id": "ghost"}),
        http.post("/topup", json={"user_id": "ghost", "amount": alice.encrypt(10)}),
        http.post(
            "/transact",
            json={
                "user_id": "ghost",
                "product_id": "kopi-gayo-250g",
                "quantity": alice.encrypt(1),
                "metadata": alice.encrypt([1, 1, 0]),
            },
        ),
        http.get("/get-transact", params={"user_id": "ghost"}),
    ]
    for res in responses:
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "ACCOUNT_NOT_FOUND"


def test_activation_rejects_secret_keys_and_invalid_inputs(env):
    http, alice = env["http"], env["alice"]

    # 1. TenSEAL context that accidentally contains secret_key must be rejected.
    private_res = http.post(
        "/activate",
        json={
            **alice.activation_body("leaky-ctx"),
            "public_context": alice.private_context_b64,
        },
    )
    assert private_res.status_code == 400
    assert private_res.json()["error"]["code"] == "SECRET_KEY_FORBIDDEN"

    # 2. Extra JSON field named secret_key must be rejected.
    extra_secret = http.post(
        "/activate",
        json={**alice.activation_body("leaky-field"), "secret_key": "never-allowed"},
    )
    assert extra_secret.status_code == 400
    assert extra_secret.json()["error"]["code"] == "SECRET_KEY_FORBIDDEN"

    # 3. Unknown profile, mismatched profile, bad context, bad balance.
    bad_cases = [
        ({**alice.activation_body("bad-prof"), "profile": "nonexistent"}, "UNSUPPORTED_PROFILE"),
        ({**alice.activation_body("wrong-prof"), "profile": "standard"}, "SCALE_MISMATCH"),
        ({**alice.activation_body("bad-ctx"), "public_context": "aGVsbG8="}, "INVALID_CONTEXT"),
        ({**alice.activation_body("bad-bal"), "balance": "aGVsbG8="}, "INVALID_CIPHERTEXT"),
    ]
    for payload, expected_code in bad_cases:
        res = http.post("/activate", json=payload)
        assert res.status_code == 400, res.text
        assert res.json()["error"]["code"] == expected_code

    for uid in ("leaky-ctx", "leaky-field", "bad-prof", "wrong-prof", "bad-ctx", "bad-bal"):
        assert http.get("/check-balance", params={"user_id": uid}).status_code == 404


def test_u03_account_isolation_and_5_sequential_transactions_compact(env):
    http, alice, bob = env["http"], env["alice"], env["bob"]

    assert http.post("/activate", json=alice.activation_body("alice")).status_code == 201
    assert http.post("/activate", json=bob.activation_body("bob")).status_code == 201

    dup = http.post("/activate", json=alice.activation_body("alice"))
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "ACCOUNT_EXISTS"

    for client, uid in ((alice, "alice"), (bob, "bob")):
        res = http.get("/check-balance", params={"user_id": uid})
        assert res.status_code == 200
        assert approx_equal(client.decrypt_scalar(res.json()["balance"]), 0.0, COMPACT_TOLERANCE)

    # Top-up both accounts independently.
    r_a = http.post("/topup", json={"user_id": "alice", "amount": alice.encrypt(100000)})
    assert r_a.status_code == 200
    assert approx_equal(alice.decrypt_scalar(r_a.json()["balance"]), 100000, COMPACT_TOLERANCE)

    r_b = http.post("/topup", json={"user_id": "bob", "amount": bob.encrypt(50000)})
    assert r_b.status_code == 200
    bob_bal_before = r_b.json()["balance"]
    assert approx_equal(bob.decrypt_scalar(bob_bal_before), 50000, COMPACT_TOLERANCE)

    # Tx 1 (spec example: 12500 * 2 * 0.9 - 500 = 22000 -> balance 78000).
    meta1 = alice.encrypt([1001, 2, 7])
    tx1 = http.post(
        "/transact",
        json={
            "user_id": "alice",
            "product_id": "kopi-gayo-250g",
            "discount_code_id": "COMBO10-500",
            "quantity": alice.encrypt(2),
            "metadata": meta1,
        },
    )
    assert tx1.status_code == 201
    assert approx_equal(alice.decrypt_scalar(tx1.json()["bill"]), 22000, COMPACT_TOLERANCE)
    assert approx_equal(alice.decrypt_scalar(tx1.json()["balance"]), 78000, COMPACT_TOLERANCE)

    # Bob's balance and history are completely isolated.
    assert http.get("/check-balance", params={"user_id": "bob"}).json()["balance"] == bob_bal_before
    assert http.get("/get-transact", params={"user_id": "bob"}).json()["transactions"] == []

    # Cross-key decryption: Bob's secret key must NOT recover Alice's balance (78000).
    try:
        bob_view = bob.decrypt_scalar(tx1.json()["balance"])
    except Exception:
        bob_view = float("nan")
    assert not math.isfinite(bob_view) or abs(bob_view - 78000) > 1000

    # Tx 2 (percentage discount: 8500 * 3 * 0.9 = 22950 -> balance 55050).
    tx2 = http.post(
        "/transact",
        json={
            "user_id": "alice",
            "product_id": "teh-melati-100g",
            "discount_code_id": "PROMO10",
            "quantity": alice.encrypt(3),
            "metadata": alice.encrypt([1002, 3, 1]),
        },
    )
    assert tx2.status_code == 201
    assert approx_equal(alice.decrypt_scalar(tx2.json()["bill"]), 22950, COMPACT_TOLERANCE)
    assert approx_equal(alice.decrypt_scalar(tx2.json()["balance"]), 55050, COMPACT_TOLERANCE)

    # Decimal top-up between transactions (+123.45 -> 55173.45).
    dec_topup = http.post("/topup", json={"user_id": "alice", "amount": alice.encrypt(123.45)})
    assert dec_topup.status_code == 200
    assert approx_equal(alice.decrypt_scalar(dec_topup.json()["balance"]), 55173.45, COMPACT_TOLERANCE)

    # Tx 3, 4, 5: verify repeated transactions do not exhaust balance levels on compact (depth=2).
    remaining_steps = [
        ("gula-aren-500g", "HEMAT5K", 2, 25000, 30173.45),
        ("cokelat-bubuk-200g", None, 1, 22000, 8173.45),
        ("keripik-singkong-150g", None, 1, 7500, 673.45),
    ]
    for idx, (pid, disc, qty, exp_bill, exp_bal) in enumerate(remaining_steps, start=3):
        body = {
            "user_id": "alice",
            "product_id": pid,
            "quantity": alice.encrypt(qty),
            "metadata": alice.encrypt([1000 + idx, qty, 0]),
        }
        if disc:
            body["discount_code_id"] = disc
        tx = http.post("/transact", json=body)
        assert tx.status_code == 201, tx.text
        assert approx_equal(alice.decrypt_scalar(tx.json()["bill"]), exp_bill, COMPACT_TOLERANCE)
        assert approx_equal(alice.decrypt_scalar(tx.json()["balance"]), exp_bal, COMPACT_TOLERANCE)

    history = http.get("/get-transact", params={"user_id": "alice"}).json()["transactions"]
    assert len(history) == 5
    assert history[0]["metadata"] == meta1


def test_second_profile_standard_5_sequential_transactions(env):
    http = env["http"]
    std = LocalTestClient("standard")

    res = http.post("/activate", json=std.activation_body("std-user"))
    assert res.status_code == 201
    assert res.json()["profile"] == "standard"

    assert http.post("/topup", json={"user_id": "std-user", "amount": std.encrypt(200000)}).status_code == 200

    steps = [
        ("kopi-gayo-250g", "COMBO10-500", 2, 22000),
        ("teh-melati-100g", "PROMO10", 3, 22950),
        ("gula-aren-500g", "HEMAT5K", 2, 25000),
        ("cokelat-bubuk-200g", None, 1, 22000),
        ("keripik-singkong-150g", "PROMO10", 4, 27000),
    ]
    expected_balance = 200000.0
    for i, (pid, disc, qty, exp_bill) in enumerate(steps):
        body = {
            "user_id": "std-user",
            "product_id": pid,
            "quantity": std.encrypt(qty),
            "metadata": std.encrypt([2000 + i, qty, i]),
        }
        if disc:
            body["discount_code_id"] = disc
        tx = http.post("/transact", json=body)
        assert tx.status_code == 201, tx.text
        expected_balance -= exp_bill
        assert approx_equal(std.decrypt_scalar(tx.json()["bill"]), exp_bill, STANDARD_TOLERANCE)
        assert approx_equal(std.decrypt_scalar(tx.json()["balance"]), expected_balance, STANDARD_TOLERANCE)

    assert len(http.get("/get-transact", params={"user_id": "std-user"}).json()["transactions"]) == 5

    profiles = http.get("/profiles").json()["profiles"]
    assert sorted(p["name"] for p in profiles) == ["compact", "standard"]
    assert all(p["multiplicative_depth"] >= 2 for p in profiles)


def test_u08_malformed_payloads_return_400_without_mutating_state(env):
    http, alice = env["http"], env["alice"]
    bal_before = http.get("/check-balance", params={"user_id": "alice"}).json()["balance"]
    hist_before = http.get("/get-transact", params={"user_id": "alice"}).json()

    def assert_unchanged(res, status: int, code: str | None = None):
        assert res.status_code == status, res.text
        if code:
            assert res.json()["error"]["code"] == code
        assert http.get("/check-balance", params={"user_id": "alice"}).json()["balance"] == bal_before
        assert http.get("/get-transact", params={"user_id": "alice"}).json() == hist_before

    # Broken JSON, wrong field type, invalid Base64, random bytes, truncated ciphertext.
    assert_unchanged(
        http.post("/topup", content='{"user_id":"alice","amount":', headers={"content-type": "application/json"}),
        400,
        "INVALID_JSON",
    )
    assert_unchanged(http.post("/topup", json={"user_id": 123, "amount": alice.encrypt(10)}), 400, "VALIDATION_ERROR")
    assert_unchanged(http.post("/topup", json={"user_id": "alice", "amount": "!!!bad-b64!!!"}), 400, "INVALID_BASE64")
    assert_unchanged(http.post("/topup", json={"user_id": "alice", "amount": "aGVsbG8="}), 400, "INVALID_CIPHERTEXT")

    valid_ct = alice.encrypt(10)
    assert_unchanged(http.post("/topup", json={"user_id": "alice", "amount": valid_ct[:128]}), 400, "INVALID_CIPHERTEXT")

    # Byte-flipped SEAL header fails deserialization cleanly with 400.
    raw = bytearray(base64.b64decode(valid_ct))
    raw[8] ^= 0xFF
    corrupted_b64 = base64.b64encode(bytes(raw)).decode("ascii")
    assert_unchanged(http.post("/topup", json={"user_id": "alice", "amount": corrupted_b64}), 400, "INVALID_CIPHERTEXT")

    # Ciphertext from another profile context (standard -> compact account).
    other = LocalTestClient("standard")
    res_ctx = http.post("/topup", json={"user_id": "alice", "amount": other.encrypt(10)})
    assert_unchanged(res_ctx, 400)

    # Unknown product, unknown discount, invalid metadata, duplicate transaction_id.
    assert_unchanged(
        http.post(
            "/transact",
            json={
                "user_id": "alice",
                "product_id": "no-such-product",
                "quantity": alice.encrypt(1),
                "metadata": alice.encrypt([1, 1, 0]),
            },
        ),
        400,
        "UNKNOWN_PRODUCT",
    )
    assert_unchanged(
        http.post(
            "/transact",
            json={
                "user_id": "alice",
                "product_id": "kopi-gayo-250g",
                "discount_code_id": "NO-SUCH-CODE",
                "quantity": alice.encrypt(1),
                "metadata": alice.encrypt([1, 1, 0]),
            },
        ),
        400,
        "UNKNOWN_DISCOUNT_CODE",
    )
    existing_tx_id = hist_before["transactions"][0]["transaction_id"]
    assert_unchanged(
        http.post(
            "/transact",
            json={
                "user_id": "alice",
                "transaction_id": existing_tx_id,
                "product_id": "kopi-gayo-250g",
                "quantity": alice.encrypt(1),
                "metadata": alice.encrypt([1, 1, 0]),
            },
        ),
        409,
        "DUPLICATE_TRANSACTION",
    )


def test_u08_structurally_valid_tampered_ciphertext_is_not_authenticated(env):
    """
    Separate U08 test: CKKS provides confidentiality, NOT ciphertext authentication.
    An attacker holding only the public context (no secret key) can homomorphically
    alter a valid ciphertext into another structurally valid ciphertext; format
    validation accepts it (200 OK) and the decrypted balance diverges from 1500.
    """
    http = env["http"]
    victim = LocalTestClient("compact")
    assert http.post("/activate", json=victim.activation_body("tamper")).status_code == 201
    assert http.post("/topup", json={"user_id": "tamper", "amount": victim.encrypt(1000)}).status_code == 200

    # Intercept valid ciphertext Enc_pk(500) and alter it using only public_context.
    pub_ctx = ts.context_from(base64.b64decode(victim.public_context_b64))
    intercepted = ts.ckks_vector_from(pub_ctx, base64.b64decode(victim.encrypt(500)))
    tampered = intercepted + ts.ckks_vector(pub_ctx, [9999.0])
    tampered_b64 = base64.b64encode(tampered.serialize()).decode("ascii")

    res = http.post("/topup", json={"user_id": "tamper", "amount": tampered_b64})
    assert res.status_code == 200
    decrypted = victim.decrypt_scalar(res.json()["balance"])
    assert not approx_equal(decrypted, 1500.0, 1.0)
    assert approx_equal(decrypted, 11499.0, COMPACT_TOLERANCE)


def test_simd_quote_8_slots_padding_and_overflow(env):
    http = env["http"]
    simd = LocalTestClient("compact")
    assert http.post("/activate", json=simd.activation_body("simd-user")).status_code == 201
    bal_before = http.get("/check-balance", params={"user_id": "simd-user"}).json()["balance"]

    items = [
        {"product_id": "kopi-gayo-250g", "discount_code_id": "COMBO10-500"},
        {"product_id": "teh-melati-100g"},
        {"product_id": "gula-aren-500g", "discount_code_id": "HEMAT5K"},
        {"product_id": "cokelat-bubuk-200g", "discount_code_id": "PROMO10"},
        {"product_id": "keripik-singkong-150g"},
        {"product_id": "kopi-gayo-250g"},
        {"product_id": "teh-melati-100g", "discount_code_id": "PROMO10"},
        {"product_id": "gula-aren-500g", "discount_code_id": "COMBO10-500"},
    ]
    quantities = [2, 1, 3, 1, 4, 1, 2, 2] + [0] * 8  # 8 real slots + 8 zero-padded slots
    expected = [
        12500 * 2 * 0.9 - 500,
        8500 * 1,
        15000 * 3 - 5000,
        22000 * 1 * 0.9,
        7500 * 4,
        12500 * 1,
        8500 * 2 * 0.9,
        15000 * 2 * 0.9 - 500,
    ]

    res = http.post(
        "/simd/quote",
        json={"user_id": "simd-user", "items": items, "quantities": simd.encrypt(quantities)},
    )
    assert res.status_code == 200, res.text
    assert res.json()["item_count"] == 8
    assert res.json()["slot_count"] == simd.slot_count

    bills = simd.decrypt(res.json()["bill"])
    for i, exp in enumerate(expected):
        assert approx_equal(bills[i], exp, COMPACT_TOLERANCE), f"slot {i}: got {bills[i]}, exp {exp}"
    for i in range(8, 16):
        assert approx_equal(bills[i], 0.0, COMPACT_TOLERANCE), f"pad slot {i}: got {bills[i]}"

    # Overflow batch (> slot_count) returns 400 BATCH_TOO_LARGE.
    overflow = http.post(
        "/simd/quote",
        json={
            "user_id": "simd-user",
            "items": [{"product_id": "kopi-gayo-250g"}] * (simd.slot_count + 1),
            "quantities": simd.encrypt([1]),
        },
    )
    assert overflow.status_code == 400
    assert overflow.json()["error"]["code"] == "BATCH_TOO_LARGE"

    # SIMD must not modify stored balance.
    assert http.get("/check-balance", params={"user_id": "simd-user"}).json()["balance"] == bal_before


def test_persistent_storage_survives_restart(env):
    http, alice, db_path = env["http"], env["alice"], env["db_path"]
    bal_before = http.get("/check-balance", params={"user_id": "alice"}).json()["balance"]
    hist_before = http.get("/get-transact", params={"user_id": "alice"}).json()

    # Reopen a brand new FastAPI app instance against the same SQLite database file.
    restarted_app = create_app(db_path=Path(db_path))
    try:
        restarted_http = TestClient(restarted_app)
        bal_after = restarted_http.get("/check-balance", params={"user_id": "alice"})
        assert bal_after.status_code == 200
        assert bal_after.json()["balance"] == bal_before
        assert approx_equal(alice.decrypt_scalar(bal_after.json()["balance"]), 673.45, COMPACT_TOLERANCE)

        hist_after = restarted_http.get("/get-transact", params={"user_id": "alice"})
        assert hist_after.json() == hist_before
    finally:
        restarted_app.state.db.close()
