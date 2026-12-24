"""The checks, one by one, on an invoice where a single thing is wrong."""
import unittest
from datetime import date
from decimal import Decimal as D

import matching
from einvoice import Invoice, Line
from matching import Facts, OrderLine, Supplier

IBAN, OTHER_IBAN = "DE94000000000000101000", "FR4200000000000000000010700"
SUPPLIER = Supplier(1, "Chenevral", "FR105", IBAN, "01 99 00 41 05", "bureau@chenevral.example")


def invoice(**changes) -> Invoice:
    values = dict(
        number="4471", day=date(2026, 12, 17), due=None, currency="EUR", supplier="Chenevral", vat_id="FR105", iban=IBAN, order="PO-1",
        lines=[Line("Oak board 27 mm", "VB-27", D(10), D("38.40"), D("384.00"), D(20)),
               Line("Planing, by the metre", "", D(4), D("6.25"), D("25.00"), D(10))],
        net=D("409.00"), vat=D("79.30"), total=D("488.30"), payable=D("488.30"),
    )
    return Invoice(**{**values, **changes})


def facts(**changes) -> Facts:
    values = dict(
        supplier=SUPPLIER, order_found=True, order_supplier_id=1,
        order_lines=[OrderLine(1, "Board of oak 27 mm", "vb-27", D(10), D(10), D("38.40")),
                     OrderLine(2, "Planing by the metre", "", D(4), D(4), D("6.25"))],
    )
    return Facts(**{**values, **changes})


def line(label="Oak board 27 mm", code="VB-27", quantity="10", price="38.40", total="384.00", rate="20"):
    return Line(label, code, D(quantity), D(price), D(total), D(rate))


