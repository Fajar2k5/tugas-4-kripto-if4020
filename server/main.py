from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

import tenseal as ts
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .ckks import ApiError, evaluate_simd, evaluate_topup, evaluate_transact, load_public_context, load_vector
from .config import ROOT_DIR, load_config
from .db import StoreDB

ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"
SECRET_FIELD_NAMES = {"sk", "secret", "secretkey", "secretkeyb64", "privatekey"}


# --- Pydantic Schemas (automatic OpenAPI 3.1 + Swagger UI) ---


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActivateRequest(StrictModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "user_id": "alice",
                    "profile": "compact",
                    "public_context": "<base64_tenseal_public_context>",
                    "balance": "<base64_ciphertext_0>",
                }
            ]
        },
    )
    user_id: str = Field(pattern=ID_PATTERN, description="ID akun unik.")
    profile: str = Field(description="Nama profil CKKS (compact atau standard).")
    public_context: str = Field(
        description="Base64 konteks publik TenSEAL (params, pk, rk) tanpa secret key."
    )
    balance: str = Field(description="Base64 ciphertext saldo awal bernilai 0.")


class ActivateResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "user_id": "alice",
                    "status": "active",
                    "profile": "compact",
                    "balance": "<base64_ciphertext_0>",
                }
            ]
        }
    )
    user_id: str
    status: str = "active"
    profile: str
    balance: str


class BalanceResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "user_id": "alice",
                    "profile": "compact",
                    "balance": "<base64_ciphertext_saldo>",
                }
            ]
        }
    )
    user_id: str
    profile: str
    balance: str


class TopupRequest(StrictModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "user_id": "alice",
                    "amount": "<base64_ciphertext_100000>",
                }
            ]
        },
    )
    user_id: str = Field(pattern=ID_PATTERN, description="ID akun aktif.")
    amount: str = Field(description="Base64 ciphertext nominal top-up.")


class TopupResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "user_id": "alice",
                    "balance": "<base64_ciphertext_saldo_baru>",
                }
            ]
        }
    )
    user_id: str
    balance: str


class TransactRequest(StrictModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "user_id": "alice",
                    "product_id": "kopi-gayo-250g",
                    "discount_code_id": "COMBO10-500",
                    "transaction_id": "tx-2026-0001",
                    "quantity": "<base64_ciphertext_2>",
                    "metadata": "<base64_ciphertext_vektor_metadata>",
                }
            ]
        },
    )
    user_id: str = Field(pattern=ID_PATTERN, description="ID akun aktif.")
    product_id: str = Field(min_length=1, max_length=128, description="ID produk dari katalog.")
    discount_code_id: str | None = Field(
        default=None, min_length=1, max_length=128, description="Kode diskon opsional (null jika tidak ada)."
    )
    transaction_id: str | None = Field(
        default=None, pattern=ID_PATTERN, description="ID transaksi opsional (diisi UUID otomatis jika kosong)."
    )
    quantity: str = Field(description="Base64 ciphertext kuantitas pembelian.")
    metadata: str = Field(description="Base64 ciphertext vektor [id_produk_int, kuantitas, id_diskon_int].")


class TransactResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "user_id": "alice",
                    "transaction_id": "tx-2026-0001",
                    "product_id": "kopi-gayo-250g",
                    "discount_code_id": "COMBO10-500",
                    "bill": "<base64_ciphertext_22000>",
                    "balance": "<base64_ciphertext_78000>",
                    "created_at": "2026-12-08T01:00:00Z",
                }
            ]
        }
    )
    user_id: str
    transaction_id: str
    product_id: str
    discount_code_id: str | None
    bill: str
    balance: str
    created_at: str


class TransactionRecord(BaseModel):
    transaction_id: str
    product_id: str
    discount_code_id: str | None
    metadata: str
    bill: str
    created_at: str


class HistoryResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "user_id": "alice",
                    "transactions": [
                        {
                            "transaction_id": "tx-2026-0001",
                            "product_id": "kopi-gayo-250g",
                            "discount_code_id": "COMBO10-500",
                            "metadata": "<base64_ciphertext_metadata>",
                            "bill": "<base64_ciphertext_tagihan>",
                            "created_at": "2026-12-08T01:00:00Z",
                        }
                    ],
                }
            ]
        }
    )
    user_id: str
    transactions: list[TransactionRecord]


class SimdItemRequest(StrictModel):
    product_id: str = Field(min_length=1, max_length=128, description="ID produk untuk slot ini.")
    discount_code_id: str | None = Field(default=None, min_length=1, max_length=128, description="Kode diskon opsional.")


