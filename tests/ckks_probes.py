"""Trusted, isolated experiments: never expose decrypted diagnostics through HTTP."""

import math
from decimal import Decimal

import tenseal as ts

from client.config import load_settings
from client.crypto import ClientCrypto, CryptoError

DEPTH_TOLERANCE = 1e-3


def state(vector) -> dict:
    ct = vector.ciphertext()[0]
    return {
        "remaining_primes": ct.coeff_modulus_size(),
        "chain_index": ct.coeff_modulus_size() - 1,
        "scale": ct.scale,
        "log2_scale": math.log2(ct.scale),
        "polynomials": ct.size(),
        "ntt": ct.is_ntt_form(),
    }


def depth_probe(profile_name: str) -> list[dict]:
    profile = load_settings().profiles[profile_name]
    crypto, public = ClientCrypto.generate(profile)
    ctx = ts.context_from(public)
    current = ts.ckks_vector_from(ctx, crypto.encrypt(1.1))
    expected = Decimal("1.1")
    rows = []
    # Fresh multiplier each time: no reused operand can be modulus-switched in place.
    for depth in range(len(profile.coeff_mod_bit_sizes)):
        if depth:
            before = state(current)
            try:
                current = current * ts.ckks_vector_from(ctx, crypto.encrypt(1.1))
            except (ValueError, RuntimeError) as exc:
                rows.append({"depth": depth, "status": "rejected", "reason": str(exc), **before})
                break
            expected *= Decimal("1.1")
        actual = crypto.decrypt(current.serialize())[0]
        error = abs(actual - float(expected))
        rows.append({
            "depth": depth, "status": "ok" if math.isfinite(actual) and error <= DEPTH_TOLERANCE else "inaccurate",
            "expected": float(expected), "actual": actual, "absolute_error": error, **state(current),
        })
    return rows


def wrong_relin_probe(profile_name: str) -> dict:
    profile = load_settings().profiles[profile_name]
    alice, public = ClientCrypto.generate(profile)
    bob, _ = ClientCrypto.generate(profile)
    original = alice.encrypt([1.25, -2.0])
    expected = [1.5625, 4.0]
    good_ctx = ts.context_from(public)
    good = ts.ckks_vector_from(good_ctx, original)
    control = alice.decrypt((good * good).serialize())
    assert all(abs(a - b) <= DEPTH_TOLERANCE for a, b in zip(control, expected, strict=True))
    # Only Bob's rk and identical parameters, no pk/sk: input remains Alice's ciphertext.
    wrong_ctx = ts.context_from(bob.bundle.relin)
    assert wrong_ctx.has_relin_keys() and not wrong_ctx.has_secret_key() and not wrong_ctx.has_public_key()
    wrong = ts.ckks_vector_from(wrong_ctx, original)
    try:
        result = wrong * wrong
        actual = alice.decrypt(result.serialize())
    except (ValueError, RuntimeError, CryptoError) as exc:
        return {"status": "rejected", "reason": str(exc), "control": control, "expected": expected}
    errors = [abs(a - b) for a, b in zip(actual, expected, strict=True)]
    return {
        "status": "incorrect" if any(not math.isfinite(e) or e > DEPTH_TOLERANCE for e in errors) else "unexpected_match",
        "control": control, "expected": expected, "actual": actual, "absolute_errors": errors,
        **state(result),
    }
