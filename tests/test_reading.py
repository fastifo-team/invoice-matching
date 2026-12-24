"""Reading: the same invoice in every format, and the files that must be turned away."""
import unittest
from datetime import date
from decimal import Decimal as D

import einvoice
import writers
from einvoice import Invoice, Line, Unreadable

INVOICE = Invoice(
    number="F-2026/18", day=date(2026, 12, 1), due=date(2026, 12, 31), currency="EUR", supplier="Müller & Söhne <GmbH>",
    vat_id="DE000000101", iban="DE94000000000000101000", order="PO-2026-0003",
    lines=[Line("Chêne 27 mm", "VB-27", D("12.5"), D("38.40"), D("480.00"), D("20")),
           Line("Screws", "", D("1000"), D("0.085"), D("85.00"), D("5.5"))],
    net=D("565.00"), vat=D("100.68"), total=D("665.68"), payable=D("500.00"),
)


def problem(content: bytes) -> str:
    try:
        einvoice.read(content)
    except Unreadable as error:
        return error.args[0]
    return ""


class Formats(unittest.TestCase):
    def test_every_format_gives_the_same_invoice(self):
        files = {
            "ubl": writers.ubl(INVOICE),
            "cii": writers.cii(INVOICE),
            "facturx": writers.pdf(INVOICE, "fr", writers.cii(INVOICE)),
        }
        for source, content in files.items():
            with self.subTest(source):
                found = einvoice.read(content)
                self.assertEqual(found.source, source)
                found.source = ""
                self.assertEqual(found, INVOICE)

    def test_a_price_for_a_hundred_pieces(self):
        for content, price, per in (
            (writers.cii(INVOICE), "<ram:ChargeAmount>0.085</ram:ChargeAmount>", "<ram:BasisQuantity>100</ram:BasisQuantity>"),
            (writers.ubl(INVOICE), '<cbc:PriceAmount currencyID="EUR">0.085</cbc:PriceAmount>', "<cbc:BaseQuantity>100</cbc:BaseQuantity>"),
        ):
            changed = content.decode().replace(price, price.replace("0.085", "8.50") + per)
            self.assertEqual(einvoice.read(changed.encode()).lines[1].price, D("0.085"))

    def test_without_a_due_date_nor_an_amount_already_paid(self):
        content = writers.ubl(INVOICE).decode()
        content = content.replace("<cbc:DueDate>2026-12-31</cbc:DueDate>", "")
        content = content.replace('<cbc:PayableAmount currencyID="EUR">500.00</cbc:PayableAmount>', "")
        found = einvoice.read(content.encode())
        self.assertEqual((found.due, found.payable), (None, INVOICE.total))

    def test_the_right_attachment_is_found_among_others(self):
        other = b"<< /Type /EmbeddedFile /Length 12 >>\nstream\nhello, world\nendstream"
        content = writers.pdf(INVOICE, "en", writers.cii(INVOICE))
        content = content.replace(b"7 0 obj\n", b"9 0 obj\n" + other + b"\nendobj\n7 0 obj\n", 1)
        self.assertEqual(einvoice.attachments(content), [b"hello, world", writers.cii(INVOICE)])
        self.assertEqual(einvoice.read(content).number, INVOICE.number)


class TurnedAway(unittest.TestCase):
    def test_a_pdf_without_data(self):
        self.assertEqual(problem(writers.pdf(INVOICE)), "file.no_data")

    def test_files_that_are_not_invoices(self):
        for content in (b"", b"hello", b"<a/>", b"<a", b"\x89PNG\r\n", '<?xml version="1.0" encoding="x"?><a/>'.encode()):
            with self.subTest(content):
                self.assertEqual(problem(content), "file.unknown")

    def test_an_entity_bomb_is_never_opened(self):
        bomb = b'<!DOCTYPE a [<!ENTITY b "bbbbbbbbbb"><!ENTITY c "&b;&b;&b;&b;">]><a>&c;</a>'
        self.assertEqual(problem(bomb), "file.unknown")
        self.assertEqual(problem(bomb.decode().encode("utf-16")), "file.unknown")
        dressed_as_an_invoice = writers.ubl(INVOICE).replace(b"<Invoice", b'<!DOCTYPE Invoice [<!ENTITY b "b">]><Invoice', 1)
        self.assertEqual(problem(dressed_as_an_invoice), "file.unknown")

    def test_credit_notes(self):
        self.assertEqual(problem(b'<CreditNote xmlns="urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"/>'), "file.credit")
        for write in (writers.cii, writers.ubl):
            content = write(INVOICE).decode()
            self.assertEqual(problem(content.replace(">380<", ">381<").encode()), "file.credit")
            self.assertEqual(problem(content.replace(">665.68<", ">-665.68<").encode()), "file.credit")
        inside_a_pdf = writers.pdf(INVOICE, "en", writers.cii(INVOICE).replace(b">380<", b">381<"))
        self.assertEqual(problem(inside_a_pdf), "file.credit")

    def test_what_is_essential(self):
        content = writers.ubl(INVOICE).decode()
        for old, new in (("<cbc:ID>F-2026/18</cbc:ID>", ""), ("2026-12-01", "1 December"), (">665.68<", "><"),
                         (">12.5<", ">twelve<"), (">480.00<", ">NaN<"), (">480.00<", ">1e30<")):
            with self.subTest(old):
                self.assertIn(old, content)
                self.assertEqual(problem(content.replace(old, new, 1).encode()), "file.incomplete")
        no_lines = content[:content.index("<cac:InvoiceLine>")] + "</Invoice>"
        self.assertEqual(problem(no_lines.encode()), "file.incomplete")


if __name__ == "__main__":
    unittest.main()
