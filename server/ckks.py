from __future__ import annotations

import base64
import binascii
import math
from typing import Any

import tenseal as ts

from .config import ProfileConfig

MAX_BLOB_BYTES = 48 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details


def decode_b64(value: str, field: str, max_bytes: int = MAX_BLOB_BYTES) -> bytes:
    """Strict RFC 4648 canonical Base64 decoding (no whitespace or malformed padding)."""
    if not isinstance(value, str) or not value or len(value) % 4 != 0:
        raise ApiError(400, "INVALID_BASE64", f"{field} is not canonical RFC 4648 Base64.", {"field": field})
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError):
        raise ApiError(400, "INVALID_BASE64", f"{field} is not canonical RFC 4648 Base64.", {"field": field})
    if not raw or base64.b64encode(raw).decode("ascii") != value:
        raise ApiError(400, "INVALID_BASE64", f"{field} is not canonical RFC 4648 Base64.", {"field": field})
    if len(raw) > max_bytes:
        raise ApiError(400, "INVALID_BASE64", f"{field} exceeds maximum serialized size.", {"field": field})
    return raw


def encode_b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def load_public_context(
    b64: str,
    profile: ProfileConfig,
    *,
    verify_capabilities: bool = False,
    field: str = "public_context",
) -> ts.Context:
    """Deserialize and validate a TenSEAL public context without a secret key."""
    raw = decode_b64(b64, field)
    try:
        ctx = ts.context_from(raw)
    except Exception as exc:
        raise ApiError(400, "INVALID_CONTEXT", f"{field} is not a valid TenSEAL context.", {"reason": str(exc)})

    if ctx.is_private() or ctx.has_secret_key():
        raise ApiError(
            400,
            "SECRET_KEY_FORBIDDEN",
            "Public context must never contain a secret key (serialize with save_secret_key=False).",
            {"field": field},
        )
    if not ctx.has_public_key():
        raise ApiError(400, "INVALID_PUBLIC_KEY", f"{field} is missing a public key.", {"field": field})
    if not ctx.has_relin_keys():
        raise ApiError(400, "INVALID_RELIN_KEY", f"{field} is missing relinearization keys.", {"field": field})

    try:
        scale = float(ctx.global_scale)
    except Exception:
        raise ApiError(400, "SCALE_MISMATCH", f"{field} does not define a valid CKKS global_scale.", {"field": field})
    if not math.isfinite(scale) or abs(scale - profile.scale) / profile.scale > 1e-6:
        raise ApiError(
            400,
            "SCALE_MISMATCH",
            f"{field} global_scale does not match profile '{profile.name}'.",
            {"expected_scale": profile.scale, "actual_scale": scale},
        )

    # Enable automatic relinearization, rescaling, and modulus switching on the server evaluator.
    ctx.auto_relin = True
    ctx.auto_rescale = True
    ctx.auto_mod_switch = True

    if verify_capabilities:
        _verify_profile_match(ctx, profile, field)

    return ctx


def _verify_profile_match(ctx: ts.Context, profile: ProfileConfig, field: str) -> None:
    """Confirm poly_modulus_degree, modulus chain size, NTT, and depth >= 2 on activation."""
    try:
        one = ts.ckks_vector(ctx, [1.0])
        ct = one.ciphertext()[0]
    except Exception as exc:
        raise ApiError(400, "INVALID_CONTEXT", f"{field} failed probe encryption.", {"reason": str(exc)})

    if ct.poly_modulus_degree() != profile.poly_modulus_degree:
        raise ApiError(
            400,
            "PROFILE_MISMATCH",
            f"{field} polynomial degree {ct.poly_modulus_degree()} does not match profile '{profile.name}' ({profile.poly_modulus_degree}).",
        )
    # Fresh SEAL ciphertexts sit at first_parms_id (total primes minus 1 special key-switching prime).
    expected_coeff_mod_size = len(profile.coeff_mod_bit_sizes) - 1
    if ct.coeff_modulus_size() != expected_coeff_mod_size:
        raise ApiError(
            400,
            "PROFILE_MISMATCH",
            f"{field} modulus chain size {ct.coeff_modulus_size()} does not match profile '{profile.name}' ({expected_coeff_mod_size}).",
        )
    if not ct.is_ntt_form():
        raise ApiError(400, "INSECURE_PARAMETERS", f"{field} does not have NTT enabled.")

    # Verify two sequential ciphertext-ciphertext multiplications succeed (relin + rescale).
    try:
        _ = (one * one) * one
    except Exception as exc:
        raise ApiError(
            400,
            "INSECURE_PARAMETERS",
            f"{field} cannot evaluate two ciphertext-ciphertext multiplications.",
            {"reason": str(exc)},
        )


