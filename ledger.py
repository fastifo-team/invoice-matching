"""Suppliers, orders and invoices, in one SQLite file. Amounts are stored as exact text, never as floats."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Callable

import einvoice
import matching
import payments
from einvoice import Invoice, Line, Unreadable
from matching import Facts, OrderLine, Supplier

SCHEMA = """
CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    vat_id TEXT NOT NULL UNIQUE,
    iban TEXT NOT NULL,
    phone TEXT NOT NULL,
    email TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    number TEXT PRIMARY KEY,
    supplier_id INTEGER NOT NULL REFERENCES suppliers (id),
    day TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS order_lines (
    id INTEGER PRIMARY KEY,
    order_number TEXT NOT NULL REFERENCES orders (number),
    label TEXT NOT NULL,
    code TEXT NOT NULL,
    ordered TEXT NOT NULL,
    received TEXT NOT NULL,
    price TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, file BLOB NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY,
    fingerprint TEXT NOT NULL UNIQUE,  -- the same file sent twice stays one invoice
    file_name TEXT NOT NULL,
    file BLOB NOT NULL,
    data TEXT NOT NULL,  -- what was read, as it was read
    vat_id TEXT NOT NULL,  -- these two find the other invoices of the same supplier
    supplier_key TEXT NOT NULL,
    order_number TEXT NOT NULL,  -- the one on the invoice, or the one a person has linked
    received_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'accepted', 'refused', 'sent')),
    run_id INTEGER REFERENCES runs (id)
);
CREATE INDEX IF NOT EXISTS by_vat_id ON invoices (vat_id);
CREATE INDEX IF NOT EXISTS by_supplier ON invoices (supplier_key);
CREATE INDEX IF NOT EXISTS by_order ON invoices (order_number);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    at TEXT NOT NULL,
    what TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TRIGGER IF NOT EXISTS events_stay BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'history'); END;