class SimdQuoteRequest(StrictModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "user_id": "alice",
                    "items": [
                        {"product_id": "kopi-gayo-250g", "discount_code_id": "COMBO10-500"},
                        {"product_id": "teh-melati-100g", "discount_code_id": None},
                    ],
                    "quantities": "<base64_ciphertext_vektor_kuantitas>",
                }
            ]
        },
    )
    user_id: str = Field(pattern=ID_PATTERN, description="ID akun aktif.")
    items: list[SimdItemRequest] = Field(min_length=1, description="Daftar item berurutan sesuai indeks slot CKKS.")
    quantities: str = Field(description="Base64 satu ciphertext vektor berisi kuantitas per slot (sisa slot diisi 0).")


class SimdQuoteResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "user_id": "alice",
                    "item_count": 2,
                    "slot_count": 4096,
                    "vector_size": 2,
                    "bill": "<base64_ciphertext_vektor_tagihan>",
                }
            ]
        }
    )
    user_id: str
    item_count: int
    slot_count: int
    vector_size: int
    bill: str


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def create_app(
    *,
    db_path: Path | str | None = None,
    config_dir: Path | str | None = None,
) -> FastAPI:
    config = load_config(config_dir)
    resolved_db = db_path or os.environ.get("DB_PATH", ROOT_DIR / "data" / "shop.db")
    db = StoreDB(resolved_db, config)

    app = FastAPI(
        title="CKKS Store Server API",
        version="1.0.0",
        description=(
            "REST API backend untuk sistem toko daring berbasis FHE CKKS (TenSEAL / Microsoft SEAL). "
            "Semua data kriptografi dikirim sebagai string Base64 standar (RFC 4648) dari serialisasi biner TenSEAL. "
            "Server tidak menerima secret key dan tidak pernah mendekripsi ciphertext.\n\n"
            "### Format Error\n"
            "Seluruh respons gagal (400/404/409) memakai format:\n"
            "```json\n"
            "{\"error\": {\"code\": \"ACCOUNT_NOT_FOUND\", \"message\": \"...\"}}\n"
            "```\n\n"
            "### Contoh Penggunaan (cURL)\n"
            "```bash\n"
            "# 1. Cek profil CKKS yang tersedia\n"
            "curl -s http://127.0.0.1:8000/profiles\n\n"
            "# 2. Aktivasi akun (payload dibuat oleh klien TenSEAL lokal)\n"
            "curl -s -X POST http://127.0.0.1:8000/activate \\\n"
            "  -H 'Content-Type: application/json' -d @activate.json\n\n"
            "# 3. Cek saldo terenkripsi\n"
            "curl -s 'http://127.0.0.1:8000/check-balance?user_id=alice'\n\n"
            "# 4. Top-up saldo\n"
            "curl -s -X POST http://127.0.0.1:8000/topup \\\n"
            "  -H 'Content-Type: application/json' -d @topup.json\n\n"
            "# 5. Transaksi pembelian\n"
            "curl -s -X POST http://127.0.0.1:8000/transact \\\n"
            "  -H 'Content-Type: application/json' -d @transact.json\n\n"
            "# 6. Ambil riwayat transaksi\n"
            "curl -s 'http://127.0.0.1:8000/get-transact?user_id=alice'\n"
            "```"
        ),
    )
    app.state.db = db
    app.state.config = config

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @lru_cache(maxsize=32)
    def get_cached_context(profile_name: str, public_context_b64: str) -> ts.Context:
        return load_public_context(public_context_b64, config.profiles[profile_name])

    def require_account(user_id: str) -> dict[str, Any]:
        account = db.get_account(user_id)
        if not account:
            raise ApiError(404, "ACCOUNT_NOT_FOUND", f'No active account exists for user_id "{user_id}".')
        return account

    @app.exception_handler(ApiError)
    async def handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        err: dict[str, Any] = {"code": exc.code, "message": exc.message}
        if exc.details:
            err["details"] = exc.details
        return JSONResponse(status_code=exc.status, content={"error": err})

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        # Spec requires HTTP 400 Bad Request for malformed JSON, wrong types, or secret-key fields.
        for item in errors:
            if item.get("type") == "extra_forbidden":
                field_name = str(item.get("loc", [""])[-1]).lower().replace("_", "").replace("-", "")
                if field_name in SECRET_FIELD_NAMES:
                    return JSONResponse(
                        status_code=400,
                        content={
                            "error": {
                                "code": "SECRET_KEY_FORBIDDEN",
                                "message": "Secret keys must never be sent to the server.",
                            }
                        },
                    )
        code = "INVALID_JSON" if any(e.get("type") == "json_invalid" for e in errors) else "VALIDATION_ERROR"
        return JSONResponse(
            status_code=400,
            content={"error": {"code": code, "message": "Invalid request payload.", "details": {"errors": errors}}},
        )

    @app.get("/health", tags=["Service"], summary="Cek status server")
    def health() -> dict[str, Any]:
        """Mengembalikan status server, versi TenSEAL, profil aktif, dan jumlah akun."""
        return {
            "status": "ok",
            "service": "ckks-store-server",
            "library": f"tenseal {ts.__version__}",
            "profiles": list(config.profiles.keys()),
            "accounts": db.count_accounts(),
            "time": _now_iso(),
        }

    @app.get("/profiles", tags=["Service"], summary="Daftar profil parameter CKKS")
    def profiles() -> dict[str, Any]:
        """Mengembalikan profil parameter CKKS yang diizinkan server."""
        return {"profiles": [p.to_public_dict() for p in config.profiles.values()]}

    @app.post("/activate", response_model=ActivateResponse, status_code=201, tags=["Store"], summary="Aktivasi akun baru")
    def activate(body: ActivateRequest) -> ActivateResponse:
        """
        Mendaftarkan akun dengan konteks publik TenSEAL (tanpa secret key) dan ciphertext saldo awal nol.
        Mengembalikan 400 jika konteks memuat secret key atau profil tidak cocok, dan 409 jika akun sudah ada.
        """
        profile = config.profiles.get(body.profile)
        if not profile:
            raise ApiError(
                400,
                "UNSUPPORTED_PROFILE",
                f'Unknown CKKS profile "{body.profile}".',
                {"allowed_profiles": list(config.profiles.keys())},
            )
        ctx = load_public_context(body.public_context, profile, verify_capabilities=True)
        load_vector(ctx, body.balance, "balance")

        now = _now_iso()
        inserted = db.insert_account(
            {
                "user_id": body.user_id,
                "profile": profile.name,
                "public_context_b64": body.public_context,
                "balance_b64": body.balance,
                "created_at": now,
                "updated_at": now,
            }
        )
        if not inserted:
            raise ApiError(409, "ACCOUNT_EXISTS", f'Account "{body.user_id}" is already active.')

        return ActivateResponse(
            user_id=body.user_id,
            status="active",
            profile=profile.name,
            balance=body.balance,
        )

    @app.get("/check-balance", response_model=BalanceResponse, tags=["Store"], summary="Cek saldo terenkripsi")
    def check_balance(
        user_id: str = Query(pattern=ID_PATTERN, examples=["alice"], description="ID akun yang sudah aktif.")
    ) -> BalanceResponse:
        """Mengambil ciphertext saldo terkini milik akun untuk didekripsi di klien."""
        account = require_account(user_id)
        return BalanceResponse(
            user_id=user_id,
            profile=account["profile"],
            balance=account["balance_b64"],
        )

    @app.post("/topup", response_model=TopupResponse, tags=["Store"], summary="Top-up saldo homomorfik")
    def topup(body: TopupRequest) -> TopupResponse:
        """Menjumlahkan ciphertext nominal top-up ke saldo tersimpan tanpa menambah kedalaman perkalian."""
        account = require_account(body.user_id)
        ctx = get_cached_context(account["profile"], account["public_context_b64"])
        # Validate input ciphertext before opening write transaction.
        load_vector(ctx, body.amount, "amount")

        with db.transaction():
            fresh = require_account(body.user_id)
            new_balance_b64 = evaluate_topup(ctx, fresh["balance_b64"], body.amount)
            db.update_balance(body.user_id, new_balance_b64, _now_iso())

        return TopupResponse(user_id=body.user_id, balance=new_balance_b64)

    @app.post("/transact", response_model=TransactResponse, status_code=201, tags=["Store"], summary="Proses transaksi pembelian")
    def transact(body: TransactRequest) -> TransactResponse:
        """
        Menghitung tagihan t = (p * q * (1 - d)) - k dengan dua perkalian ciphertext-ciphertext,
        mengurangi saldo, dan menyimpan riwayat transaksi secara atomik.
        """
        account = require_account(body.user_id)
        product = db.get_product(body.product_id)
        if not product:
            raise ApiError(400, "UNKNOWN_PRODUCT", f'Unknown product_id "{body.product_id}".')

        discount = None
        if body.discount_code_id is not None:
            discount = db.get_discount(body.discount_code_id)
            if not discount:
                raise ApiError(400, "UNKNOWN_DISCOUNT_CODE", f'Unknown discount_code_id "{body.discount_code_id}".')

        tx_id = body.transaction_id or str(uuid4())
        if db.get_transaction(tx_id):
            raise ApiError(409, "DUPLICATE_TRANSACTION", "transaction_id has already been used.")

        ctx = get_cached_context(account["profile"], account["public_context_b64"])
        load_vector(ctx, body.quantity, "quantity")
        load_vector(ctx, body.metadata, "metadata")

        created_at = _now_iso()
        try:
            with db.transaction():
                fresh = require_account(body.user_id)
                bill_b64, new_balance_b64 = evaluate_transact(
                    ctx,
                    fresh["balance_b64"],
                    body.quantity,
                    unit_price=float(product["unit_price"]),
                    percent=float(discount["percent"]) if discount else 0.0,
                    fixed_amount=float(discount["fixed_amount"]) if discount else 0.0,
                )
                db.update_balance(body.user_id, new_balance_b64, created_at)
                db.insert_transaction(
                    {
                        "transaction_id": tx_id,
                        "user_id": body.user_id,
                        "product_id": body.product_id,
                        "discount_code_id": body.discount_code_id,
                        "metadata_b64": body.metadata,
                        "bill_b64": bill_b64,
                        "created_at": created_at,
                    }
                )
        except sqlite3.IntegrityError:
            raise ApiError(409, "DUPLICATE_TRANSACTION", "transaction_id has already been used.")

        return TransactResponse(
            user_id=body.user_id,
            transaction_id=tx_id,
            product_id=body.product_id,
            discount_code_id=body.discount_code_id,
            bill=bill_b64,
            balance=new_balance_b64,
            created_at=created_at,
        )

    @app.get("/get-transact", response_model=HistoryResponse, tags=["Store"], summary="Ambil riwayat transaksi")
    def get_transact(
        user_id: str = Query(pattern=ID_PATTERN, examples=["alice"], description="ID akun yang sudah aktif.")
    ) -> HistoryResponse:
        """Mengembalikan daftar riwayat transaksi akun (metadata dan tagihan tetap dalam bentuk ciphertext)."""
        require_account(user_id)
        rows = db.list_transactions(user_id)
        return HistoryResponse(
            user_id=user_id,
            transactions=[
                TransactionRecord(
                    transaction_id=r["transaction_id"],
                    product_id=r["product_id"],
                    discount_code_id=r["discount_code_id"],
                    metadata=r["metadata_b64"],
                    bill=r["bill_b64"],
                    created_at=r["created_at"],
                )
                for r in rows
            ],
        )

    @app.post("/simd/quote", response_model=SimdQuoteResponse, tags=["SIMD (Bonus)"], summary="Hitung batch tagihan (SIMD)")
    def simd_quote(body: SimdQuoteRequest) -> SimdQuoteResponse:
        """
        Menghitung beberapa tagihan sekaligus dalam satu ciphertext vektor menggunakan slot CKKS.
        Slot sisa diisi price=0, factor=1, fixed=0. Tidak mengubah saldo atau riwayat.
        """
        account = require_account(body.user_id)
        profile = config.profiles[account["profile"]]
        if len(body.items) > profile.slot_count:
            raise ApiError(
                400,
                "BATCH_TOO_LARGE",
                "Batch exceeds CKKS slot capacity.",
                {"item_count": len(body.items), "slot_count": profile.slot_count},
            )

        resolved_items: list[tuple[float, float, float]] = []
        for idx, item in enumerate(body.items):
            product = db.get_product(item.product_id)
            if not product:
                raise ApiError(400, "UNKNOWN_PRODUCT", f'Unknown product_id "{item.product_id}".', {"index": idx})
            percent, fixed = 0.0, 0.0
            if item.discount_code_id is not None:
                discount = db.get_discount(item.discount_code_id)
                if not discount:
                    raise ApiError(
                        400,
                        "UNKNOWN_DISCOUNT_CODE",
                        f'Unknown discount_code_id "{item.discount_code_id}".',
                        {"index": idx},
                    )
                percent, fixed = float(discount["percent"]), float(discount["fixed_amount"])
            resolved_items.append((float(product["unit_price"]), percent, fixed))

        ctx = get_cached_context(account["profile"], account["public_context_b64"])
        bill_b64, vec_size = evaluate_simd(ctx, profile, body.quantities, resolved_items)
        return SimdQuoteResponse(
            user_id=body.user_id,
            item_count=len(resolved_items),
            slot_count=profile.slot_count,
            vector_size=vec_size,
            bill=bill_b64,
        )

    return app


app = create_app()
