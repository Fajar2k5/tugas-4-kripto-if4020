from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .api import ServerAPI, ServerError
from .config import Settings, load_settings
from .crypto import KEY_FILES, CryptoError
from .keystore import ACCOUNT_FILE, MAX_IMPORT_BYTES, read_zip
from .service import ClientError, ShopClient

STATIC_DIR = Path(__file__).resolve().parent / "static"


class CreateAccountBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str
    profile: str


class TopupBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: str | float


class TransactBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: str
    quantity: str | int = Field(description="Positive integer quantity.")
    discount_code_id: str | None = None


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


async def _read_upload(upload: UploadFile | None) -> bytes | None:
    if upload is None:
        return None
    data = await upload.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise ClientError(400, "FILE_TOO_LARGE", f"{upload.filename} is too large.")
    return data or None


def create_app(settings: Settings | None = None, *, api: ServerAPI | None = None) -> FastAPI:
    settings = settings or load_settings()
    shop = ShopClient(settings, api=api)

    app = FastAPI(title="CKKS Store Local Client", version="1.0.0", docs_url=None, redoc_url=None)
    app.state.shop = shop
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.exception_handler(ClientError)
    async def handle_client_error(_request: Request, exc: ClientError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(ServerError)
    async def handle_server_error(_request: Request, exc: ServerError) -> JSONResponse:
        return _error(exc.status, exc.code, f"Server: {exc.message}")

    @app.exception_handler(CryptoError)
    async def handle_crypto_error(_request: Request, exc: CryptoError) -> JSONResponse:
        return _error(400, "CRYPTO_ERROR", str(exc))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error(400, "VALIDATION_ERROR", "; ".join(e.get("msg", "") for e in exc.errors()))

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/info")
    def info() -> dict[str, Any]:
        try:
            health = shop.api.health()
            server = {"reachable": True, "library": health.get("library")}
        except ServerError as exc:
            server = {"reachable": False, "message": exc.message}
        return {
            "server_url": settings.server_url,
            "server": server,
            "profiles": [p.to_dict() for p in settings.profiles.values()],
            **settings.catalog_dict(),
        }

    @app.get("/api/accounts")
    def accounts() -> dict[str, Any]:
        return {"accounts": shop.accounts()}

    @app.post("/api/accounts", status_code=201)
    def create_account(body: CreateAccountBody) -> dict[str, Any]:
        return shop.create_account(body.user_id, body.profile)

    @app.post("/api/accounts/import", status_code=201)
    async def import_account(
        user_id: str | None = Form(default=None),
        bundle: UploadFile | None = File(default=None),
        params: UploadFile | None = File(default=None),
        secret: UploadFile | None = File(default=None),
        public: UploadFile | None = File(default=None),
        relin: UploadFile | None = File(default=None),
    ) -> dict[str, Any]:
        meta = None
        bundle_data = await _read_upload(bundle)
        if bundle_data:
            meta, files = read_zip(bundle_data)
        else:
            uploads = dict(zip(KEY_FILES, (params, secret, public, relin), strict=True))
            files = {name: data for name, up in uploads.items() if (data := await _read_upload(up))}
        return await run_in_threadpool(shop.import_account, files, meta, user_id or None)

    @app.get("/api/accounts/{user_id}/export")
    def export_bundle(user_id: str) -> Response:
        try:
            data = shop.store.export_zip(user_id)
        except CryptoError as exc:
            raise ClientError(404, "LOCAL_KEYS_NOT_FOUND", str(exc)) from exc
        headers = {"Content-Disposition": f'attachment; filename="{user_id}-keys.zip"'}
        return Response(content=data, media_type="application/zip", headers=headers)

    @app.get("/api/accounts/{user_id}/files/{name}")
    def export_file(user_id: str, name: str) -> Response:
        if name not in (*KEY_FILES, ACCOUNT_FILE):
            raise ClientError(404, "UNKNOWN_FILE", f"Unknown key file {name}.")
        try:
            data = shop.store.read_file(user_id, name)
        except CryptoError as exc:
            raise ClientError(404, "LOCAL_KEYS_NOT_FOUND", str(exc)) from exc
        headers = {"Content-Disposition": f'attachment; filename="{name}"'}
        return Response(content=data, media_type="application/octet-stream", headers=headers)

    @app.get("/api/accounts/{user_id}/balance")
    def balance(user_id: str) -> dict[str, Any]:
        return shop.check_balance(user_id)

    @app.post("/api/accounts/{user_id}/topup")
    def topup(user_id: str, body: TopupBody) -> dict[str, Any]:
        return shop.topup(user_id, body.amount)

    @app.post("/api/accounts/{user_id}/transact", status_code=201)
    def transact(user_id: str, body: TransactBody) -> dict[str, Any]:
        return shop.transact(user_id, body.product_id, body.quantity, body.discount_code_id or None)

    @app.get("/api/accounts/{user_id}/history")
    def history(user_id: str) -> dict[str, Any]:
        return shop.history(user_id)

    return app


app = create_app()