class Checks(unittest.TestCase):
    def found(self, x: Invoice, f: Facts) -> list[tuple]:
        return [(c.level, c.name, c.result, c.place) for c in matching.check(x, f) if c.level != "ok"]

    def lines(self, x: list[Line], ordered: list[OrderLine] | None = None) -> list[tuple]:
        checks = matching.compare_lines(x, ordered or facts().order_lines)
        return [(c.result, c.place, c.excess) for c in checks if c.level != "ok"]

    def test_a_correct_invoice(self):
        checks = matching.check(invoice(), facts())
        self.assertEqual([c.name for c in checks], ["twin", "supplier", "bank", "sums", "order", "lines"])
        self.assertEqual((matching.verdict(checks), matching.excess(checks)), ("ready", 0))

    def test_received_twice(self):
        twin = (3, "4471", date(2026, 12, 17))
        checks = matching.check(invoice(), facts(twin=twin, twin_is_exact=True))
        self.assertEqual(self.found(invoice(), facts(twin=twin, twin_is_exact=True)), [("block", "twin", "same", "number")])
        self.assertEqual(matching.excess(checks), D("409.00"))
        self.assertEqual(self.found(invoice(), facts(twin=twin)), [("look", "twin", "alike", "number")])

    def test_unknown_supplier(self):
        found = self.found(invoice(order=""), Facts())
        self.assertEqual(found, [("block", "supplier", "unknown", "supplier"), ("look", "bank", "unverified", "iban"),
                                 ("look", "order", "missing", "order")])

    def test_bank_account(self):
        self.assertEqual(self.found(invoice(iban=OTHER_IBAN), facts()), [("block", "bank", "changed", "iban")])
        self.assertEqual(self.found(invoice(iban="DE95000000000000101000"), facts()), [("block", "bank", "invalid", "iban")])
        self.assertEqual(self.found(invoice(iban=""), facts()), [("look", "bank", "missing", "iban")])

    def test_sums(self):
        cases = {
            "line": dict(lines=[line(total="394.00"), *invoice().lines[1:]], net=D("419.00"), vat=D("81.30"), total=D("500.30")),
            "net": dict(net=D("419.00"), vat=D("79.30"), total=D("498.30")),
            "vat": dict(vat=D("89.30"), total=D("498.30")),
            "total": dict(total=D("498.30")),
            "payable": dict(payable=D("498.30")),
        }
        for result, changes in cases.items():
            with self.subTest(result):
                checks = matching.check(invoice(**changes), facts())
                wrong = next(c for c in checks if c.name == "sums")
                self.assertEqual((wrong.level, wrong.result, wrong.excess), ("look", result, 10))
                self.assertEqual(wrong.place, "line.0.total" if result == "line" else result)

    def test_a_mistake_in_our_favour_is_shown_but_costs_nothing(self):
        checks = matching.check(invoice(total=D("478.30"), payable=D("478.30")), facts())
        self.assertEqual((matching.verdict(checks), matching.excess(checks)), ("look", 0))

    def test_rounding_line_by_line_is_accepted(self):
        lines = [line(quantity="1", price="0.99", total="0.99") for _ in range(3)]  # 3 x 0.198 is 0.59, or 0.60 line by line
        for vat in ("0.59", "0.60"):
            x = invoice(lines=lines, net=D("2.97"), vat=D(vat), total=D("2.97") + D(vat), payable=D("2.97") + D(vat))
            self.assertNotIn("sums", [name for _, name, _, _ in self.found(x, Facts(supplier=SUPPLIER))])

    def test_order(self):
        none = dict(order_found=False, order_supplier_id=None, order_lines=[])
        self.assertEqual(self.found(invoice(order=""), facts(**none)), [("look", "order", "missing", "order")])
        self.assertEqual(self.found(invoice(order=""), facts(**none, suggestion="PO-1")), [("look", "order", "suggested", "order")])
        self.assertEqual(self.found(invoice(), facts(**none)), [("look", "order", "unknown", "order")])
        self.assertEqual(self.found(invoice(), facts(order_supplier_id=2)), [("block", "order", "other", "order")])

    def test_foreign_currency_is_paid_by_hand(self):
        self.assertEqual(self.found(invoice(currency="USD"), facts()), [("block", "currency", "other", "total")])

    def test_an_invoice_read_by_an_ai_is_never_paid_unseen(self):
        self.assertEqual(self.found(invoice(source="claude"), facts()), [("look", "reading", "ai", "")])

    # Lines

    def test_more_than_received(self):
        ordered = [OrderLine(1, "Oak board 27 mm", "VB-27", D(10), D(8), D("38.40"))]
        self.assertEqual(self.lines([line()], ordered), [("quantity", "line.0.quantity", D("76.80"))])

    def test_a_partial_delivery_can_be_invoiced(self):
        ordered = [OrderLine(1, "Oak board 27 mm", "VB-27", D(10), D(8), D("38.40"))]
        self.assertEqual(self.lines([line(quantity="8", total="307.20")], ordered), [])

    def test_already_invoiced(self):
        ordered = [OrderLine(1, "Oak board 27 mm", "VB-27", D(10), D(10), D("38.40"), invoiced=D(10))]
        self.assertEqual(self.lines([line()], ordered), [("again", "line.0.quantity", D("384.00"))])

    def test_the_same_item_on_two_lines(self):
        halves = [line(quantity="6", total="230.40"), line(quantity="6", total="230.40")]
        self.assertEqual(self.lines(halves), [("quantity", "line.1.quantity", D("76.80"))])

    def test_price(self):
        self.assertEqual(self.lines([line(price="40.00", total="400.00")]), [("price", "line.0.price", D("16.00"))])
        self.assertEqual(self.lines([line(price="30.00", total="300.00")]), [])

    def test_too_many_and_too_expensive_is_not_counted_twice(self):
        found = self.lines([line(quantity="12", price="40.00", total="480.00")])
        self.assertEqual(sum(excess for _, _, excess in found), D("480.00") - D("384.00"))

    def test_what_was_not_ordered(self):
        self.assertEqual(self.lines([line("Handling fee", "", "1", "35.00", "35.00")]), [("extra", "line.0.label", D("35.00"))])

    def test_a_discount_is_welcome(self):
        self.assertEqual(self.lines([line(), line("Discount", "", "1", "-20.00", "-20.00")]), [])

    def test_a_discount_does_not_hide_a_higher_price(self):
        found = self.lines([line(price="40.00", total="400.00"), line("Discount", "", "1", "-20.00", "-20.00")])
        self.assertEqual(found, [("price", "line.0.price", D("16.00")), ("extra", "line.1.label", D(0))])

    def test_a_few_cents_are_not_worth_a_letter(self):
        self.assertEqual(self.lines([line(price="38.50", total="385.00")]), [])
        self.assertEqual(self.lines([line(price="38.51", total="385.10")]), [("price", "line.0.price", D("1.10"))])


class Tools(unittest.TestCase):
    def test_iban(self):
        for good in ("DE94000000000000101000", "FR4200000000000000000010700", "GB82WEST12345698765432"):
            self.assertTrue(matching.iban_is_valid(good), good)
        for bad in ("", "DE49000000000000101000", "FR42000000000000000000107", "GB82WEST1234569876543O", "../etc/passwd"):
            self.assertFalse(matching.iban_is_valid(bad), bad)

    def test_wordings_that_mean_the_same_thing(self):
        self.assertEqual(matching.likeness("Oak board, 27 mm", "27 MM oak board"), 1)
        self.assertGreater(matching.likeness("Oak boards 27 mm", "Oak board 27 mm"), 0.75)
        self.assertLess(matching.likeness("Handling fee", "Oak board 27 mm"), 0.75)

    def test_different_sizes_are_different_items(self):
        ordered = [OrderLine(1, "Oak board 27 mm", "", D(1), D(1), D(1)), OrderLine(2, "Oak board 41 mm", "", D(1), D(1), D(1))]
        found = matching.pair([line("Oak board 41 mm", ""), line("Oak board 27 mm", "")], ordered)
        self.assertEqual([o.id for o in found], [2, 1])


if __name__ == "__main__":
    unittest.main()
