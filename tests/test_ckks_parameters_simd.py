from decimal import Decimal
from dataclasses import replace

import pytest
import tenseal as ts

from ckks_probes import depth_probe, wrong_relin_probe
from client.config import load_settings
from client.crypto import ClientCrypto, CryptoError, b64decode, _new_context
from client.simd import decrypt_batch, encrypt_batch
from server.ckks import ApiError, decode_b64, evaluate_simd, evaluate_transact, load_public_context
from server.config import load_config
from shared.serialization import decode_b64 as decode_blob, encode_b64


@pytest.fixture(scope="module", params=["compact", "standard"])
def account(request):
    name = request.param
    crypto, public = ClientCrypto.generate(load_settings().profiles[name])
    profile = load_config().profiles[name]
    ctx = load_public_context(encode_b64(public), profile, verify_capabilities=True)
    return crypto, ctx, profile


@pytest.mark.parametrize("name", ["compact", "standard"])
def test_u07_depth_boundary(name):
    rows = depth_probe(name)
    depth = load_config().profiles[name].multiplicative_depth
    assert [row["status"] for row in rows[:depth + 1]] == ["ok"] * (depth + 1)
    assert rows[-1]["depth"] == depth + 1
    assert rows[-1]["status"] in ("rejected", "inaccurate")
    for row in rows[:depth + 1]:
        assert row["chain_index"] == depth - row["depth"]
        assert row["polynomials"] == 2 and row["ntt"]
        assert row["log2_scale"] == pytest.approx(load_settings().profiles[name].scale_bits)


@pytest.mark.parametrize("name", ["compact", "standard"])
def test_u09_wrong_relin_key(name):
    assert wrong_relin_probe(name)["status"] in ("rejected", "incorrect")


@pytest.mark.parametrize("count", [2, 8])
@pytest.mark.parametrize("padding", [0, 3])
def test_simd_matches_reference_and_scalar(account, count, padding):
    crypto, ctx, profile = account
    items = [(12500, 0.1, 500), (8500, 0, 0), (15000, 0, 5000), (22000, 0.1, 0)] * 2
    items = items[:count]
    quantities = [2, 1, 3, 1, 4, 1, 2, 2][:count]
    batch = encrypt_batch(crypto, quantities, pad_to=count + padding)
    assert len(ts.ckks_vector_from(ctx, decode_blob(batch.quantities)).ciphertext()) == 1
    bill, size = evaluate_simd(ctx, profile, batch.quantities, items)
    assert size == count + padding
    values = decrypt_batch(crypto, bill, batch)
    tolerance = 0.25 if profile.name == "compact" else 0.01
    for actual, q, (p, d, k) in zip(values, quantities, items, strict=True):
        expected = Decimal(str(p)) * Decimal(q) * (1 - Decimal(str(d))) - Decimal(str(k))
        scalar, _ = evaluate_transact(ctx, crypto.encrypt_b64(100000), crypto.encrypt_b64(q),
                                     unit_price=p, percent=d, fixed_amount=k)
        assert actual == pytest.approx(float(expected), abs=tolerance)
        assert actual == pytest.approx(crypto.decrypt_scalar_b64(scalar), abs=tolerance)
    assert all(abs(v) < tolerance for v in crypto.decrypt_b64(bill)[count:])
    result_ct = ts.ckks_vector_from(ctx, decode_blob(bill)).ciphertext()[0]
    assert result_ct.coeff_modulus_size() == len(profile.coeff_mod_bit_sizes) - 3
    assert result_ct.size() == 2 and result_ct.is_ntt_form()


def test_simd_capacity_and_invalid_inputs(account):
    crypto, ctx, profile = account
    for quantities, pad in [([], None), ([1], 0), ([1], profile.slot_count + 1),
                            ([1] * (profile.slot_count + 1), None), ([float("nan")], None),
                            ([float("inf")], None), ([-1], None), ([0], None)]:
        with pytest.raises(CryptoError):
            encrypt_batch(crypto, quantities, pad_to=pad)
    batch = encrypt_batch(crypto, [1] * profile.slot_count)
    assert ts.ckks_vector_from(ctx, decode_blob(batch.quantities)).size() == profile.slot_count
    with pytest.raises(ApiError) as exc:
        evaluate_simd(ctx, profile, batch.quantities, [(1, 0, 0)] * (profile.slot_count + 1))
    assert exc.value.code == "BATCH_TOO_LARGE"
    with pytest.raises(CryptoError, match="length"):
        decrypt_batch(crypto, crypto.encrypt_b64(1), batch)


@pytest.mark.parametrize("value", ["", "Zg", "Zh==", "Zg===", "Zg==\n", "!!!!", "\u00e9===", None, 123])
def test_shared_base64_rejects_noncanonical(value):
    with pytest.raises(ValueError):
        decode_blob(value)
    with pytest.raises(CryptoError):
        b64decode(value)
    with pytest.raises(ApiError):
        decode_b64(value, "ciphertext")


def test_serialization_size_and_roundtrip():
    raw = bytes(range(256))
    assert decode_blob(encode_b64(raw), len(raw)) == raw
    with pytest.raises(ValueError, match="size"):
        decode_blob(encode_b64(raw), len(raw) - 1)


def test_seal_security_checks_remain_enabled():
    profile = load_settings().profiles["compact"]
    # 240 modulus bits exceeds SEAL's tc128 bound of 218 bits at N=8192.
    with pytest.raises(ValueError):
        _new_context(replace(profile, coeff_mod_bit_sizes=(60, 60, 60, 60)))
