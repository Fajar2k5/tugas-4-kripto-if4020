from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import uuid4

from .api import ServerAPI
from .config import Settings
from .crypto import ClientCrypto, CryptoError, KeyBundle, b64encode, detect_profile
from .idmap import NO_DISCOUNT
from .keystore import KeyStore, validate_user_id
from .simd import decrypt_batch, encrypt_batch

NEGATIVE_EPSILON = 0.005
PREVIEW_HEAD = 48
PREVIEW_TAIL = 16
MAX_QUANTITY = 10_000


class ClientError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def preview_b64(value: str) -> dict:
    """Short Base64 snippet plus serialized sizes, for side-by-side display with the decrypted value."""
    padding = value[-2:].count("=")
    short = (
        value if len(value) <= PREVIEW_HEAD + PREVIEW_TAIL + 3 else f"{value[:PREVIEW_HEAD]}...{value[-PREVIEW_TAIL:]}"
    )
    return {"preview": short, "base64_chars": len(value), "binary_bytes": len(value) * 3 // 4 - padding}


def shorten(payload: Any) -> Any:
    """Copy of a JSON payload with long Base64 strings truncated for display."""
    if isinstance(payload, dict):
        return {k: shorten(v) for k, v in payload.items()}
    if isinstance(payload, list):
        return [shorten(v) for v in payload]
    if isinstance(payload, str) and len(payload) > PREVIEW_HEAD + PREVIEW_TAIL + 3:
        return f"{payload[:PREVIEW_HEAD]}...{payload[-PREVIEW_TAIL:]} ({len(payload)} chars)"
    return payload


def money(raw: float) -> dict:
    return {"raw": raw, "display": round(raw, 2) + 0.0}


def parse_amount(value: Any, field: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ClientError(400, "INVALID_AMOUNT", f"{field} must be a number.") from exc
    if not amount.is_finite() or amount <= 0:
        raise ClientError(400, "INVALID_AMOUNT", f"{field} must be a positive number.")
    return amount


class ShopClient:
    """Trusted client: key generation, encryption and decryption never leave this process."""

    def __init__(self, settings: Settings, api: ServerAPI | None = None, store: KeyStore | None = None) -> None:
        self.settings = settings
        self.api = api or ServerAPI(settings.server_url)
        self.store = store or KeyStore(settings.data_dir)
        self._sessions: dict[str, ClientCrypto] = {}
        self._last_balance: dict[str, float] = {}

    def close(self) -> None:
        self.api.close()

    def accounts(self) -> list[dict]:
        return self.store.list_accounts()

    def session(self, user_id: str) -> ClientCrypto:
        validate_user_id(user_id)
        if user_id not in self._sessions:
            try:
                meta, bundle = self.store.load(user_id)
            except CryptoError as exc:
                raise ClientError(404, "LOCAL_KEYS_NOT_FOUND", str(exc)) from exc
            profile = self.settings.profiles.get(meta["profile"])
            if profile is None:
                raise ClientError(400, "UNSUPPORTED_PROFILE", f'Unknown profile "{meta["profile"]}".')
            self._sessions[user_id] = ClientCrypto(profile, bundle)
        return self._sessions[user_id]

    def _balance_view(self, user_id: str, crypto: ClientCrypto, balance_b64: str) -> dict:
        value = crypto.decrypt_scalar_b64(balance_b64)
        self._last_balance[user_id] = value
        limit = crypto.profile.max_magnitude
        return {
            "balance": money(value),
            "negative": value < -NEGATIVE_EPSILON,
            "out_of_range": not math.isfinite(value) or abs(value) >= limit,
            "ciphertext": preview_b64(balance_b64),
        }

    def _check_range(self, crypto: ClientCrypto, projected: float, what: str) -> None:
        limit = crypto.profile.max_magnitude
        if abs(projected) >= limit:
            raise ClientError(
                400,
                "VALUE_OUT_OF_RANGE",
                f"{what} {projected:,.2f} exceeds the safe range of profile "
                f"'{crypto.profile.name}' (|x| < {limit:,.0f}).",
            )

    def create_account(self, user_id: str, profile_name: str) -> dict:
        validate_user_id(user_id)
        profile = self.settings.profiles.get(profile_name)
        if profile is None:
            raise ClientError(400, "UNSUPPORTED_PROFILE", f'Unknown profile "{profile_name}".')
        if self.store.exists(user_id):
            raise ClientError(409, "LOCAL_ACCOUNT_EXISTS", f'Local keys for "{user_id}" already exist.')

        crypto, public_context = ClientCrypto.generate(profile)
        request = {
            "user_id": user_id,
            "profile": profile.name,
            "public_context": b64encode(public_context),
            "balance": crypto.encrypt_b64(0.0),
        }
        response = self.api.activate(**request)
        self.store.save(user_id, profile.name, crypto.bundle)
        self._sessions[user_id] = crypto
        return {
            "user_id": user_id,
            "profile": profile.name,
            "status": response.get("status", "active"),
            **self._balance_view(user_id, crypto, response["balance"]),
            "key_files": {name: len(data) for name, data in crypto.bundle.as_files().items()},
            "public_context_bytes": len(public_context),
            "exchange": {"request": shorten(request), "response": shorten(response)},
        }

    def import_account(self, files: dict[str, bytes], meta: dict | None = None, user_id: str | None = None) -> dict:
        user_id = user_id or (meta or {}).get("user_id")
        if not user_id:
            raise ClientError(400, "MISSING_USER_ID", "user_id is required when account.json is not provided.")
        validate_user_id(user_id)
        if self.store.exists(user_id):
            raise ClientError(409, "LOCAL_ACCOUNT_EXISTS", f'Local keys for "{user_id}" already exist.')

        bundle = KeyBundle.from_files(files)
        profile = detect_profile(bundle.params, self.settings.profiles)
        if meta and meta.get("profile") not in (None, profile.name):
            raise ClientError(400, "PROFILE_MISMATCH", "account.json profile does not match params.bin.")
        crypto = ClientCrypto(profile, bundle)

        response = self.api.check_balance(user_id)
        if response.get("profile") != profile.name:
            raise ClientError(400, "PROFILE_MISMATCH", "Server account uses a different CKKS profile.")
        view = self._balance_view(user_id, crypto, response["balance"])
        self.store.save(user_id, profile.name, bundle, created_at=(meta or {}).get("created_at"))
        self._sessions[user_id] = crypto
        return {"user_id": user_id, "profile": profile.name, **view}

    def check_balance(self, user_id: str) -> dict:
        crypto = self.session(user_id)
        response = self.api.check_balance(user_id)
        return {
            "user_id": user_id,
            **self._balance_view(user_id, crypto, response["balance"]),
            "exchange": {"request": {"user_id": user_id}, "response": shorten(response)},
        }

    def topup(self, user_id: str, amount: Any) -> dict:
        crypto = self.session(user_id)
        value = parse_amount(amount, "amount")
        self._check_range(crypto, float(value), "Top-up amount")
        if user_id in self._last_balance:
            self._check_range(crypto, self._last_balance[user_id] + float(value), "Projected balance")

        request = {"user_id": user_id, "amount": crypto.encrypt_b64(float(value))}
        response = self.api.topup(**request)
        return {
            "user_id": user_id,
            "amount": float(value),
            "amount_ciphertext": preview_b64(request["amount"]),
            **self._balance_view(user_id, crypto, response["balance"]),
            "exchange": {"request": shorten(request), "response": shorten(response)},
        }

    def transact(self, user_id: str, product_id: str, quantity: Any, discount_code_id: str | None = None) -> dict:
        crypto = self.session(user_id)
        if product_id not in self.settings.products:
            raise ClientError(400, "UNKNOWN_PRODUCT", f'Unknown product_id "{product_id}".')
        if discount_code_id is not None and discount_code_id not in self.settings.discounts:
            raise ClientError(400, "UNKNOWN_DISCOUNT_CODE", f'Unknown discount_code_id "{discount_code_id}".')
        try:
            qty = int(str(quantity))
        except ValueError as exc:
            raise ClientError(400, "INVALID_QUANTITY", "quantity must be a positive integer.") from exc
        if not 1 <= qty <= MAX_QUANTITY:
            raise ClientError(400, "INVALID_QUANTITY", f"quantity must be between 1 and {MAX_QUANTITY}.")

        expected_bill = self.settings.reference_bill(product_id, qty, discount_code_id)
        self._check_range(crypto, float(expected_bill), "Bill")

        request = {
            "user_id": user_id,
            "product_id": product_id,
            "discount_code_id": discount_code_id,
            "transaction_id": f"tx-{uuid4().hex}",
            "quantity": crypto.encrypt_b64(qty),
            "metadata": crypto.encrypt_b64(self.settings.id_map.encode_metadata(product_id, qty, discount_code_id)),
        }
        response = self.api.transact(**request)
        bill = crypto.decrypt_scalar_b64(response["bill"])
        return {
            "user_id": user_id,
            "transaction_id": response["transaction_id"],
            "product_id": product_id,
            "discount_code_id": discount_code_id,
            "quantity": qty,
            "bill": money(bill),
            "expected_bill": float(expected_bill),
            "bill_ciphertext": preview_b64(response["bill"]),
            **self._balance_view(user_id, crypto, response["balance"]),
            "exchange": {"request": shorten(request), "response": shorten(response)},
        }

    def simd_quote(
        self, user_id: str, items: list[dict], quantities: list[float], *, pad_to: int | None = None
    ) -> dict:
        """Quote independent bills in slot order, without changing balance or history."""
        crypto = self.session(user_id)
        if len(items) != len(quantities):
            raise ClientError(400, "INVALID_BATCH", "items and quantities must have the same length.")
        batch = encrypt_batch(crypto, quantities, pad_to=pad_to)
        for item, quantity in zip(items, quantities, strict=True):
            product = item.get("product_id")
            discount = item.get("discount_code_id")
            if product not in self.settings.products:
                raise ClientError(400, "UNKNOWN_PRODUCT", f'Unknown product_id "{product}".')
            if discount is not None and discount not in self.settings.discounts:
                raise ClientError(400, "UNKNOWN_DISCOUNT_CODE", f'Unknown discount_code_id "{discount}".')
            expected = self.settings.reference_bill(product, Decimal(str(quantity)), discount)
            self._check_range(crypto, float(expected), "Bill")
        response = self.api.simd_quote(user_id, items, batch.quantities)
        values = decrypt_batch(crypto, response["bill"], batch)
        return {
            "user_id": user_id, "item_count": batch.item_count, "vector_size": batch.vector_size,
            "bills": [money(value) for value in values],
            "bill_ciphertext": preview_b64(response["bill"]),
        }

    def history(self, user_id: str) -> dict:
        crypto = self.session(user_id)
        response = self.api.get_transact(user_id)
        records = []
        for tx in response["transactions"]:
            metadata = crypto.decrypt_b64(tx["metadata"])[:3]
            recovered = self.settings.id_map.decode_metadata(metadata)
            bill = crypto.decrypt_scalar_b64(tx["bill"])
            records.append(
                {
                    "transaction_id": tx["transaction_id"],
                    "created_at": tx["created_at"],
                    "product_id": tx["product_id"],
                    "discount_code_id": tx["discount_code_id"],
                    "metadata": {k: v.to_dict() for k, v in recovered.items()},
                    "metadata_consistent": self._metadata_consistent(tx, recovered),
                    "bill": money(bill),
                    "metadata_ciphertext": preview_b64(tx["metadata"]),
                    "bill_ciphertext": preview_b64(tx["bill"]),
                }
            )
        return {
            "user_id": user_id,
            "transactions": records,
            "exchange": {"request": {"user_id": user_id}, "response": shorten(response)},
        }

    @staticmethod
    def _metadata_consistent(tx: dict, recovered: dict) -> bool:
        discount = recovered["discount"].label
        return (
            recovered["product"].label == tx["product_id"]
            and recovered["quantity"].ok
            and (discount == NO_DISCOUNT if tx["discount_code_id"] is None else discount == tx["discount_code_id"])
        )
