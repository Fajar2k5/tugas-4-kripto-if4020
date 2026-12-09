from __future__ import annotations

import base64
import json
import os
import stat
from decimal import Decimal
from pathlib import Path

import pytest
import tenseal as ts
from fastapi.testclient import TestClient

os.environ.setdefault("DB_PATH", ":memory:")

from support import server_process  # noqa: E402

from client.api import ServerAPI  # noqa: E402
from client.app import create_app as create_client_app  # noqa: E402
from client.config import load_settings  # noqa: E402
from client.crypto import ClientCrypto, CryptoError, KeyBundle  # noqa: E402
from client.keystore import KeyStore, read_zip  # noqa: E402
from client.service import ClientError, ShopClient  # noqa: E402
from server.main import create_app as create_server_app  # noqa: E402

# Acceptable absolute error per profile, fixed before running the tests.
TOLERANCE = {"compact": Decimal("0.5"), "standard": Decimal("0.01")}
ZERO_TOLERANCE = 1e-3
SECRET_MARKERS = ("secret", "sk", "private")


@pytest.mark.parametrize("profile", ["compact", "standard"])
def test_simd_client_quote_preserves_balance_and_history(make_shop, profile):
    shop = make_shop()
    user = f"batch-{profile}"
    shop.create_account(user, profile)
    before = shop.api.check_balance(user)["balance"]
    result = shop.simd_quote(user, [
        {"product_id": "kopi-gayo-250g", "discount_code_id": "COMBO10-500"},
        {"product_id": "teh-melati-100g", "discount_code_id": None},
    ], [2, 1], pad_to=4)
    assert result["item_count"] == 2 and result["vector_size"] == 4
    for bill, expected in zip(result["bills"], [22000, 8500], strict=True):
        assert abs(bill["raw"] - expected) <= float(TOLERANCE[profile])
    assert shop.api.check_balance(user)["balance"] == before
    assert shop.api.get_transact(user)["transactions"] == []
    with pytest.raises(ClientError, match="same length"):
        shop.simd_quote(user, [], [1])
    with pytest.raises(ClientError, match="Unknown product"):
        shop.simd_quote(user, [{"product_id": "missing"}], [1])