CREATE TRIGGER IF NOT EXISTS events_remain BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'history'); END;
"""


class NotAllowed(Exception):
    """The argument is the key of a text."""


@dataclasses.dataclass
class Entry:
    """An invoice with its checks, made again each time: goods may have arrived since."""

    id: int
    status: str
    received_at: str
    file_name: str
    run_id: int | None
    invoice: Invoice
    supplier: Supplier | None
    checks: list[matching.Check]

    @property
    def verdict(self) -> str:
        return matching.verdict(self.checks)

    @property
    def excess(self) -> Decimal:
        return matching.excess(self.checks)

    @property
    def bank_changed(self) -> bool:
        return any(c.name == "bank" and c.result == "changed" for c in self.checks)

    @property
    def can_be_accepted(self) -> bool:
        """A copy, an unknown supplier or an account that cannot exist are never paid. A new account can be confirmed."""
        return all(c.level != matching.BLOCK or (c.name, c.result) == ("bank", "changed") for c in self.checks)


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(f"BEGIN IMMEDIATE; {SCHEMA} COMMIT;")


@contextmanager
def transaction(conn: sqlite3.Connection):
    """All or nothing, and one writer at a time."""
    if conn.in_transaction:  # part of a larger one
        yield
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


# ---------------------------------------------------------------- receiving

Reader = Callable[[bytes], Invoice]


def receive(conn: sqlite3.Connection, content: bytes, name: str, now: datetime, ai: Reader | None = None) -> tuple[int, bool]:
    """Read an invoice and check it. Gives its number, and whether it is new. Raises Unreadable."""
    fingerprint = hashlib.sha256(content).hexdigest()
    known = conn.execute("SELECT id FROM invoices WHERE fingerprint = ?", (fingerprint,)).fetchone()
    if known:
        return known["id"], False
    try:
        invoice = einvoice.read(content)
    except Unreadable as problem:
        if not ai or problem.args[0] != "file.no_data":
            raise
        invoice = ai(content)  # a PDF for people only: the one case where something has to be guessed
    with transaction(conn):
        row = conn.execute(
            "INSERT INTO invoices (fingerprint, file_name, file, data, vat_id, supplier_key, order_number, received_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (fingerprint) DO NOTHING RETURNING id",
            (fingerprint, name, content, pack(invoice), invoice.vat_id, _plain(invoice.supplier), invoice.order, _stamp(now)),
        ).fetchone()
        if row is None:  # the same file, sent at the same moment by someone else
            return conn.execute("SELECT id FROM invoices WHERE fingerprint = ?", (fingerprint,)).fetchone()["id"], False
        _write(conn, row["id"], now, "received")
        _accept_if_ready(conn, row["id"], now)
    return row["id"], True


def _accept_if_ready(conn: sqlite3.Connection, invoice_id: int, now: datetime) -> None:
    if get(conn, invoice_id).verdict == "ready":
        conn.execute("UPDATE invoices SET status = 'accepted' WHERE id = ?", (invoice_id,))
        _write(conn, invoice_id, now, "automatic")


# ---------------------------------------------------------------- reading back


def get(conn: sqlite3.Connection, invoice_id: int) -> Entry | None:
    row = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    return _entry(conn, row) if row else None


def entries(conn: sqlite3.Connection, *statuses: str) -> list[Entry]:
    marks = ", ".join("?" * len(statuses))
    rows = conn.execute(f"SELECT * FROM invoices WHERE status IN ({marks}) ORDER BY id DESC", statuses)
    return [_entry(conn, row) for row in rows.fetchall()]


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    return dict(tuple(row) for row in conn.execute("SELECT status, COUNT(*) FROM invoices GROUP BY status"))


def original(conn: sqlite3.Connection, invoice_id: int) -> tuple[bytes, str]:
    return tuple(conn.execute("SELECT file, file_name FROM invoices WHERE id = ?", (invoice_id,)).fetchone())


def history(conn: sqlite3.Connection, invoice_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM events WHERE invoice_id = ? ORDER BY id", (invoice_id,)).fetchall()


def _entry(conn: sqlite3.Connection, row: sqlite3.Row) -> Entry:
    invoice = _invoice(row)
    facts = gather(conn, row["id"], invoice)
    return Entry(row["id"], row["status"], row["received_at"], row["file_name"], row["run_id"], invoice,
                 facts.supplier, matching.check(invoice, facts))


def _invoice(row: sqlite3.Row) -> Invoice:
    invoice = unpack(row["data"])
    invoice.order = row["order_number"]
    return invoice


def gather(conn: sqlite3.Connection, invoice_id: int, invoice: Invoice) -> Facts:
    """Everything the company knows about this invoice. Only the invoices that came before it count."""
    facts = Facts(supplier=_supplier(conn, invoice))
    same_supplier = conn.execute(
        "SELECT * FROM invoices WHERE id < ? AND status <> 'refused' AND (vat_id = ? OR supplier_key = ?) ORDER BY id",
        (invoice_id, invoice.vat_id or "none", _plain(invoice.supplier)),
    )
    for row in same_supplier:
        other = _invoice(row)
        same_number = _plain(other.number) == _plain(invoice.number)
        if same_number or (other.total, other.day) == (invoice.total, invoice.day):
            facts.twin = (row["id"], other.number, other.day)
            # Some suppliers start again at number 1 every year.
            facts.twin_is_exact = same_number and abs((other.day - invoice.day).days) < 365
            if facts.twin_is_exact:
                break
    order = conn.execute("SELECT * FROM orders WHERE number = ?", (invoice.order,)).fetchone()
    if order:
        facts.order_found, facts.order_supplier_id = True, order["supplier_id"]
        facts.order_lines = _order_lines(conn, invoice.order, invoice_id)
    elif not invoice.order and facts.supplier:
        for row in conn.execute("SELECT number FROM orders WHERE supplier_id = ? ORDER BY day DESC", (facts.supplier.id,)):
            lines = _order_lines(conn, row["number"], invoice_id)
            if all(c.level == matching.OK for c in matching.compare_lines(invoice.lines, lines)):
                facts.suggestion = row["number"]
                break
    return facts


def _order_lines(conn: sqlite3.Connection, number: str, before: int) -> list[OrderLine]:
    """What was ordered, with what the invoices received before this one already ask for."""
    lines = [
        OrderLine(row["id"], row["label"], row["code"], *(Decimal(row[k]) for k in ("ordered", "received", "price")))
        for row in conn.execute("SELECT * FROM order_lines WHERE order_number = ? ORDER BY id", (number,))
    ]
    earlier = conn.execute(
        "SELECT * FROM invoices WHERE order_number = ? AND id < ? AND status <> 'refused'", (number, before))
    for other in map(_invoice, earlier):
        for line, ordered in zip(other.lines, matching.pair(other.lines, lines)):
            if ordered:
                ordered.invoiced += line.quantity
    return lines


def _supplier(conn: sqlite3.Connection, invoice: Invoice) -> Supplier | None:
    row = conn.execute("SELECT * FROM suppliers WHERE vat_id = ?", (invoice.vat_id,)).fetchone()
    return Supplier(**row) if row else None


def _plain(text: str) -> str:
    """F-2026-118, F2026/118 and f 2026 118 are the same number."""
    return re.sub(r"[\W_]+", "", text).upper()


# ---------------------------------------------------------------- deciding


def link(conn: sqlite3.Connection, invoice_id: int, order_number: str, now: datetime) -> None:
    """Say which order an invoice belongs to. If everything then agrees, it can be paid."""
    with transaction(conn):
        entry = _open_entry(conn, invoice_id)
        if entry.invoice.order or not conn.execute("SELECT 1 FROM orders WHERE number = ?", (order_number,)).fetchone():
            raise NotAllowed("error.order")
        conn.execute("UPDATE invoices SET order_number = ? WHERE id = ?", (order_number, invoice_id))
        _write(conn, invoice_id, now, "linked", order_number)
        _accept_if_ready(conn, invoice_id, now)


def accept(conn: sqlite3.Connection, invoice_id: int, note: str, called: bool, now: datetime) -> None:
    with transaction(conn):
        entry = _open_entry(conn, invoice_id)
        if not entry.can_be_accepted:
            raise NotAllowed("error.blocked")
        if entry.bank_changed and not called:
            raise NotAllowed("error.call")
        if entry.verdict != "ready" and not note.strip():
            raise NotAllowed("error.note")
        conn.execute("UPDATE invoices SET status = 'accepted' WHERE id = ?", (invoice_id,))
        _write(conn, invoice_id, now, "accepted", note.strip())
        if entry.bank_changed:
            conn.execute("UPDATE suppliers SET iban = ? WHERE id = ?", (entry.invoice.iban, entry.supplier.id))
            _write(conn, invoice_id, now, "account", entry.supplier.iban)


def refuse(conn: sqlite3.Connection, invoice_id: int, note: str, now: datetime) -> None:
    with transaction(conn):
        _open_entry(conn, invoice_id)
        if not note.strip():
            raise NotAllowed("error.note")
        conn.execute("UPDATE invoices SET status = 'refused' WHERE id = ?", (invoice_id,))
        _write(conn, invoice_id, now, "refused", note.strip())


def reopen(conn: sqlite3.Connection, invoice_id: int, now: datetime) -> None:
    """Change one's mind, as long as the payment has not left."""
    with transaction(conn):
        entry, last = get(conn, invoice_id), history(conn, invoice_id)[-1]
        if last["what"] == "account":  # this decision had changed the supplier's account: put the former one back
            conn.execute("UPDATE suppliers SET iban = ? WHERE id = ? AND iban = ?",
                         (last["note"], entry.supplier.id, entry.invoice.iban))
        changed = conn.execute(
            "UPDATE invoices SET status = 'open' WHERE id = ? AND status IN ('accepted', 'refused')", (invoice_id,)
        ).rowcount
        if not changed:
            raise NotAllowed("error.moved")
        _write(conn, invoice_id, now, "reopened")


