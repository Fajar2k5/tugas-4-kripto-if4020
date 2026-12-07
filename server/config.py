from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

ROOT_DIR = Path(__file__).resolve().parent.parent


class ProfileConfig(BaseModel):
    name: str
    description: str = ""
    poly_modulus_degree: int = Field(ge=4096, le=65536)
    coeff_mod_bit_sizes: list[int] = Field(min_length=4)
    scale_bits: int = Field(ge=20, le=60)
    security_level: Literal["tc128"] = "tc128"

    @property
    def scale(self) -> float:
        return float(2**self.scale_bits)

    @property
    def slot_count(self) -> int:
        return self.poly_modulus_degree // 2

    @property
    def multiplicative_depth(self) -> int:
        return max(0, len(self.coeff_mod_bit_sizes) - 2)

    def to_public_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "poly_modulus_degree": self.poly_modulus_degree,
            "coeff_mod_bit_sizes": self.coeff_mod_bit_sizes,
            "scale_bits": self.scale_bits,
            "scale": self.scale,
            "security_level": self.security_level,
            "slot_count": self.slot_count,
            "multiplicative_depth": self.multiplicative_depth,
        }


class ProductConfig(BaseModel):
    product_id: str
    name: str
    unit_price: float = Field(ge=0)


class DiscountConfig(BaseModel):
    code_id: str
    description: str = ""
    percent: float = Field(default=0.0, ge=0.0, le=1.0)
    fixed_amount: float = Field(default=0.0, ge=0.0)


class AppConfig(BaseModel):
    profiles: dict[str, ProfileConfig]
    products: dict[str, ProductConfig]
    discounts: dict[str, DiscountConfig]


def load_config(config_dir: Path | str | None = None) -> AppConfig:
    base = Path(config_dir or os.environ.get("CONFIG_DIR", ROOT_DIR / "config"))
    profiles_raw = json.loads((base / "ckks-profiles.json").read_text(encoding="utf-8"))
    catalog_raw = json.loads((base / "catalog.json").read_text(encoding="utf-8"))

    profiles = {
        name: ProfileConfig(name=name, **spec)
        for name, spec in profiles_raw.get("profiles", {}).items()
    }
    if not profiles:
        raise ValueError("At least one CKKS profile must be configured.")

    products = {
        item["product_id"]: ProductConfig(**item)
        for item in catalog_raw.get("products", [])
    }
    discounts = {
        item["code_id"]: DiscountConfig(**item)
        for item in catalog_raw.get("discount_codes", [])
    }
    return AppConfig(profiles=profiles, products=products, discounts=discounts)
