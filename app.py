import os
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field


DB_PATH = os.getenv("LEDGER_DB", "tenant_ledger.db")
CURRENCIES = {"USD", "EUR", "GBP"}
TransactionType = Literal["deposit", "withdrawal", "fee", "transfer"]


def connect():
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    with connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS firms (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS clients (
                firm_id TEXT NOT NULL,
                reference TEXT NOT NULL,
                display_name TEXT,
                PRIMARY KEY (firm_id, reference),
                FOREIGN KEY (firm_id) REFERENCES firms(id)
            );
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                firm_id TEXT NOT NULL,
                client_reference TEXT NOT NULL,
                external_id TEXT NOT NULL,
                transaction_type TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                currency TEXT NOT NULL,
                occurred_on TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                corrected_id INTEGER,
                created_at TEXT NOT NULL,
                FOREIGN KEY (firm_id, client_reference) REFERENCES clients(firm_id, reference),
                FOREIGN KEY (firm_id) REFERENCES firms(id),
                FOREIGN KEY (corrected_id) REFERENCES transactions(id),
                UNIQUE (firm_id, external_id)
            );
            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                firm_id TEXT NOT NULL,
                action TEXT NOT NULL,
                actor TEXT NOT NULL,
                transaction_id INTEGER,
                details TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (firm_id) REFERENCES firms(id)
            );
            CREATE INDEX IF NOT EXISTS tx_client_date
                ON transactions(firm_id, client_reference, occurred_on);
            """
        )
        db.execute(
            "INSERT OR IGNORE INTO firms(id, name) VALUES (?, ?)",
            ("northbridge", "Northbridge Advisory"),
        )
        db.execute(
            "INSERT OR IGNORE INTO firms(id, name) VALUES (?, ?)",
            ("harbor", "Harbor Wealth"),
        )


init_db()


class TransactionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_reference: str = Field(min_length=1, max_length=128)
    external_id: str = Field(min_length=1, max_length=128)
    transaction_type: TransactionType
    amount_cents: int = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    occurred_on: date


class TransactionBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transactions: list[TransactionCreate]


class CorrectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    external_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=500)


app = FastAPI(title="Tenant Ledger", version="1.0")


def firm_id(x_firm_id: str | None = Header(default=None)) -> str:
    if not x_firm_id:
        raise HTTPException(status_code=400, detail="Missing X-Firm-ID")
    with connect() as db:
        firm = db.execute("SELECT id FROM firms WHERE id = ?", (x_firm_id,)).fetchone()
    if not firm:
        raise HTTPException(status_code=404, detail="Unknown firm")
    return x_firm_id


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def ensure_client(db, firm: str, reference: str):
    db.execute(
        "INSERT OR IGNORE INTO clients(firm_id, reference) VALUES (?, ?)",
        (firm, reference),
    )


def signed_amount(row):
    if row["transaction_type"] in ("withdrawal", "fee"):
        return -row["amount_cents"]
    return row["amount_cents"]


@app.post("/v1/transactions", status_code=201)
def create_transaction(
    payload: TransactionCreate,
    x_firm_id: str | None = Header(default=None),
    x_actor: str = Header(default="api"),
):
    firm = firm_id(x_firm_id)
    validation_error = validate_transaction(payload)
    if validation_error:
        raise HTTPException(status_code=422, detail=validation_error)

    try:
        with connect() as db:
            ensure_client(db, firm, payload.client_reference)
            cursor = db.execute(
                """
                INSERT INTO transactions
                (firm_id, client_reference, external_id, transaction_type,
                 amount_cents, currency, occurred_on, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    firm,
                    payload.client_reference,
                    payload.external_id,
                    payload.transaction_type,
                    payload.amount_cents,
                    payload.currency.upper(),
                    payload.occurred_on.isoformat(),
                    utc_now(),
                ),
            )
            transaction_id = cursor.lastrowid
            db.execute(
                """
                INSERT INTO audit_events
                (firm_id, action, actor, transaction_id, details, created_at)
                VALUES (?, 'create', ?, ?, 'Transaction created', ?)
                """,
                (firm, x_actor, transaction_id, utc_now()),
            )
        return {"id": transaction_id, "status": "created"}
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Duplicate external_id")


