"""The checks made on every invoice. Plain functions, without database or screen.

Each check says what it found and where it is on the invoice, so that the page can circle the figure in red.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher

from einvoice import Invoice, Line

OK, LOOK, BLOCK = "ok", "look", "block"  # block: nobody can release it with one click
LEVELS = [OK, LOOK, BLOCK]
VERDICTS = {OK: "ready", LOOK: "look", BLOCK: "blocked"}
IGNORED = Decimal("1.00")  # a smaller difference costs more to discuss than to pay
CENT = Decimal("0.01")


@dataclass
class Supplier:
    id: int
    name: str
    vat_id: str
    iban: str
    phone: str
    email: str


@dataclass
class OrderLine:
    id: int
    label: str
    code: str
    ordered: Decimal
    received: Decimal
    price: Decimal
    invoiced: Decimal = Decimal(0)  # by the other invoices of this order


@dataclass
class Facts:
    """Everything the company knows that concerns one invoice."""

    supplier: Supplier | None = None
    order_found: bool = False
    order_supplier_id: int | None = None
    order_lines: list[OrderLine] = field(default_factory=list)
    twin: tuple[int, str, date] | None = None  # another invoice that looks the same: id, number, date
    twin_is_exact: bool = False  # same supplier, same number, same year
    suggestion: str = ""  # an order that has the same lines, when the invoice names none


@dataclass
class Check:
    name: str  # the subject of the check, also the start of the text shown
    level: str = OK
    result: str = "ok"  # which text to show
    values: dict[str, object] = field(default_factory=dict)
    place: str = ""  # where to circle: iban, order, total, line.2.price…
    excess: Decimal = Decimal(0)  # what would be paid for nothing


def check(invoice: Invoice, facts: Facts) -> list[Check]:
    checks = [
        _twin(invoice, facts),
        _supplier(invoice, facts),
        _bank(invoice, facts),
        _sums(invoice),
        _order(invoice, facts),
    ]
    if facts.order_lines and not facts.twin_is_exact:  # everything on a copy has been invoiced, of course
        checks += compare_lines(invoice.lines, facts.order_lines)
    if invoice.currency != "EUR":
        # The payment file only takes euros: anything else is paid by hand.
        checks.append(Check("currency", BLOCK, "other", {"currency": invoice.currency or "?"}, "total"))
    if invoice.source == "claude":  # read by an AI: nobody pays before comparing with the paper
        checks.append(Check("reading", LOOK, "ai"))
    return checks


def verdict(checks: list[Check]) -> str:
    return VERDICTS[max((c.level for c in checks), key=LEVELS.index)]


def excess(checks: list[Check]) -> Decimal:
    return sum((c.excess for c in checks), Decimal(0))


def _twin(invoice: Invoice, facts: Facts) -> Check:
    if not facts.twin:
        return Check("twin")
    twin_id, number, day = facts.twin
    values = {"id": twin_id, "number": number, "day": day}
    if facts.twin_is_exact:
        return Check("twin", BLOCK, "same", values, "number", invoice.net)
    return Check("twin", LOOK, "alike", values, "number")


def _supplier(invoice: Invoice, facts: Facts) -> Check:
    if facts.supplier:
        return Check("supplier", values={"name": facts.supplier.name})
    return Check("supplier", BLOCK, "unknown", {"name": invoice.supplier, "vat_id": invoice.vat_id or "?"}, "supplier")


def _bank(invoice: Invoice, facts: Facts) -> Check:
    """Changing the account on an invoice is a classic fraud: this check can pay for all the others."""
    if not invoice.iban:
        return Check("bank", LOOK, "missing", place="iban")
    if not iban_is_valid(invoice.iban):
        return Check("bank", BLOCK, "invalid", place="iban")
    if not facts.supplier:
        return Check("bank", LOOK, "unverified", place="iban")
    if facts.supplier.iban != invoice.iban:
        return Check("bank", BLOCK, "changed", {"iban": spaced(facts.supplier.iban), "name": facts.supplier.name,
                                                "phone": facts.supplier.phone.replace(" ", "\u00a0")}, "iban")
    return Check("bank")


def _sums(invoice: Invoice) -> Check:
    """Do the additions again: lines, VAT, total. The first mistake is enough, the others follow from it."""
    for i, line in enumerate(invoice.lines):
        expected = cents(line.quantity * line.price)
        if abs(expected - line.total) > CENT:
            return Check("sums", LOOK, "line", {"expected": expected, "found": line.total}, f"line.{i}.total",
                         max(Decimal(0), line.total - expected))
    net = sum((line.total for line in invoice.lines), Decimal(0))
    if abs(net - invoice.net) > CENT:
        return Check("sums", LOOK, "net", {"expected": net, "found": invoice.net}, "net", max(Decimal(0), invoice.net - net))
    by_rate: dict[Decimal, Decimal] = {}
    for line in invoice.lines:
        by_rate[line.vat_rate] = by_rate.get(line.vat_rate, Decimal(0)) + line.total
    vat = sum((cents(amount * rate / 100) for rate, amount in by_rate.items()), Decimal(0))
    # Rounding line by line or on the whole gives a cent more or less per line: both are allowed.
    if abs(vat - invoice.vat) > CENT * max(1, len(invoice.lines)):
        return Check("sums", LOOK, "vat", {"expected": vat, "found": invoice.vat}, "vat", max(Decimal(0), invoice.vat - vat))
    if abs(invoice.net + invoice.vat - invoice.total) > CENT:
        expected = invoice.net + invoice.vat
        return Check("sums", LOOK, "total", {"expected": expected, "found": invoice.total}, "total",
                     max(Decimal(0), invoice.total - expected))
    if invoice.payable - invoice.total > CENT:
        return Check("sums", LOOK, "payable", {"expected": invoice.total, "found": invoice.payable}, "payable",
                     invoice.payable - invoice.total)
    return Check("sums")


def _order(invoice: Invoice, facts: Facts) -> Check:
    if not invoice.order:
        if facts.suggestion:
            return Check("order", LOOK, "suggested", {"order": facts.suggestion}, "order")
        return Check("order", LOOK, "missing", place="order")
    if not facts.order_found:
        return Check("order", LOOK, "unknown", {"order": invoice.order}, "order")
    if facts.supplier and facts.order_supplier_id != facts.supplier.id:
        return Check("order", BLOCK, "other", {"order": invoice.order}, "order")
    return Check("order", values={"order": invoice.order})


def compare_lines(lines: list[Line], order_lines: list[OrderLine]) -> list[Check]:
    """Compare with what was ordered, what has arrived and what has already been invoiced."""
    left = {line.id: line.received - line.invoiced for line in order_lines}
    found, matched = [], pair(lines, order_lines)
    for i, line in enumerate(lines):
        ordered = matched[i]
        if ordered is None:
            found.append(Check("lines", LOOK, "extra", {"label": line.label, "total": line.total}, f"line.{i}.label",
                               max(Decimal(0), line.total)))
            continue
        available, left[ordered.id] = max(Decimal(0), left[ordered.id]), left[ordered.id] - line.quantity
        if line.quantity > available:
            again = ordered.received > 0 and ordered.invoiced >= ordered.received
            result = "again" if again else "quantity"
            values = {"label": line.label, "invoiced": line.quantity, "received": available, "ordered": ordered.ordered}
            found.append(Check("lines", LOOK, result, values, f"line.{i}.quantity",
                               cents((line.quantity - available) * line.price)))
        if line.price > ordered.price:
            values = {"label": line.label, "price": line.price, "agreed": ordered.price}
            found.append(Check("lines", LOOK, "price", values, f"line.{i}.price",
                               cents((line.price - ordered.price) * min(line.quantity, available))))
    if excess(found) <= IGNORED:
        return [Check("lines")]
    return found


def pair(lines: list[Line], ordered: list[OrderLine]) -> list[OrderLine | None]:
    """Find the ordered line of each invoiced line: by the supplier's reference, else by the closest wording."""
    result = []
    for line in lines:
        match = next((o for o in ordered if line.code and o.code.lower() == line.code.lower()), None)
        if match is None:
            best = max(ordered, key=lambda o: likeness(line.label, o.label), default=None)
            match = best if best and likeness(line.label, best.label) >= 0.75 else None
        result.append(match)
    return result


def likeness(a: str, b: str) -> float:
    """1 for the same words in any order, 0 for nothing in common."""
    a, b = (" ".join(sorted(re.findall(r"\w+", text.lower()))) for text in (a, b))
    return SequenceMatcher(None, a, b).ratio()


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


def iban_is_valid(iban: str) -> bool:
    """The last two digits of the check key must leave a remainder of one (ISO 13616)."""
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
        return False
    return int("".join(str(int(c, 36)) for c in iban[4:] + iban[:4])) % 97 == 1


def spaced(iban: str) -> str:
    """In groups of four, that stay on one line."""
    return "\u00a0".join(iban[i:i + 4] for i in range(0, len(iban), 4))