class RecordingAPI(ServerAPI):
    """ServerAPI that keeps every outgoing request so tests can inspect what leaves the client."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.sent: list[dict] = []

    def _request(self, method: str, path: str, **kwargs) -> dict:
        self.sent.append({"method": method, "path": path, **kwargs})
        return super()._request(method, path, **kwargs)


@pytest.fixture(scope="module")
def server_http(tmp_path_factory: pytest.TempPathFactory):
    app = create_server_app(db_path=tmp_path_factory.mktemp("server") / "shop.db")
    with TestClient(app) as http:
        yield http
    app.state.db.close()


@pytest.fixture
def make_shop(server_http, tmp_path: Path):
    shops: list[ShopClient] = []

    def factory(data_dir: Path | None = None) -> ShopClient:
        settings = load_settings(data_dir=data_dir or tmp_path / f"client{len(shops)}")
        shop = ShopClient(settings, api=RecordingAPI(http=server_http))
        shops.append(shop)
        return shop

    return factory


def assert_close(actual: float, expected: Decimal, profile: str) -> None:
    error = abs(Decimal(repr(actual)) - expected)
    assert error <= TOLERANCE[profile], f"expected {expected}, got {actual} (|e|={error})"


def assert_no_secret_or_plaintext(api: RecordingAPI, plaintexts: list[str]) -> None:
    for req in api.sent:
        payload = req.get("json") or req.get("params") or {}
        for key in payload:
            assert not any(m == key.lower() or key.lower().startswith(m) for m in SECRET_MARKERS), key
        body = json.dumps(payload)
        for value in plaintexts:
            assert f'"{value}"' not in body and f": {value}," not in body and f": {value}}}" not in body


@pytest.mark.parametrize("profile", ["compact", "standard"])
def test_u01_activation_with_encrypted_zero_balance(make_shop, profile: str):
    shop = make_shop()
    user = f"u01-{profile}"
    result = shop.create_account(user, profile)
    assert result["status"] == "active"
    assert abs(result["balance"]["raw"]) < ZERO_TOLERANCE

    activation = shop.api.sent[0]["json"]
    assert set(activation) == {"user_id", "profile", "public_context", "balance"}
    public_ctx = ts.context_from(base64.b64decode(activation["public_context"]))
    assert not public_ctx.has_secret_key() and public_ctx.has_public_key() and public_ctx.has_relin_keys()

    balance = shop.check_balance(user)
    assert abs(balance["balance"]["raw"]) < ZERO_TOLERANCE
    assert not balance["negative"]

    key_dir = shop.store.root / user
    assert sorted(p.name for p in key_dir.iterdir()) == [
        "account.json",
        "params.bin",
        "public.key",
        "relin.key",
        "secret.key",
    ]
    assert stat.S_IMODE((key_dir / "secret.key").stat().st_mode) == 0o600
    assert_no_secret_or_plaintext(shop.api, [])


def test_u02_keys_and_session_survive_client_and_server_restart(tmp_path: Path):
    db_path = tmp_path / "shop.db"
    data_dir = tmp_path / "client"
    user = "u02-user"

    with server_process(db_path) as url:
        shop = ShopClient(load_settings(data_dir=data_dir, server_url=url))
        shop.create_account(user, "compact")
        shop.topup(user, "50000")
        shop.transact(user, "teh-melati-100g", 2, "PROMO10")
        before_balance = shop.check_balance(user)["balance"]["raw"]
        before_history = shop.history(user)["transactions"]
        bundle_zip = shop.store.export_zip(user)
        key_bytes = {name: (data_dir / user / name).read_bytes() for name in ("secret.key", "public.key", "relin.key")}
        shop.close()

    with server_process(db_path) as url:
        restarted = ShopClient(load_settings(data_dir=data_dir, server_url=url))
        assert restarted.accounts()[0]["user_id"] == user
        assert restarted.check_balance(user)["balance"]["raw"] == pytest.approx(before_balance, abs=1e-9)
        history = restarted.history(user)["transactions"]
        assert [tx["transaction_id"] for tx in history] == [tx["transaction_id"] for tx in before_history]
        assert history[0]["metadata_consistent"]
        assert {name: (data_dir / user / name).read_bytes() for name in key_bytes} == key_bytes

        imported = ShopClient(load_settings(data_dir=tmp_path / "other-device", server_url=url))
        meta, files = read_zip(bundle_zip)
        result = imported.import_account(files, meta)
        assert result["balance"]["raw"] == pytest.approx(before_balance, abs=1e-9)
        after = imported.topup(user, "1000")
        assert_close(after["balance"]["raw"], Decimal("50000") - Decimal("8500") * 2 * Decimal("0.9") + 1000, "compact")
        restarted.close()
        imported.close()


@pytest.mark.parametrize("profile", ["compact", "standard"])
def test_u04_repeated_topup_integer_and_decimal(make_shop, profile: str):
    shop = make_shop()
    user = f"u04-{profile}"
    shop.create_account(user, profile)
    reference = Decimal(0)
    amounts = ["100000", "2500.75", "0.5", "12345", "99.99"]
    for amount in amounts:
        reference += Decimal(amount)
        result = shop.topup(user, amount)
        assert_close(result["balance"]["raw"], reference, profile)
    assert_close(shop.check_balance(user)["balance"]["raw"], reference, profile)
    assert_no_secret_or_plaintext(shop.api, amounts)


@pytest.mark.parametrize("profile", ["compact", "standard"])
def test_u05_discounts_and_history(make_shop, profile: str):
    shop = make_shop()
    user = f"u05-{profile}"
    shop.create_account(user, profile)
    shop.topup(user, "200000")
    balance = Decimal(200000)

    cases = [
        ("kopi-gayo-250g", 2, "PROMO10", Decimal("22500")),
        ("gula-aren-500g", 3, "HEMAT5K", Decimal("40000")),
        ("kopi-gayo-250g", 2, "COMBO10-500", Decimal("22000")),
        ("keripik-singkong-150g", 4, None, Decimal("30000")),
    ]
    for product_id, qty, discount, expected_bill in cases:
        assert shop.settings.reference_bill(product_id, qty, discount) == expected_bill
        result = shop.transact(user, product_id, qty, discount)
        balance -= expected_bill
        assert_close(result["bill"]["raw"], expected_bill, profile)
        assert_close(result["balance"]["raw"], balance, profile)
        assert not result["negative"]

    history = shop.history(user)["transactions"]
    assert len(history) == len(cases)
    for tx, (product_id, qty, discount, expected_bill) in zip(history, cases, strict=True):
        meta = tx["metadata"]
        assert meta["product"]["label"] == product_id
        assert meta["quantity"]["value"] == qty
        assert meta["discount"]["label"] == (discount or "NONE")
        assert tx["metadata_consistent"]
        assert_close(tx["bill"]["raw"], expected_bill, profile)

    quantities = [str(qty) for _, qty, _, _ in cases]
    assert_no_secret_or_plaintext(shop.api, quantities)


def test_u06_insufficient_balance_detected_as_negative_on_client(make_shop):
    shop = make_shop()
    user = "u06-user"
    shop.create_account(user, "compact")
    shop.topup(user, "10000")

    result = shop.transact(user, "cokelat-bubuk-200g", 1)
    assert result["transaction_id"]
    assert_close(result["balance"]["raw"], Decimal("-12000"), "compact")
    assert result["negative"]
    assert shop.check_balance(user)["negative"]
    assert len(shop.history(user)["transactions"]) == 1

    recovered = shop.topup(user, "20000")
    assert_close(recovered["balance"]["raw"], Decimal("8000"), "compact")
    assert not recovered["negative"]


def test_out_of_range_values_are_rejected_before_sending(make_shop):
    shop = make_shop()
    user = "range-user"
    shop.create_account(user, "compact")
    sent_before = len(shop.api.sent)

    with pytest.raises(ClientError) as exc:
        shop.topup(user, "600000")
    assert exc.value.code == "VALUE_OUT_OF_RANGE"
    with pytest.raises(ClientError) as exc:
        shop.transact(user, "cokelat-bubuk-200g", 30)
    assert exc.value.code == "VALUE_OUT_OF_RANGE"
    assert len(shop.api.sent) == sent_before


def test_import_rejects_mismatched_or_corrupted_keys(make_shop):
    profile = load_settings().profiles["compact"]
    first, _ = ClientCrypto.generate(profile)
    second, _ = ClientCrypto.generate(profile)
    a, b = first.bundle, second.bundle

    ClientCrypto(profile, a)
    with pytest.raises(CryptoError, match="same key pair"):
        ClientCrypto(profile, KeyBundle(a.params, a.secret, b.public, a.relin))
    with pytest.raises(CryptoError, match="relin.key"):
        ClientCrypto(profile, KeyBundle(a.params, a.secret, a.public, b.relin))
    with pytest.raises(CryptoError, match="not a valid TenSEAL context"):
        ClientCrypto(profile, KeyBundle(a.params, b"garbage", a.public, a.relin))

    standard = load_settings().profiles["standard"]
    with pytest.raises(CryptoError, match="does not match profile"):
        ClientCrypto(standard, a)

    shop = make_shop()
    shop.create_account("tamper-local", "compact")
    secret_path = shop.store.root / "tamper-local" / "secret.key"
    data = bytearray(secret_path.read_bytes())
    data[-1] ^= 0xFF
    secret_path.write_bytes(bytes(data))
    with pytest.raises(CryptoError, match="checksum"):
        KeyStore(shop.store.root).load("tamper-local")


def test_metadata_id_recovery_rounding_and_tolerance():
    id_map = load_settings().id_map
    assert id_map.encode_metadata("gula-aren-500g", 3, None) == [3.0, 3.0, 0.0]
    decoded = id_map.decode_metadata([3.0000004, 2.9999991, 2.1])
    assert decoded["product"].label == "gula-aren-500g"
    assert decoded["quantity"].value == 3
    assert decoded["discount"].label == "HEMAT5K"

    noisy = id_map.decode_metadata([2.4, 0.2, 9.0])
    assert not noisy["product"].ok
    assert not noisy["quantity"].ok
    assert not noisy["discount"].ok


def test_local_client_service_endpoints(server_http, tmp_path: Path):
    def client_for(name: str) -> TestClient:
        settings = load_settings(data_dir=tmp_path / name)
        return TestClient(create_client_app(settings, api=ServerAPI(http=server_http)))

    gui = client_for("gui-a")
    assert gui.get("/").status_code == 200
    info = gui.get("/api/info").json()
    assert info["server"]["reachable"]
    assert {p["name"] for p in info["profiles"]} == {"compact", "standard"}

    created = gui.post("/api/accounts", json={"user_id": "gui-user", "profile": "compact"})
    assert created.status_code == 201, created.text
    assert gui.post("/api/accounts", json={"user_id": "gui-user", "profile": "compact"}).status_code == 409

    topup = gui.post("/api/accounts/gui-user/topup", json={"amount": "30000"}).json()
    assert topup["balance"]["display"] == 30000.0
    assert topup["amount_ciphertext"]["base64_chars"] > 1000

    tx = gui.post(
        "/api/accounts/gui-user/transact",
        json={"product_id": "kopi-gayo-250g", "quantity": "3", "discount_code_id": None},
    )
    assert tx.status_code == 201, tx.text
    assert tx.json()["negative"]
    assert tx.json()["expected_bill"] == 37500.0

    history = gui.get("/api/accounts/gui-user/history").json()
    assert len(history["transactions"]) == 1 and history["transactions"][0]["metadata_consistent"]

    bundle = gui.get("/api/accounts/gui-user/export")
    assert bundle.status_code == 200 and bundle.headers["content-type"] == "application/zip"
    assert gui.get("/api/accounts/gui-user/files/secret.key").status_code == 200
    assert gui.get("/api/accounts/gui-user/files/shop.db").status_code == 404
    assert gui.get("/api/accounts/..%2F..%2Fetc/balance").status_code in (400, 404)
    assert gui.post("/api/accounts/gui-user/topup", json={"amount": "abc"}).status_code == 400
    assert gui.post("/api/accounts/gui-user/transact", json={"product_id": "x", "quantity": "1"}).status_code == 400

    other = client_for("gui-b")
    imported = other.post("/api/accounts/import", files={"bundle": ("gui-user-keys.zip", bundle.content)})
    assert imported.status_code == 201, imported.text
    assert imported.json()["balance"]["display"] == tx.json()["balance"]["display"]

    files = read_zip(bundle.content)[1]
    third = client_for("gui-c")
    separate = third.post(
        "/api/accounts/import",
        data={"user_id": "gui-user"},
        files={
            "params": ("params.bin", files["params.bin"]),
            "secret": ("secret.key", files["secret.key"]),
            "public": ("public.key", files["public.key"]),
            "relin": ("relin.key", files["relin.key"]),
        },
    )
    assert separate.status_code == 201, separate.text
    missing = client_for("gui-d").post(
        "/api/accounts/import", data={"user_id": "gui-user"}, files={"params": ("params.bin", files["params.bin"])}
    )
    assert missing.status_code == 400
    ghost = client_for("gui-e").post(
        "/api/accounts/import", data={"user_id": "ghost"}, files={"bundle": ("x.zip", bundle.content)}
    )
    assert ghost.status_code == 404
