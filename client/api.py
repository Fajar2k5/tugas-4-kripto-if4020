from __future__ import annotations

from typing import Any

import httpx


class ServerError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class ServerAPI:
    """Thin HTTP wrapper around the store server REST API."""

    def __init__(
        self, base_url: str | None = None, *, http: httpx.Client | None = None, timeout: float = 120.0
    ) -> None:
        if http is None and base_url is None:
            raise ValueError("Either base_url or http must be provided.")
        self.http = http or httpx.Client(base_url=base_url, timeout=timeout)

    def close(self) -> None:
        self.http.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> dict:
        try:
            res = self.http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ServerError(503, "SERVER_UNREACHABLE", f"Cannot reach store server: {exc}") from exc
        try:
            body = res.json()
        except ValueError:
            body = {}
        if res.is_success:
            return body
        error = body.get("error", {}) if isinstance(body, dict) else {}
        raise ServerError(res.status_code, error.get("code", "HTTP_ERROR"), error.get("message", res.text[:200]))

    def health(self) -> dict:
        return self._request("GET", "/health")

    def activate(self, user_id: str, profile: str, public_context: str, balance: str) -> dict:
        payload = {"user_id": user_id, "profile": profile, "public_context": public_context, "balance": balance}
        return self._request("POST", "/activate", json=payload)

    def check_balance(self, user_id: str) -> dict:
        return self._request("GET", "/check-balance", params={"user_id": user_id})

    def topup(self, user_id: str, amount: str) -> dict:
        return self._request("POST", "/topup", json={"user_id": user_id, "amount": amount})

    def transact(
        self,
        user_id: str,
        product_id: str,
        discount_code_id: str | None,
        quantity: str,
        metadata: str,
        transaction_id: str | None = None,
    ) -> dict:
        payload = {
            "user_id": user_id,
            "product_id": product_id,
            "discount_code_id": discount_code_id,
            "quantity": quantity,
            "metadata": metadata,
        }
        if transaction_id:
            payload["transaction_id"] = transaction_id
        return self._request("POST", "/transact", json=payload)

    def get_transact(self, user_id: str) -> dict:
        return self._request("GET", "/get-transact", params={"user_id": user_id})

    def simd_quote(self, user_id: str, items: list[dict], quantities: str) -> dict:
        return self._request("POST", "/simd/quote", json={"user_id": user_id, "items": items, "quantities": quantities})
