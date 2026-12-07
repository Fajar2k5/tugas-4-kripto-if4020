from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import AppConfig

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    user_id            TEXT PRIMARY KEY,
    profile            TEXT NOT NULL,
    public_context_b64 TEXT NOT NULL,
    balance_b64        TEXT NOT NULL,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    product_id TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    unit_price REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS discount_codes (
    code_id      TEXT PRIMARY KEY,
    description  TEXT NOT NULL,
    percent      REAL NOT NULL,
    fixed_amount REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    seq              INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id   TEXT NOT NULL UNIQUE,
    user_id          TEXT NOT NULL REFERENCES accounts(user_id),
    product_id       TEXT NOT NULL,
    discount_code_id TEXT,
    metadata_b64     TEXT NOT NULL,
    bill_b64         TEXT NOT NULL,
    created_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_transactions_user_seq
    ON transactions(user_id, seq);
"""


class StoreDB:
    """Persistent SQLite storage (WAL mode) with explicit atomic transactions."""

    def __init__(self, db_path: Path | str, config: AppConfig) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).resolve().parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None gives manual control over BEGIN IMMEDIATE / COMMIT / ROLLBACK.
        self.conn = sqlite3.connect(self.db_path, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        if self.db_path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL;")
            self.conn.execute("PRAGMA synchronous = NORMAL;")
        self.conn.executescript(SCHEMA)
        self._seed_catalog(config)

    def _seed_catalog(self, config: AppConfig) -> None:
        with self.transaction():
            for p in config.products.values():
                self.conn.execute(
                    """
                    INSERT INTO products (product_id, name, unit_price)
                    VALUES (?, ?, ?)
                    ON CONFLICT(product_id) DO UPDATE SET name=excluded.name, unit_price=excluded.unit_price
                    """,
                    (p.product_id, p.name, p.unit_price),
                )
            for d in config.discounts.values():
                self.conn.execute(
                    """
                    INSERT INTO discount_codes (code_id, description, percent, fixed_amount)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(code_id) DO UPDATE SET
                        description=excluded.description,
                        percent=excluded.percent,
                        fixed_amount=excluded.fixed_amount
                    """,
                    (d.code_id, d.description, d.percent, d.fixed_amount),
                )

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.conn.execute("BEGIN IMMEDIATE;")
        try:
            yield
            self.conn.execute("COMMIT;")
        except Exception:
            self.conn.execute("ROLLBACK;")
            raise

    def close(self) -> None:
        self.conn.close()

    def count_accounts(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM accounts").fetchone()
        return int(row["n"])

    def get_account(self, user_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM accounts WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def insert_account(self, account: dict[str, Any]) -> bool:
        try:
            with self.transaction():
                self.conn.execute(
                    """
                    INSERT INTO accounts (user_id, profile, public_context_b64, balance_b64, created_at, updated_at)
                    VALUES (:user_id, :profile, :public_context_b64, :balance_b64, :created_at, :updated_at)
                    """,
                    account,
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def update_balance(self, user_id: str, balance_b64: str, updated_at: str) -> None:
        cur = self.conn.execute(
            "UPDATE accounts SET balance_b64 = ?, updated_at = ? WHERE user_id = ?",
            (balance_b64, updated_at, user_id),
        )
        if cur.rowcount != 1:
            raise RuntimeError("Failed to update account balance.")

    def get_product(self, product_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM products WHERE product_id = ?", (product_id,)).fetchone()
        return dict(row) if row else None

    def get_discount(self, code_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM discount_codes WHERE code_id = ?", (code_id,)).fetchone()
        return dict(row) if row else None

    def get_transaction(self, transaction_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM transactions WHERE transaction_id = ?", (transaction_id,)
        ).fetchone()
        return dict(row) if row else None

    def insert_transaction(self, tx: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO transactions (
                transaction_id, user_id, product_id, discount_code_id,
                metadata_b64, bill_b64, created_at
            ) VALUES (
                :transaction_id, :user_id, :product_id, :discount_code_id,
                :metadata_b64, :bill_b64, :created_at
            )
            """,
            tx,
        )

    def list_transactions(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT transaction_id, product_id, discount_code_id, metadata_b64, bill_b64, created_at
            FROM transactions
            WHERE user_id = ?
            ORDER BY seq ASC
            """,
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]
