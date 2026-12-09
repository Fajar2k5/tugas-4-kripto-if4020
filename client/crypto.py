from __future__ import annotations

import base64
import binascii
from collections.abc import Sequence
from dataclasses import dataclass

import tenseal as ts

from .config import Profile

PARAMS_FILE = "params.bin"
SECRET_FILE = "secret.key"
PUBLIC_FILE = "public.key"
RELIN_FILE = "relin.key"
KEY_FILES = (PARAMS_FILE, SECRET_FILE, PUBLIC_FILE, RELIN_FILE)

PROBE_VALUES = (1.25, -3.5, 7.0)
PROBE_TOLERANCE = 1e-2


class CryptoError(Exception):
    pass


def b64encode(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def b64decode(value: str) -> bytes:
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError) as exc:
        raise CryptoError("Value is not valid Base64.") from exc


def _serialize(ctx: ts.Context, *, public: bool = False, secret: bool = False, relin: bool = False) -> bytes:
    return ctx.serialize(
        save_public_key=public,
        save_secret_key=secret,
        save_galois_keys=False,
        save_relin_keys=relin,
    )


def _new_context(profile: Profile) -> ts.Context:
    ctx = ts.context(
        ts.SCHEME_TYPE.CKKS,
        poly_modulus_degree=profile.poly_modulus_degree,
        coeff_mod_bit_sizes=list(profile.coeff_mod_bit_sizes),
    )
    ctx.global_scale = profile.scale
    return ctx


def params_blob(profile: Profile) -> bytes:
    """Keyless TenSEAL context; deterministic for a given profile."""
    return _serialize(_new_context(profile))


def detect_profile(params: bytes, profiles: dict[str, Profile]) -> Profile:
    for profile in profiles.values():
        if params_blob(profile) == params:
            return profile
    raise CryptoError("params.bin does not match any configured CKKS profile.")


@dataclass(frozen=True)
class KeyBundle:
    params: bytes
    secret: bytes
    public: bytes
    relin: bytes

    def as_files(self) -> dict[str, bytes]:
        return {
            PARAMS_FILE: self.params,
            SECRET_FILE: self.secret,
            PUBLIC_FILE: self.public,
            RELIN_FILE: self.relin,
        }

    @classmethod
    def from_files(cls, files: dict[str, bytes]) -> KeyBundle:
        missing = [name for name in KEY_FILES if not files.get(name)]
        if missing:
            raise CryptoError(f"Missing key files: {', '.join(missing)}")
        return cls(
            params=files[PARAMS_FILE],
            secret=files[SECRET_FILE],
            public=files[PUBLIC_FILE],
            relin=files[RELIN_FILE],
        )


def _load_context(blob: bytes, name: str) -> ts.Context:
    try:
        return ts.context_from(blob)
    except Exception as exc:
        raise CryptoError(f"{name} is not a valid TenSEAL context.") from exc


class ClientCrypto:
    """
    Client-side CKKS operations for one account.

    TenSEAL bundles keys inside a context object, so each key file is a context
    holding exactly one key. Encryption uses the pk-only context and decryption
    uses the sk-only context; rk is only exported for the server.
    """

    def __init__(self, profile: Profile, bundle: KeyBundle, *, verify: bool = True) -> None:
        self.profile = profile
        self.bundle = bundle
        self._enc = _load_context(bundle.public, PUBLIC_FILE)
        self._dec = _load_context(bundle.secret, SECRET_FILE)
        if verify:
            self._verify()

    @classmethod
    def generate(cls, profile: Profile) -> tuple[ClientCrypto, bytes]:
        """Generate sk, pk, rk. Returns the crypto object and the public context (pk + rk) for the server."""
        ctx = _new_context(profile)
        ctx.generate_relin_keys()
        bundle = KeyBundle(
            params=_serialize(ctx),
            secret=_serialize(ctx, secret=True),
            public=_serialize(ctx, public=True),
            relin=_serialize(ctx, relin=True),
        )
        public_context = _serialize(ctx, public=True, relin=True)
        return cls(profile, bundle, verify=False), public_context

    def _verify(self) -> None:
        relin_ctx = _load_context(self.bundle.relin, RELIN_FILE)
        checks = (
            (self._dec, SECRET_FILE, self._dec.has_secret_key()),
            (self._enc, PUBLIC_FILE, self._enc.has_public_key() and not self._enc.has_secret_key()),
            (relin_ctx, RELIN_FILE, relin_ctx.has_relin_keys() and not relin_ctx.has_secret_key()),
        )
        for ctx, name, has_expected_key in checks:
            if not has_expected_key:
                raise CryptoError(f"{name} does not contain the expected key.")
            if _serialize(ctx) != self.bundle.params:
                raise CryptoError(f"{name} parameters differ from {PARAMS_FILE}.")
        if self.bundle.params != params_blob(self.profile):
            raise CryptoError(f"{PARAMS_FILE} does not match profile '{self.profile.name}'.")

        probe = ts.ckks_vector(self._enc, list(PROBE_VALUES))
        if not self._close(self._decrypt_vector(probe), PROBE_VALUES):
            raise CryptoError("public.key and secret.key are not from the same key pair.")

        squared = ts.ckks_vector_from(relin_ctx, probe.serialize())
        squared = squared * squared
        if not self._close(self._decrypt_vector(squared), [v * v for v in PROBE_VALUES]):
            raise CryptoError("relin.key does not belong to this key pair.")

    @staticmethod
    def _close(actual: Sequence[float], expected: Sequence[float]) -> bool:
        return all(abs(a - e) <= PROBE_TOLERANCE for a, e in zip(actual, expected, strict=True))

    def _decrypt_vector(self, vec: ts.CKKSVector) -> list[float]:
        return ts.ckks_vector_from(self._dec, vec.serialize()).decrypt()

    def encrypt(self, values: float | Sequence[float]) -> bytes:
        plain = [float(values)] if isinstance(values, (int, float)) else [float(v) for v in values]
        if not plain or len(plain) > self.profile.slot_count:
            raise CryptoError(f"Vector length must be between 1 and {self.profile.slot_count}.")
        return ts.ckks_vector(self._enc, plain).serialize()

    def encrypt_b64(self, values: float | Sequence[float]) -> str:
        return b64encode(self.encrypt(values))

    def decrypt(self, data: bytes) -> list[float]:
        try:
            vec = ts.ckks_vector_from(self._dec, data)
            return [float(v) for v in vec.decrypt()]
        except Exception as exc:
            raise CryptoError("Ciphertext cannot be decrypted with this account's secret key.") from exc

    def decrypt_b64(self, value: str) -> list[float]:
        return self.decrypt(b64decode(value))

    def decrypt_scalar_b64(self, value: str) -> float:
        return self.decrypt_b64(value)[0]
