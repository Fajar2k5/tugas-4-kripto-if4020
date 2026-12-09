"""Canonical RFC 4648 Base64 for non-empty TenSEAL binary artifacts."""

import base64
import binascii

MAX_BLOB_BYTES = 48 * 1024 * 1024


def encode_b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def decode_b64(value: str, max_bytes: int = MAX_BLOB_BYTES) -> bytes:
    if not isinstance(value, str) or not value or len(value) % 4:
        raise ValueError("Value is not canonical RFC 4648 Base64.")
    if len(value) > 4 * ((max_bytes + 2) // 3):
        raise ValueError("Value exceeds maximum serialized size.")
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError) as exc:
        raise ValueError("Value is not canonical RFC 4648 Base64.") from exc
    if not raw or encode_b64(raw) != value:
        raise ValueError("Value is not canonical RFC 4648 Base64.")
    if len(raw) > max_bytes:
        raise ValueError("Value exceeds maximum serialized size.")
    return raw
