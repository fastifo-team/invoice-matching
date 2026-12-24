"""Reading electronic invoices: the data is inside the file, so nothing has to be guessed.

Two standards cover most of Europe (EN 16931): UBL and CII. Factur-X and ZUGFeRD are PDF files that carry
a CII document as an attachment: the page is for people, the attachment is for programs.
"""
from __future__ import annotations

import re
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree
from xml.parsers import expat

MAX_XML = 5 * 1024 * 1024


class Unreadable(Exception):
    """This file is not an invoice we can read. The argument is the key of a text."""


@dataclass
class Line:
    label: str
    code: str  # the supplier's own reference, often empty
    quantity: Decimal
    price: Decimal
    total: Decimal
    vat_rate: Decimal


@dataclass
class Invoice:
    number: str
    day: date
    due: date | None
    currency: str
    supplier: str
    vat_id: str
    iban: str
    order: str
    lines: list[Line]
    net: Decimal
    vat: Decimal
    total: Decimal
    payable: Decimal  # the total, less what has been paid in advance
    source: str = ""  # facturx, cii, ubl or claude
    missing: list[str] = field(default_factory=list)


NAMES = {
    "cii": {
        "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
        "rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
        "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100",
    },
    "ubl": {
        "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
        "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    },
}
ROOTS = {
    f"{{{NAMES['cii']['rsm']}}}CrossIndustryInvoice": "cii",
    "{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}Invoice": "ubl",
}
SUPPLIER = "ram:SellerTradeParty/"
DEAL = "rsm:SupplyChainTradeTransaction/"
SETTLEMENT = DEAL + "ram:ApplicableHeaderTradeSettlement/"
TOTALS = SETTLEMENT + "ram:SpecifiedTradeSettlementHeaderMonetarySummation/"
PARTY = "cac:AccountingSupplierParty/cac:Party/"
# Where each piece of information is, in each standard.
PLACES = {
    "cii": {
        "type": "rsm:ExchangedDocument/ram:TypeCode",
        "number": "rsm:ExchangedDocument/ram:ID",
        "day": "rsm:ExchangedDocument/ram:IssueDateTime/udt:DateTimeString",
        "due": SETTLEMENT + "ram:SpecifiedTradePaymentTerms/ram:DueDateDateTime/udt:DateTimeString",
        "currency": SETTLEMENT + "ram:InvoiceCurrencyCode",
        "supplier": DEAL + "ram:ApplicableHeaderTradeAgreement/" + SUPPLIER + "ram:Name",
        "vat_id": DEAL + "ram:ApplicableHeaderTradeAgreement/" + SUPPLIER
        + "ram:SpecifiedTaxRegistration/ram:ID[@schemeID='VA']",
        "iban": SETTLEMENT + "ram:SpecifiedTradeSettlementPaymentMeans/ram:PayeePartyCreditorFinancialAccount/ram:IBANID",
        "order": DEAL + "ram:ApplicableHeaderTradeAgreement/ram:BuyerOrderReferencedDocument/ram:IssuerAssignedID",
        "net": TOTALS + "ram:TaxBasisTotalAmount",
        "vat": TOTALS + "ram:TaxTotalAmount",
        "total": TOTALS + "ram:GrandTotalAmount",
        "payable": TOTALS + "ram:DuePayableAmount",
        "lines": DEAL + "ram:IncludedSupplyChainTradeLineItem",
        "line.label": "ram:SpecifiedTradeProduct/ram:Name",
        "line.code": "ram:SpecifiedTradeProduct/ram:SellerAssignedID",
        "line.quantity": "ram:SpecifiedLineTradeDelivery/ram:BilledQuantity",
        "line.price": "ram:SpecifiedLineTradeAgreement/ram:NetPriceProductTradePrice/ram:ChargeAmount",
        "line.per": "ram:SpecifiedLineTradeAgreement/ram:NetPriceProductTradePrice/ram:BasisQuantity",
        "line.total": "ram:SpecifiedLineTradeSettlement/ram:SpecifiedTradeSettlementLineMonetarySummation/ram:LineTotalAmount",
        "line.vat_rate": "ram:SpecifiedLineTradeSettlement/ram:ApplicableTradeTax/ram:RateApplicablePercent",
    },
    "ubl": {
        "type": "cbc:InvoiceTypeCode",
        "number": "cbc:ID",
        "day": "cbc:IssueDate",
        "due": "cbc:DueDate",
        "currency": "cbc:DocumentCurrencyCode",
        "supplier": PARTY + "cac:PartyLegalEntity/cbc:RegistrationName",
        "vat_id": PARTY + "cac:PartyTaxScheme/cbc:CompanyID",
        "iban": "cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID",
        "order": "cac:OrderReference/cbc:ID",
        "net": "cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount",
        "vat": "cac:TaxTotal/cbc:TaxAmount",
        "total": "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount",
        "payable": "cac:LegalMonetaryTotal/cbc:PayableAmount",
        "lines": "cac:InvoiceLine",
        "line.label": "cac:Item/cbc:Name",
        "line.code": "cac:Item/cac:SellersItemIdentification/cbc:ID",
        "line.quantity": "cbc:InvoicedQuantity",
        "line.price": "cac:Price/cbc:PriceAmount",
        "line.per": "cac:Price/cbc:BaseQuantity",
        "line.total": "cbc:LineExtensionAmount",
        "line.vat_rate": "cac:Item/cac:ClassifiedTaxCategory/cbc:Percent",
    },
}


def read(content: bytes) -> Invoice:
    """An invoice from an XML file, or from the attachment of a PDF."""
    if content[:1024].lstrip().startswith(b"%PDF"):
        for attachment in attachments(content):
            try:
                invoice = read_xml(attachment)
            except Unreadable as problem:
                if problem.args[0] == "file.credit":
                    raise
                continue  # another attachment: delivery note, terms of sale…
            invoice.source = "facturx"
            return invoice
        raise Unreadable("file.no_data")
    return read_xml(content)


def read_xml(content: bytes) -> Invoice:
    root = _parse(content)
    if root.tag.endswith("}CreditNote"):
        raise Unreadable("file.credit")
    standard = ROOTS.get(root.tag)
    if not standard:
        raise Unreadable("file.unknown")
    places, names = PLACES[standard], NAMES[standard]

    def text(place: str, node=root) -> str:
        return " ".join((node.findtext(places[place], "", names) or "").split())

    def amount(place: str, node=root, default: str | None = None) -> Decimal:
        return number(text(place, node) or default or "")

    if text("type") == "381":
        raise Unreadable("file.credit")
    lines = [
        Line(
            label=text("line.label", node), code=text("line.code", node), quantity=amount("line.quantity", node),
            # A price can be given for 100 pieces: bring it back to one.
            price=amount("line.price", node) / (amount("line.per", node, "1") or 1),
            total=amount("line.total", node), vat_rate=amount("line.vat_rate", node, "0"),
        )
        for node in root.iterfind(places["lines"], names)
    ]
    if not text("number") or not lines:
        raise Unreadable("file.incomplete")
    if amount("total") <= 0:
        raise Unreadable("file.credit")
    return Invoice(
        number=text("number"), day=_day(text("day")), due=_day(text("due")) if text("due") else None,
        currency=text("currency"), supplier=text("supplier"), vat_id=text("vat_id").replace(" ", "").upper(),
        iban=text("iban").replace(" ", "").upper(), order=text("order"), lines=lines,
        net=amount("net"), vat=amount("vat", default="0"), total=amount("total"),
        payable=amount("payable", default=text("total")), source=standard,
    )


def number(text: str) -> Decimal:
    """An exact decimal: with money, 0.1 + 0.2 must be 0.3."""
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise Unreadable("file.incomplete") from None
    if not value.is_finite() or abs(value) >= 10**10:
        raise Unreadable("file.incomplete")
    return value


def attachments(pdf: bytes) -> list[bytes]:
    """The files carried by a PDF. Their content is always stored in the clear in the file, often compressed."""
    found = []
    for match in re.finditer(rb"\d+\s+\d+\s+obj\b((?:(?!endobj).){0,2000}?)\bstream\r?\n", pdf, re.DOTALL):
        head = match[1]
        if b"/EmbeddedFile" not in head:
            continue
        length = re.search(rb"/Length\s+(\d+)(?!\s+\d+\s+R)", head)
        end = match.end() + int(length[1]) if length else pdf.find(b"endstream", match.end())
        data = pdf[match.end():end if end > 0 else None]
        if b"/FlateDecode" in head:
            try:
                data = zlib.decompressobj().decompress(data, MAX_XML)
            except zlib.error:
                continue
        found.append(data)
    return found


def _parse(content: bytes) -> ElementTree.Element:
    if len(content) > MAX_XML:
        raise Unreadable("file.unknown")

    def refuse(*_) -> None:
        # An invoice never declares entities. A file that does is trying to exhaust the memory.
        raise Unreadable("file.unknown")

    first_look = expat.ParserCreate()
    first_look.StartDoctypeDeclHandler = refuse
    try:
        first_look.Parse(content, True)
        return ElementTree.fromstring(content)
    except (expat.ExpatError, ElementTree.ParseError, ValueError, LookupError):
        raise Unreadable("file.unknown") from None


def _day(text: str) -> date:
    for form in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:10], form).date()
        except ValueError:
            continue
    raise Unreadable("file.incomplete")