@app.post("/v1/transactions/bulk")
def create_bulk(
    payload: TransactionBatch,
    x_firm_id: str | None = Header(default=None),
    x_actor: str = Header(default="api"),
):
    firm = firm_id(x_firm_id)
    results = []

    for index, transaction in enumerate(payload.transactions):
        validation_error = validate_transaction(transaction)
        if validation_error:
            results.append({"index": index, "status": "rejected", "reason": validation_error})
            continue
        try:
            with connect() as db:
                ensure_client(db, firm, transaction.client_reference)
                cursor = db.execute(
                    """
                    INSERT INTO transactions
                    (firm_id, client_reference, external_id, transaction_type,
                     amount_cents, currency, occurred_on, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        firm,
                        transaction.client_reference,
                        transaction.external_id,
                        transaction.transaction_type,
                        transaction.amount_cents,
                        transaction.currency.upper(),
                        transaction.occurred_on.isoformat(),
                        utc_now(),
                    ),
                )
                transaction_id = cursor.lastrowid
                db.execute(
                    """
                    INSERT INTO audit_events
                    (firm_id, action, actor, transaction_id, details, created_at)
                    VALUES (?, 'create', ?, ?, 'Bulk transaction created', ?)
                    """,
                    (firm, x_actor, transaction_id, utc_now()),
                )
            results.append({"index": index, "status": "created", "id": transaction_id})
        except sqlite3.IntegrityError:
            results.append({"index": index, "status": "rejected", "reason": "Duplicate external_id"})

    accepted = sum(result["status"] == "created" for result in results)
    return {"accepted": accepted, "rejected": len(results) - accepted, "results": results}


def validate_transaction(transaction: TransactionCreate):
    if transaction.currency.upper() not in CURRENCIES:
        return "Unknown currency"
    if transaction.occurred_on > date.today():
        return "Future transaction date"
    return None


@app.get("/v1/clients/{client_reference}/balance")
def balance(
    client_reference: str,
    as_of: date | None = Query(default=None),
    currency: str = Query(default="USD", min_length=3, max_length=3),
    x_firm_id: str | None = Header(default=None),
):
    firm = firm_id(x_firm_id)
    cutoff = as_of.isoformat() if as_of else "9999-12-31"
    with connect() as db:
        rows = db.execute(
            """
            SELECT transaction_type, amount_cents
            FROM transactions
            WHERE firm_id = ? AND client_reference = ? AND currency = ?
              AND status = 'active' AND occurred_on <= ?
            """,
            (firm, client_reference, currency.upper(), cutoff),
        ).fetchall()
    total = sum(signed_amount(row) for row in rows)
    return {"firm_id": firm, "client_reference": client_reference, "currency": currency.upper(),
            "as_of": cutoff, "balance_cents": total}


@app.get("/v1/clients/{client_reference}/history")
def history(
    client_reference: str,
    x_firm_id: str | None = Header(default=None),
):
    firm = firm_id(x_firm_id)
    with connect() as db:
        rows = db.execute(
            """
            SELECT id, external_id, transaction_type, amount_cents, currency,
                   occurred_on, status, corrected_id, created_at
            FROM transactions
            WHERE firm_id = ? AND client_reference = ?
            ORDER BY occurred_on DESC, id DESC
            """,
            (firm, client_reference),
        ).fetchall()
    return {"transactions": [dict(row) for row in rows]}


@app.post("/v1/transactions/{transaction_id}/correction")
def correct_transaction(
    transaction_id: int,
    payload: CorrectionCreate,
    x_firm_id: str | None = Header(default=None),
    x_actor: str = Header(default="api"),
):
    firm = firm_id(x_firm_id)
    with connect() as db:
        original = db.execute(
            "SELECT * FROM transactions WHERE id = ? AND firm_id = ?",
            (transaction_id, firm),
        ).fetchone()
        if not original:
            raise HTTPException(status_code=404, detail="Transaction not found")
        if original["status"] != "active":
            raise HTTPException(status_code=409, detail="Transaction already corrected")

        cursor = db.execute(
            """
            INSERT INTO transactions
            (firm_id, client_reference, external_id, transaction_type,
             amount_cents, currency, occurred_on, status, corrected_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'reversal', ?, ?)
            """,
            (
                firm,
                original["client_reference"],
                payload.external_id,
                original["transaction_type"],
                original["amount_cents"],
                original["currency"],
                original["occurred_on"],
                transaction_id,
                utc_now(),
            ),
        )
        correction_id = cursor.lastrowid
        db.execute("UPDATE transactions SET status = 'reversed' WHERE id = ?", (transaction_id,))
        db.execute(
            """
            INSERT INTO audit_events
            (firm_id, action, actor, transaction_id, details, created_at)
            VALUES (?, 'correction', ?, ?, ?, ?)
            """,
            (firm, x_actor, transaction_id, payload.reason, utc_now()),
        )
    return {"id": correction_id, "status": "created", "reverses": transaction_id}


@app.get("/v1/clients/{client_reference}/summary")
def monthly_summary(
    client_reference: str,
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    currency: str = Query(default="USD", min_length=3, max_length=3),
    x_firm_id: str | None = Header(default=None),
):
    firm = firm_id(x_firm_id)
    start = f"{year:04d}-{month:02d}-01"
    if month == 12:
        end = f"{year + 1:04d}-01-01"
    else:
        end = f"{year:04d}-{month + 1:02d}-01"

    with connect() as db:
        rows = db.execute(
            """
            SELECT transaction_type, amount_cents
            FROM transactions
            WHERE firm_id = ? AND client_reference = ? AND currency = ?
              AND status = 'active' AND occurred_on >= ? AND occurred_on < ?
            """,
            (firm, client_reference, currency.upper(), start, end),
        ).fetchall()

    summary = {kind: 0 for kind in ("deposit", "withdrawal", "fee", "transfer")}
    for row in rows:
        summary[row["transaction_type"]] += row["amount_cents"]
    net = sum(signed_amount(row) for row in rows)
    return {"period": f"{year:04d}-{month:02d}", "currency": currency.upper(),
            "summary": summary, "net_change_cents": net}


@app.get("/v1/audit")
def audit(
    x_firm_id: str | None = Header(default=None),
):
    firm = firm_id(x_firm_id)
    with connect() as db:
        rows = db.execute(
            """
            SELECT id, action, actor, transaction_id, details, created_at
            FROM audit_events WHERE firm_id = ? ORDER BY id DESC
            """,
            (firm,),
        ).fetchall()
    return {"events": [dict(row) for row in rows]}
