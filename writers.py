"""Writes the sample invoices: UBL, CII, and PDF files that carry their data like Factur-X.

Only the demonstration and the tests use this file. The PDF files imitate Factur-X closely enough to be read
the same way; they are not certified PDF/A-3 documents.
"""
from __future__ import annotations

import zlib
from xml.sax.saxutils import escape

from einvoice import NAMES, Invoice

BUYER = "Orvane"


def cii(invoice: Invoice) -> bytes:
    e, day = escape, "{:%Y%m%d}".format
    lines = "".join(
        f"""
  <ram:IncludedSupplyChainTradeLineItem>
   <ram:AssociatedDocumentLineDocument><ram:LineID>{i}</ram:LineID></ram:AssociatedDocumentLineDocument>
   <ram:SpecifiedTradeProduct><ram:SellerAssignedID>{e(line.code)}</ram:SellerAssignedID><ram:Name>{e(line.label)}</ram:Name></ram:SpecifiedTradeProduct>
   <ram:SpecifiedLineTradeAgreement><ram:NetPriceProductTradePrice><ram:ChargeAmount>{line.price}</ram:ChargeAmount></ram:NetPriceProductTradePrice></ram:SpecifiedLineTradeAgreement>
   <ram:SpecifiedLineTradeDelivery><ram:BilledQuantity unitCode="C62">{line.quantity}</ram:BilledQuantity></ram:SpecifiedLineTradeDelivery>
   <ram:SpecifiedLineTradeSettlement>
    <ram:ApplicableTradeTax><ram:TypeCode>VAT</ram:TypeCode><ram:CategoryCode>S</ram:CategoryCode><ram:RateApplicablePercent>{line.vat_rate}</ram:RateApplicablePercent></ram:ApplicableTradeTax>
    <ram:SpecifiedTradeSettlementLineMonetarySummation><ram:LineTotalAmount>{line.total}</ram:LineTotalAmount></ram:SpecifiedTradeSettlementLineMonetarySummation>
   </ram:SpecifiedLineTradeSettlement>
  </ram:IncludedSupplyChainTradeLineItem>"""
        for i, line in enumerate(invoice.lines, 1)
    )
    order = f"<ram:BuyerOrderReferencedDocument><ram:IssuerAssignedID>{e(invoice.order)}</ram:IssuerAssignedID></ram:BuyerOrderReferencedDocument>"
    due = f'<ram:SpecifiedTradePaymentTerms><ram:DueDateDateTime><udt:DateTimeString format="102">{day(invoice.due)}</udt:DateTimeString></ram:DueDateDateTime></ram:SpecifiedTradePaymentTerms>' if invoice.due else ""
    names = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in NAMES["cii"].items())
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice {names}>
 <rsm:ExchangedDocumentContext><ram:GuidelineSpecifiedDocumentContextParameter><ram:ID>urn:cen.eu:en16931:2017</ram:ID></ram:GuidelineSpecifiedDocumentContextParameter></rsm:ExchangedDocumentContext>
 <rsm:ExchangedDocument>
  <ram:ID>{e(invoice.number)}</ram:ID>
  <ram:TypeCode>380</ram:TypeCode>
  <ram:IssueDateTime><udt:DateTimeString format="102">{day(invoice.day)}</udt:DateTimeString></ram:IssueDateTime>
 </rsm:ExchangedDocument>
 <rsm:SupplyChainTradeTransaction>{lines}
  <ram:ApplicableHeaderTradeAgreement>
   <ram:SellerTradeParty><ram:Name>{e(invoice.supplier)}</ram:Name><ram:SpecifiedTaxRegistration><ram:ID schemeID="VA">{e(invoice.vat_id)}</ram:ID></ram:SpecifiedTaxRegistration></ram:SellerTradeParty>
   <ram:BuyerTradeParty><ram:Name>{BUYER}</ram:Name></ram:BuyerTradeParty>
   {order if invoice.order else ""}
  </ram:ApplicableHeaderTradeAgreement>
  <ram:ApplicableHeaderTradeDelivery/>
  <ram:ApplicableHeaderTradeSettlement>
   <ram:InvoiceCurrencyCode>{e(invoice.currency)}</ram:InvoiceCurrencyCode>
   <ram:SpecifiedTradeSettlementPaymentMeans><ram:TypeCode>30</ram:TypeCode><ram:PayeePartyCreditorFinancialAccount><ram:IBANID>{e(invoice.iban)}</ram:IBANID></ram:PayeePartyCreditorFinancialAccount></ram:SpecifiedTradeSettlementPaymentMeans>
   {due}
   <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
    <ram:LineTotalAmount>{invoice.net}</ram:LineTotalAmount>
    <ram:TaxBasisTotalAmount>{invoice.net}</ram:TaxBasisTotalAmount>
    <ram:TaxTotalAmount currencyID="{e(invoice.currency)}">{invoice.vat}</ram:TaxTotalAmount>
    <ram:GrandTotalAmount>{invoice.total}</ram:GrandTotalAmount>
    <ram:DuePayableAmount>{invoice.payable}</ram:DuePayableAmount>
   </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
  </ram:ApplicableHeaderTradeSettlement>
 </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>