def prepare_run(conn: sqlite3.Connection, payer: str, account: str, now: datetime) -> int:
    """Put every accepted invoice in one payment file. None can ever be in two files."""
    with transaction(conn):
        accepted = entries(conn, "accepted")
        # The supplier's account may have changed since the invoice was accepted: last look before the money leaves.
        for entry in [e for e in accepted if e.bank_changed]:
            conn.execute("UPDATE invoices SET status = 'open' WHERE id = ?", (entry.id,))
            _write(conn, entry.id, now, "held")
            accepted.remove(entry)
        if accepted:
            run_id = conn.execute("INSERT INTO runs (created_at) VALUES (?) RETURNING id", (_stamp(now),)).fetchone()["id"]
        for entry in accepted:
            conn.execute("UPDATE invoices SET status = 'sent', run_id = ? WHERE id = ?", (run_id, entry.id))
            _write(conn, entry.id, now, "sent", str(run_id))
        if accepted:  # the file is kept as it was given to the bank
            content = payments.write(run_id, now, payer, account, [_transfer(entry, now) for entry in accepted])
            conn.execute("UPDATE runs SET file = ? WHERE id = ?", (content, run_id))
    if not accepted:
        raise NotAllowed("error.nothing")
    return run_id


@dataclasses.dataclass
class Run:
    id: int
    created_at: str
    count: int
    total: Decimal


