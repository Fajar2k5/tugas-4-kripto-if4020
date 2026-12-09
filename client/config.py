from __future__ import annotations

import json
import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .idmap import IdMap

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SERVER_URL = "http://127.0.0.1:8000"
TRANSACT_DEPTH = 2


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    poly_modulus_degree: int
    coeff_mod_bit_sizes: tuple[int, ...]
    scale_bits: int

    @property
    def scale(self) -> float:
        return float(2**self.scale_bits)

    @property
    def slot_count(self) -> int:
        return self.poly_modulus_degree // 2

    @property
    def max_magnitude(self) -> float:
        """Largest |value| that still decodes correctly at the level reached after Transact's two rescales."""
        data_primes = self.coeff_mod_bit_sizes[:-1]
        remaining_bits = sum(data_primes[: len(data_primes) - TRANSACT_DEPTH])
        return float(2 ** (remaining_bits - self.scale_bits - 1))

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "poly_modulus_degree": self.poly_modulus_degree,
            "coeff_mod_bit_sizes": list(self.coeff_mod_bit_sizes),
            "scale_bits": self.scale_bits,
            "slot_count": self.slot_count,
            "max_magnitude": self.max_magnitude,
        }


@dataclass(frozen=True)
class Product:
    product_id: str
    name: str
    unit_price: Decimal


@dataclass(frozen=True)
class Discount:
    code_id: str
    description: str
    percent: Decimal
    fixed_amount: Decimal


@dataclass(frozen=True)
class Settings:
    server_url: str
    data_dir: Path
    profiles: dict[str, Profile]
    products: dict[str, Product]
    discounts: dict[str, Discount]
    id_map: IdMap

    def catalog_dict(self) -> dict:
        return {
            "products": [
                {"product_id": p.product_id, "name": p.name, "unit_price": float(p.unit_price)}
                for p in self.products.values()
            ],
            "discount_codes": [
                {
                    "code_id": d.code_id,
                    "description": d.description,
                    "percent": float(d.percent),
                    "fixed_amount": float(d.fixed_amount),
                }
                for d in self.discounts.values()
            ],
        }

    def reference_bill(self, product_id: str, quantity: Decimal | int, discount_code_id: str | None) -> Decimal:
        """Plaintext reference t = p * q * (1 - d) - k, computed only on the trusted client."""
        product = self.products[product_id]
        percent, fixed = Decimal(0), Decimal(0)
        if discount_code_id is not None:
            discount = self.discounts[discount_code_id]
            percent, fixed = discount.percent, discount.fixed_amount
        return product.unit_price * Decimal(quantity) * (1 - percent) - fixed


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_settings(
    *,
    config_dir: Path | str | None = None,
    data_dir: Path | str | None = None,
    server_url: str | None = None,
) -> Settings:
    base = Path(config_dir or os.environ.get("CONFIG_DIR", ROOT_DIR / "config"))
    profiles_raw = _read_json(base / "ckks-profiles.json")["profiles"]
    catalog_raw = _read_json(base / "catalog.json")
    id_map_raw = _read_json(base / "id-map.json")

    profiles = {
        name: Profile(
            name=name,
            description=spec.get("description", ""),
            poly_modulus_degree=int(spec["poly_modulus_degree"]),
            coeff_mod_bit_sizes=tuple(int(b) for b in spec["coeff_mod_bit_sizes"]),
            scale_bits=int(spec["scale_bits"]),
        )
        for name, spec in profiles_raw.items()
    }
    products = {
        item["product_id"]: Product(
            product_id=item["product_id"],
            name=item["name"],
            unit_price=Decimal(str(item["unit_price"])),
        )
        for item in catalog_raw.get("products", [])
    }
    discounts = {
        item["code_id"]: Discount(
            code_id=item["code_id"],
            description=item.get("description", ""),
            percent=Decimal(str(item.get("percent", 0))),
            fixed_amount=Decimal(str(item.get("fixed_amount", 0))),
        )
        for item in catalog_raw.get("discount_codes", [])
    }
    id_map = IdMap.from_dict(id_map_raw)
    id_map.check_covers(products.keys(), discounts.keys())

    return Settings(
        server_url=(server_url or os.environ.get("SERVER_URL", DEFAULT_SERVER_URL)).rstrip("/"),
        data_dir=Path(data_dir or os.environ.get("CLIENT_DATA_DIR", ROOT_DIR / "client_data")),
        profiles=profiles,
        products=products,
        discounts=discounts,
        id_map=id_map,
    )
