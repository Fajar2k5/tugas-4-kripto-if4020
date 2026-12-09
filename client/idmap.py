from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass

NO_DISCOUNT = "NONE"


@dataclass(frozen=True)
class Recovered:
    raw: float
    value: int | None
    label: str | None
    ok: bool

    def to_dict(self) -> dict:
        return asdict(self)


class IdMap:
    """Maps string IDs to small integers so they survive CKKS approximation."""

    def __init__(self, products: dict[str, int], discounts: dict[str, int], tolerance: float) -> None:
        if not 0 < tolerance < 0.5:
            raise ValueError("recovery_tolerance must be in (0, 0.5).")
        if NO_DISCOUNT not in discounts:
            raise ValueError(f'discount_codes must define "{NO_DISCOUNT}".')
        for name, table in (("products", products), ("discount_codes", discounts)):
            if len(set(table.values())) != len(table):
                raise ValueError(f"{name} integer IDs must be unique.")
        self.products = dict(products)
        self.discounts = dict(discounts)
        self.tolerance = tolerance
        self._product_by_int = {v: k for k, v in products.items()}
        self._discount_by_int = {v: k for k, v in discounts.items()}

    @classmethod
    def from_dict(cls, raw: dict) -> IdMap:
        return cls(
            products={k: int(v) for k, v in raw["products"].items()},
            discounts={k: int(v) for k, v in raw["discount_codes"].items()},
            tolerance=float(raw["recovery_tolerance"]),
        )

    def check_covers(self, product_ids: Iterable[str], discount_ids: Iterable[str]) -> None:
        missing = [p for p in product_ids if p not in self.products]
        missing += [d for d in discount_ids if d not in self.discounts]
        if missing:
            raise ValueError(f"id-map.json is missing entries for: {', '.join(missing)}")

    def encode_metadata(self, product_id: str, quantity: int, discount_code_id: str | None) -> list[float]:
        return [
            float(self.products[product_id]),
            float(quantity),
            float(self.discounts[discount_code_id or NO_DISCOUNT]),
        ]

    def _recover(self, raw: float, table: dict[int, str] | None) -> Recovered:
        if not math.isfinite(raw):
            return Recovered(raw, None, None, False)
        nearest = round(raw)
        within = abs(raw - nearest) <= self.tolerance
        if table is None:
            ok = within and nearest >= 1
            return Recovered(raw, nearest if ok else None, str(nearest) if ok else None, ok)
        label = table.get(nearest) if within else None
        return Recovered(raw, nearest if label else None, label, label is not None)

    def decode_metadata(self, values: Sequence[float]) -> dict[str, Recovered]:
        if len(values) < 3:
            raise ValueError("metadata vector must contain 3 values.")
        product, quantity, discount = values[:3]
        return {
            "product": self._recover(product, self._product_by_int),
            "quantity": self._recover(quantity, None),
            "discount": self._recover(discount, self._discount_by_int),
        }