def runs(conn: sqlite3.Connection) -> list[Run]:
    found = []
    for run in conn.execute("SELECT id, created_at FROM runs ORDER BY id DESC").fetchall():
        rows = conn.execute("SELECT data FROM invoices WHERE run_id = ?", (run["id"],))
        amounts = [unpack(row["data"]).payable for row in rows]
        found.append(Run(run["id"], run["created_at"], len(amounts), sum(amounts, Decimal(0))))
    return found


def run_file(conn: sqlite3.Connection, run_id: int) -> bytes | None:
    row = conn.execute("SELECT file FROM runs WHERE id = ?", (run_id,)).fetchone()
    return row["file"] if row else None


def _transfer(entry: Entry, now: datetime) -> payments.Transfer:
    """Always to the account on file, never to the one read on the invoice. On the due date, tomorrow at the earliest."""
    day = max(entry.invoice.due or date.min, now.date() + timedelta(days=1))
    return payments.Transfer(day, entry.supplier.name, entry.supplier.iban, entry.invoice.payable, entry.invoice.number)


def _open_entry(conn: sqlite3.Connection, invoice_id: int) -> Entry:
    entry = get(conn, invoice_id)
    if entry is None or entry.status != "open":
        raise NotAllowed("error.moved")
    return entry


def _write(conn: sqlite3.Connection, invoice_id: int, now: datetime, what: str, note: str = "") -> None:
    conn.execute("INSERT INTO events (invoice_id, at, what, note) VALUES (?, ?, ?, ?)", (invoice_id, _stamp(now), what, note[:500]))


def _stamp(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


# ---------------------------------------------------------------- the invoice as text


def pack(invoice: Invoice) -> str:
    return json.dumps(dataclasses.asdict(invoice), default=str, ensure_ascii=False)


def unpack(text: str) -> Invoice:
    data = json.loads(text)
    amounts = ("quantity", "price", "total", "vat_rate")
    data["lines"] = [Line(**{k: Decimal(v) if k in amounts else v for k, v in line.items()}) for line in data["lines"]]
    for key in ("net", "vat", "total", "payable"):
        data[key] = Decimal(data[key])
    data["day"] = date.fromisoformat(data["day"])
    data["due"] = date.fromisoformat(data["due"]) if data["due"] else None
    return Invoice(**data)
