"""An invented company: its suppliers, its orders, and ten invoices of which seven have something wrong."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal

import ledger
import writers
from einvoice import Invoice, Line
from matching import cents

D = Decimal


def iban(country: str, account: str) -> str:
    """An account at a bank that does not exist (code 00000), with a correct check key."""
    key = 98 - int("".join(str(int(c, 36)) for c in account + country + "00")) % 97
    return f"{country}{key:02}{account}"


ACCOUNT = iban("FR", "00000000000000000009900")  # the company's own
# Phone numbers are from the ranges kept for films and books.
SUPPLIERS = [  # id, name, VAT number, IBAN, phone, e-mail
    (1, "Holzmek", "DE000000101", iban("DE", "000000000000101000"), "+49 30 23125 101", "accounts@holzmek.example"),
    (2, "Linandre", "IT00000000102", iban("IT", "X0000000000000000010200"), "+33 1 99 00 41 02", "accounts@linandre.example"),
    (3, "Verlink", "NL000000103B01", iban("NL", "ORVA0000000103"), "+44 20 7946 0103", "billing@verlink.example"),
    (4, "Lamorane", "FR00000000104", iban("FR", "00000000000000000010400"), "01 99 00 41 04", "comptabilite@lamorane.example"),
    (5, "Scierie Chenevral", "FR00000000105", iban("FR", "00000000000000000010500"), "04 65 71 41 05", "bureau@scierie-chenevral.example"),
    (6, "Digitorel", "FR00000000106", iban("FR", "00000000000000000010600"), "01 99 00 41 06", "facturation@digitorel.example"),
    (7, "Ventarel", "FR00000000107", iban("FR", "00000000000000000010700"), "03 53 01 41 07", "facturation@ventarel.example"),
]
ORDERS = {  # number: supplier, days ago, lines (label, reference, ordered, received, price)
    "PO-2026-0003": (1, 41, [(("Spindle 9 kW", "Broche 9 kW"), "HM-S9", "1", "1", "4860.00"),
                             (("Fitting on site", "Pose sur place"), "HM-FIT", "1", "1", "640.00")]),
    "PO-2026-0009": (7, 27, [(("Yearly service of 4 units", "Entretien annuel de 4 appareils"), "VT-SERV4", "1", "1", "1180.00")]),
    "PO-2026-0011": (4, 24, [(("Band saw blade, 3 m", "Lame de scie à ruban, 3 m"), "LX-300", "40", "40", "17.50"),
                             (("Circular blade, 250 mm", "Lame circulaire, 250 mm"), "LX-C250", "6", "6", "42.00")]),
    "PO-2026-0012": (2, 22, [(("Natural linen, metre", "Lin naturel, mètre"), "TX-LIN", "180", "180", "14.80"),
                             (("Grey wool felt, metre", "Feutre de laine gris, mètre"), "TX-FELT", "60", "60", "21.30")]),
    "PO-2026-0014": (5, 19, [(("Oak board 27 mm, m²", "Planche de chêne 27 mm, m²"), "VB-27", "120", "100", "38.40"),
                             (("Oak board 41 mm, m²", "Planche de chêne 41 mm, m²"), "VB-41", "40", "40", "52.10"),
                             (("Planing, m²", "Rabotage, m²"), "VB-RAB", "140", "140", "6.20")]),
    "PO-2026-0016": (6, 13, [(("Tablet, 11 inch", "Tablette 11 pouces"), "DG-T11", "2", "2", "349.00"),
                             (("Wall mount", "Support mural"), "DG-WM", "2", "2", "39.00")]),
    "PO-2026-0018": (3, 12, [(("Pallet, Lyon to Paris", "Palette, Lyon vers Paris"), "VK-PAL", "14", "14", "62.00")]),
    "PO-2026-0020": (3, 9, [(("Pallet, Lyon to Lille", "Palette, Lyon vers Lille"), "VK-PAL-L", "9", "9", "71.00")]),
    # These two have no invoice yet: they are for the examples to add by hand.
    "PO-2026-0022": (4, 7, [(("Sanding disc, box of 100", "Disque abrasif, boîte de 100"), "LX-D150", "8", "8", "46.00")]),
    "PO-2026-0023": (6, 6, [(("Barcode scanner", "Lecteur de codes-barres"), "DG-BC2", "4", "4", "118.00")]),
}


def invoice(order_number: str, number: str, day: date, language: str, changes: dict | None = None, extra=(), **fields) -> Invoice:
    """The invoice a supplier would send for an order. `changes` puts a mistake on a line: {(0, "price"): "18.90"}."""
    supplier = SUPPLIERS[ORDERS[order_number][0] - 1]
    lines = []
    for i, (label, code, ordered, received, price) in enumerate(ORDERS[order_number][2]):
        quantity = D((changes or {}).get((i, "quantity"), received))
        price = D((changes or {}).get((i, "price"), price))
        lines.append(Line(label[language == "fr"], code, quantity, price, cents(quantity * price), D(20)))
    lines += [Line(label[language == "fr"], "", D(1), D(price), D(price), D(20)) for label, price in extra]
    net = sum(line.total for line in lines)
    vat = cents(net * D("0.2")) + D(fields.pop("vat_error", 0))
    result = Invoice(number, day, day + timedelta(days=30), "EUR", supplier[1], supplier[2], supplier[3], order_number,
                     lines, net, vat, net + vat, net + vat)
    for name, value in fields.items():
        setattr(result, name, value)
    return result


def files(today: date, language: str) -> list[tuple[str, bytes]]:
    """The ten files, as they would arrive by e-mail."""
    def ago(days: int) -> date:
        return today - timedelta(days=days)

    def paper(x: Invoice) -> bytes:
        return writers.pdf(x, language, writers.cii(x))

    linen = invoice("PO-2026-0012", "2026/1187", ago(16), language)
    pallets = invoice("PO-2026-0020", "VL26-3377", ago(2), language, order="")
    register = Invoice("ETR-2027-00418", ago(3), ago(-5), "EUR", "Europa Trade Register", "", iban("CY", "000000000000000000000418"), "",
                       [Line(("Entry in the register, 2027", "Inscription au registre 2027")[language == "fr"], "",
                             D(1), D("598.00"), D("598.00"), D(0))],
                       D("598.00"), D(0), D("598.00"), D("598.00"))
    service = invoice("PO-2026-0009", "VT-5530", ago(4), language, iban=iban("LT", "0000000000900777"))
    return [
        ("HM-88214.pdf", paper(invoice("PO-2026-0003", "HM-88214", ago(18), language))),
        ("linandre-2026-1187.xml", writers.ubl(linen)),
        ("VL26-3301.xml", writers.ubl(invoice("PO-2026-0018", "VL26-3301", ago(9), language))),
        ("lamorane-F1188.pdf", paper(invoice("PO-2026-0011", "F-2026-1188", ago(8), language,
                                          extra=[(("Handling fee", "Frais de dossier"), "35.00")]))),
        ("chenevral-4471.pdf", paper(invoice("PO-2026-0014", "4471", ago(6), language,
                                           {(0, "quantity"): "120", (1, "price"): "54.90"}))),
        ("DG-20981.xml", writers.ubl(invoice("PO-2026-0016", "DG-20981", ago(5), language, vat_error="15.52"))),
        ("ventarel-VT-5530.pdf", paper(service)),
        ("reminder-linandre.pdf", paper(linen)),
        ("ETR-2027-00418.pdf", paper(register)),
        ("VL26-3377.xml", writers.ubl(pallets)),
    ]


def examples(today: date, language: str) -> dict[str, bytes]:
    """Two more to add by hand: a correct one, and one where a price has gone up."""
    right = invoice("PO-2026-0022", "F-2026-1203", today, language)
    wrong = invoice("PO-2026-0023", "DG-21044", today, language, {(0, "price"): "139.00"})
    return {"lamorane-F-2026-1203.pdf": writers.pdf(right, language, writers.cii(right)), "DG-21044.xml": writers.ubl(wrong)}


def fill(conn: sqlite3.Connection, now: datetime, language: str = "en") -> None:
    conn.executemany("INSERT INTO suppliers VALUES (?, ?, ?, ?, ?, ?)", SUPPLIERS)
    for number, (supplier_id, days, lines) in ORDERS.items():
        conn.execute("INSERT INTO orders VALUES (?, ?, ?)", (number, supplier_id, (now.date() - timedelta(days=days)).isoformat()))
        for label, code, ordered, received, price in lines:
            conn.execute("INSERT INTO order_lines (order_number, label, code, ordered, received, price) VALUES (?, ?, ?, ?, ?, ?)",
                         (number, label[language == "fr"], code, ordered, received, price))
    arrivals = [(17, 9, 12), (15, 14, 40), (8, 10, 5), (7, 11, 31), (5, 8, 47), (4, 16, 20), (3, 9, 26), (2, 15, 3), (1, 10, 14), (1, 17, 32)]
    for (name, content), (days, hour, minute) in zip(files(now.date(), language), arrivals):
        moment = (now - timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        ledger.receive(conn, content, name, moment)