""".encode()


def ubl(invoice: Invoice) -> bytes:
    e, money = escape, f'currencyID="{escape(invoice.currency)}"'
    lines = "".join(
        f"""
 <cac:InvoiceLine>
  <cbc:ID>{i}</cbc:ID>
  <cbc:InvoicedQuantity unitCode="C62">{line.quantity}</cbc:InvoicedQuantity>
  <cbc:LineExtensionAmount {money}>{line.total}</cbc:LineExtensionAmount>
  <cac:Item><cbc:Name>{e(line.label)}</cbc:Name><cac:SellersItemIdentification><cbc:ID>{e(line.code)}</cbc:ID></cac:SellersItemIdentification><cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>{line.vat_rate}</cbc:Percent><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory></cac:Item>
  <cac:Price><cbc:PriceAmount {money}>{line.price}</cbc:PriceAmount></cac:Price>
 </cac:InvoiceLine>"""
        for i, line in enumerate(invoice.lines, 1)
    )
    names = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in NAMES["ubl"].items())
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" {names}>
 <cbc:CustomizationID>urn:cen.eu:en16931:2017</cbc:CustomizationID>
 <cbc:ID>{e(invoice.number)}</cbc:ID>
 <cbc:IssueDate>{invoice.day}</cbc:IssueDate>
 {f"<cbc:DueDate>{invoice.due}</cbc:DueDate>" if invoice.due else ""}
 <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
 <cbc:DocumentCurrencyCode>{e(invoice.currency)}</cbc:DocumentCurrencyCode>
 {f"<cac:OrderReference><cbc:ID>{e(invoice.order)}</cbc:ID></cac:OrderReference>" if invoice.order else ""}
 <cac:AccountingSupplierParty><cac:Party>
  <cac:PartyTaxScheme><cbc:CompanyID>{e(invoice.vat_id)}</cbc:CompanyID><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>
  <cac:PartyLegalEntity><cbc:RegistrationName>{e(invoice.supplier)}</cbc:RegistrationName></cac:PartyLegalEntity>
 </cac:Party></cac:AccountingSupplierParty>
 <cac:AccountingCustomerParty><cac:Party><cac:PartyLegalEntity><cbc:RegistrationName>{BUYER}</cbc:RegistrationName></cac:PartyLegalEntity></cac:Party></cac:AccountingCustomerParty>
 <cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode><cac:PayeeFinancialAccount><cbc:ID>{e(invoice.iban)}</cbc:ID></cac:PayeeFinancialAccount></cac:PaymentMeans>
 <cac:TaxTotal><cbc:TaxAmount {money}>{invoice.vat}</cbc:TaxAmount></cac:TaxTotal>
 <cac:LegalMonetaryTotal><cbc:LineExtensionAmount {money}>{invoice.net}</cbc:LineExtensionAmount><cbc:TaxExclusiveAmount {money}>{invoice.net}</cbc:TaxExclusiveAmount><cbc:TaxInclusiveAmount {money}>{invoice.total}</cbc:TaxInclusiveAmount><cbc:PayableAmount {money}>{invoice.payable}</cbc:PayableAmount></cac:LegalMonetaryTotal>{lines}
</Invoice>
""".encode()


# ---------------------------------------------------------------- PDF