def load_vector(ctx: ts.Context, b64: str, field: str) -> ts.CKKSVector:
    """Deserialize and validate a single-ciphertext CKKS vector under the account's public context."""
    raw = decode_b64(b64, field)
    try:
        vec = ts.ckks_vector_from(ctx, raw)
    except Exception as exc:
        msg = str(exc)
        code = "CONTEXT_MISMATCH" if "parameter" in msg.lower() or "scale" in msg.lower() else "INVALID_CIPHERTEXT"
        raise ApiError(400, code, f"{field} is not a valid CKKS ciphertext for this account.", {"field": field, "reason": msg})

    cts = vec.ciphertext()
    if vec.size() < 1 or len(cts) != 1:
        raise ApiError(400, "INVALID_CIPHERTEXT", f"{field} must be a single CKKS ciphertext.", {"field": field})
    if cts[0].is_transparent():
        raise ApiError(400, "INVALID_CIPHERTEXT", f"{field} is a transparent ciphertext.", {"field": field})
    if cts[0].size() != 2:
        raise ApiError(400, "INVALID_CIPHERTEXT", f"{field} must have two polynomials.", {"field": field})
    return vec


def evaluate_topup(ctx: ts.Context, balance_b64: str, amount_b64: str) -> str:
    """Homomorphic top-up: balance' = balance + Enc_pk(amount)."""
    balance = load_vector(ctx, balance_b64, "stored balance")
    amount = load_vector(ctx, amount_b64, "amount")
    try:
        updated = balance + amount
    except Exception as exc:
        raise ApiError(400, "EVALUATION_FAILED", "CKKS topup evaluation failed.", {"reason": str(exc)})
    return encode_b64(updated.serialize())


def evaluate_transact(
    ctx: ts.Context,
    balance_b64: str,
    quantity_b64: str,
    *,
    unit_price: float,
    percent: float,
    fixed_amount: float,
) -> tuple[str, str]:
    """
    Evaluate bill = (p * q * (1 - d)) - k and balance' = balance - bill.

    The server encrypts p, (1 - d), and k using the account's public context (no sk).
    Both multiplications are ciphertext-ciphertext products with TenSEAL's auto_relin,
    auto_rescale, and auto_mod_switch enabled. Because `quantity` starts fresh at top level
    and `balance` is only updated by subtraction, repeated transactions do not consume
    additional multiplicative depth on the balance ciphertext.
    """
    balance = load_vector(ctx, balance_b64, "stored balance")
    c_q = load_vector(ctx, quantity_b64, "quantity")
    try:
        c_p = ts.ckks_vector(ctx, [float(unit_price)])
        c_d = ts.ckks_vector(ctx, [float(1.0 - percent)])
        c_k = ts.ckks_vector(ctx, [float(fixed_amount)])

        c_u = c_p * c_q          # 1st ct * ct (+ auto relin + auto rescale)
        c_v = c_u * c_d          # 2nd ct * ct (+ auto relin + auto rescale + auto mod-switch)
        c_t = c_v - c_k          # auto mod-switch + sub
        c_b_new = balance - c_t  # auto mod-switch + sub (no depth added to balance)
    except Exception as exc:
        raise ApiError(400, "EVALUATION_FAILED", "CKKS transaction evaluation failed.", {"reason": str(exc)})

    return encode_b64(c_t.serialize()), encode_b64(c_b_new.serialize())


def evaluate_simd(
    ctx: ts.Context,
    profile: ProfileConfig,
    quantities_b64: str,
    items: list[tuple[float, float, float]],
) -> tuple[str, int]:
    """
    Evaluate multiple bills in a single CKKS ciphertext (one bill per slot).

    `items` is a list of (unit_price, percent, fixed_amount).
    Padding rule: server pads prices=0.0, factors=1.0, fixed=0.0 up to c_q.size().
    """
    if not items:
        raise ApiError(400, "EMPTY_BATCH", "At least one item is required.")
    if len(items) > profile.slot_count:
        raise ApiError(
            400,
            "BATCH_TOO_LARGE",
            "Batch exceeds CKKS slot capacity.",
            {"item_count": len(items), "slot_count": profile.slot_count},
        )

    c_q = load_vector(ctx, quantities_b64, "quantities")
    vec_size = c_q.size()
    if vec_size < len(items) or vec_size > profile.slot_count:
        raise ApiError(
            400,
            "INVALID_CIPHERTEXT",
            "quantities vector length must be between len(items) and slot_count.",
            {"vector_size": vec_size, "item_count": len(items), "slot_count": profile.slot_count},
        )

    pad = vec_size - len(items)
    prices = [float(p) for p, _, _ in items] + [0.0] * pad
    factors = [float(1.0 - d) for _, d, _ in items] + [1.0] * pad
    fixed = [float(k) for _, _, k in items] + [0.0] * pad

    try:
        c_p = ts.ckks_vector(ctx, prices)
        c_d = ts.ckks_vector(ctx, factors)
        c_k = ts.ckks_vector(ctx, fixed)
        c_bill = (c_p * c_q * c_d) - c_k
    except Exception as exc:
        raise ApiError(400, "EVALUATION_FAILED", "CKKS SIMD evaluation failed.", {"reason": str(exc)})

    return encode_b64(c_bill.serialize()), vec_size
