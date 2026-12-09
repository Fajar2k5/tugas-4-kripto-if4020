import math
from collections.abc import Sequence
from dataclasses import dataclass

from .crypto import ClientCrypto, CryptoError


@dataclass(frozen=True)
class EncryptedBatch:
    quantities: str
    item_count: int
    vector_size: int


def encrypt_batch(
    crypto: ClientCrypto, quantities: Sequence[float], *, pad_to: int | None = None
) -> EncryptedBatch:
    count = len(quantities)
    size = count if pad_to is None else pad_to
    if not isinstance(size, int) or not 1 <= count <= size <= crypto.profile.slot_count:
        raise CryptoError(f"Require 1 <= item_count <= pad_to <= {crypto.profile.slot_count}.")
    values = [float(q) for q in quantities]
    if any(not math.isfinite(q) or q <= 0 for q in values):
        raise CryptoError("Batch quantities must be finite positive numbers.")
    return EncryptedBatch(crypto.encrypt_b64(values + [0.0] * (size - count)), count, size)


def decrypt_batch(crypto: ClientCrypto, bill: str, batch: EncryptedBatch) -> list[float]:
    values = crypto.decrypt_b64(bill)
    if len(values) != batch.vector_size:
        raise CryptoError("SIMD result length does not match the encrypted batch.")
    if any(not math.isfinite(v) for v in values):
        raise CryptoError("SIMD result contains a non-finite value.")
    return values[:batch.item_count]