WORDS = {
    "en": ("Invoice", "Bill to", "Date", "Due", "Your order", "Item", "Qty", "Unit price", "Amount", "Net", "VAT", "Total", "Account"),
    "fr": ("Facture", "Client", "Date", "Échéance", "Votre commande", "Article", "Qté", "Prix unitaire", "Montant", "Total HT", "TVA", "Total TTC", "Compte"),
}


def pdf(invoice: Invoice, language: str = "en", attachment: bytes | None = None) -> bytes:
    """One plain page that can be opened anywhere, with the data attached when there is some."""
    title, client, day, due, order, item, qty, price, amount, net, vat, total, account = WORDS[language]
    page = _Page()
    page.text(56, 770, invoice.supplier, 22, bold=True)
    page.text(56, 752, invoice.vat_id, 9)
    page.text(539, 770, f"{title} {invoice.number}", 13, bold=True, right=True)
    details = [(day, invoice.day), (due, invoice.due or ""), (order, invoice.order)]
    for i, (label, value) in enumerate(details):
        page.text(400, 748 - i * 15, label, 9)
        page.text(539, 748 - i * 15, value, 9, right=True)
    page.text(56, 690, client, 9)
    page.text(56, 675, BUYER, 11, bold=True)
    y = 630
    for x, label, right in ((56, item, False), (360, qty, True), (450, price, True), (539, amount, True)):
        page.text(x, y, label, 9, bold=True, right=right)
    page.line(56, y - 8, 539)
    for line in invoice.lines:
        y -= 26
        page.text(56, y, line.label, 10)
        for x, value in ((360, line.quantity), (450, line.price), (539, line.total)):
            page.text(x, y, value, 10, right=True)
    page.line(56, y - 14, 539)
    for label, value in ((net, invoice.net), (vat, invoice.vat), (total, invoice.total)):
        y -= 34 if label == net else 18
        page.text(400, y, label, 10, bold=label == total)
        page.text(539, y, f"{value} {invoice.currency}", 10, bold=label == total, right=True)
    page.text(56, 90, f"{account} {invoice.iban}", 10)
    return page.file(attachment)


class _Page:
    WIDTHS = {**dict.fromkeys("0123456789", 556), **dict.fromkeys(" .,/", 278), "-": 333}

    def __init__(self):
        self.content = []

    def text(self, x: float, y: float, value: object, size: int, bold: bool = False, right: bool = False) -> None:
        text = str(value)
        if right:  # letters are counted as 0.6 em: enough for a short label
            x -= sum(self.WIDTHS.get(c, 600) for c in text) * size / 1000
        safe = text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        self.content.append(f"BT /F{2 if bold else 1} {size} Tf {x:.1f} {y:.1f} Td ({safe}) Tj ET")

    def line(self, x: float, y: float, to: float) -> None:
        self.content.append(f"0.6 w {x} {y} m {to} {y} l S")

    def file(self, attachment: bytes | None) -> bytes:
        def stream(data: bytes, extra: bytes = b"") -> bytes:
            packed = zlib.compress(data)
            return b"<< %s/Filter /FlateDecode /Length %d >>\nstream\n%s\nendstream" % (extra, len(packed), packed)

        extra = b" /Names << /EmbeddedFiles << /Names [(factur-x.xml) 7 0 R] >> >> /AF [7 0 R]" if attachment else b""
        font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica%s /Encoding /WinAnsiEncoding >>"
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R%s >>" % extra,
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>",
            stream("\n".join(self.content).encode("cp1252", "replace")),
            font % b"",
            font % b"-Bold",
        ]
        if attachment:
            objects += [
                b"<< /Type /Filespec /F (factur-x.xml) /UF (factur-x.xml) /AFRelationship /Data /EF << /F 8 0 R >> >>",
                stream(attachment, b"/Type /EmbeddedFile /Subtype /text#2Fxml "),
            ]
        file, places = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n", []
        for n, content in enumerate(objects, 1):
            places.append(len(file))
            file += b"%d 0 obj\n%s\nendobj\n" % (n, content)
        table = b"".join(b"%010d 00000 n \n" % place for place in places)
        count = len(objects) + 1
        return file + b"xref\n0 %d\n0000000000 65535 f \n%strailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
            count, table, count, len(file))
