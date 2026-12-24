"""The application as people use it: every test goes through the real pages."""
import re
import string
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest import mock
from urllib.parse import unquote
from xml.etree import ElementTree

import app
import demo
import einvoice
import i18n
import ledger
import matching
import payments
import writers
from tests.client import Client
from texts import TEXTS

NOW = datetime(2026, 12, 23, 10, 40)
BANK = {"p": "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09"}
# The invoices of the demonstration, in their order of arrival.
HOLZMEK, LINANDRE, VERLINK, LAMORANE, CHENEVRAL, DIGITOREL, VENTAREL, COPY, REGISTER, PALLETS = range(1, 11)


class AppTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        app.open_folder(self.folder, NOW)
        self.db = ledger.connect(self.folder / "invoices.db")
        self.addCleanup(self.db.close)
        self.app = app.make_app(self.folder, b"secret for the tests", clock=lambda: NOW)
        self.visitor = self.visit()

    def visit(self, language="en"):
        client = Client(self.app)
        client.get("/?lang=" + language)
        client.get("/pay")  # a page with a form gives the visitor its key
        return client

    def entry(self, invoice_id):
        return ledger.get(self.db, invoice_id)

    def status(self, invoice_id):
        return self.entry(invoice_id).status

    def receive(self, invoice, write=writers.ubl):
        return ledger.receive(self.db, write(invoice), "test.xml", NOW)[0]

    def upload(self, content, name="invoice.xml", visitor=None):
        visitor = visitor or self.visitor
        token = re.search(r'name="_csrf" value="([^"]+)"', visitor.get("/add").text)[1]
        body = b"".join([
            b'--x\r\nContent-Disposition: form-data; name="_csrf"\r\n\r\n', token.encode(),
            b'\r\n--x\r\nContent-Disposition: form-data; name="file"; filename="', name.encode(), b'"\r\n\r\n', content, b"\r\n--x--\r\n",
        ])
        return visitor.request("POST", "/add", body, CONTENT_TYPE="multipart/form-data; boundary=x")

    # Receiving

    def test_what_the_checks_say_of_the_demonstration(self):
        verdicts = {i: self.entry(i).verdict for i in range(1, 11)}
        self.assertEqual([i for i, v in verdicts.items() if v == "ready"], [HOLZMEK, LINANDRE, VERLINK])
        self.assertEqual([i for i, v in verdicts.items() if v == "blocked"], [VENTAREL, COPY, REGISTER])
        self.assertEqual(sum(self.entry(i).excess for i in verdicts), D("4872.52"))
        self.assertIn("€4,872.52", self.visitor.get("/").text)

    def test_a_correct_invoice_needs_nobody(self):
        name, content = next(iter(demo.examples(NOW.date(), "en").items()))
        page = self.upload(content, name)
        self.assertEqual((page.status, page.location), (303, "/invoices/11"))
        self.assertEqual(self.status(11), "accepted")
        self.assertIn("Checked: everything agrees", self.visitor.get(page.location).text)

    def test_the_same_file_twice(self):
        content = demo.examples(NOW.date(), "en")["DG-21044.xml"]
        self.assertEqual(self.upload(content).location, self.upload(content).location)
        self.assertIn("This file was already there", self.visitor.get("/invoices/11").text)

    def test_the_same_number_written_differently(self):
        copy = demo.invoice("PO-2026-0012", "2026-1187", NOW.date(), "en")
        entry = self.entry(self.receive(copy))
        self.assertEqual((entry.checks[0].result, entry.can_be_accepted), ("same", False))

    def test_the_same_number_a_year_later_is_only_a_question(self):
        later = demo.invoice("PO-2026-0022", "2026/1187", NOW.date() + timedelta(days=400), "en")
        later.vat_id, later.supplier = demo.SUPPLIERS[1][2], demo.SUPPLIERS[1][1]
        self.assertEqual(self.entry(self.receive(later)).checks[0].result, "alike")

    def test_the_same_number_from_another_supplier_is_nothing(self):
        other = demo.invoice("PO-2026-0022", "2026/1187", NOW.date(), "en")
        self.assertEqual(self.entry(self.receive(other)).checks[0].result, "ok")

    def test_a_refused_invoice_does_not_block_its_correction(self):
        same_number = self.receive(demo.invoice("PO-2026-0014", "4471", NOW.date(), "en"))
        self.assertEqual(self.entry(same_number).checks[0].result, "same")
        new_number = self.receive(demo.invoice("PO-2026-0014", "4471-B", NOW.date(), "en"))
        self.assertEqual(self.entry(new_number).checks[-1].result, "again")
        self.visitor.post(f"/invoices/{CHENEVRAL}/refuse", {"note": "Wrong quantity"})
        self.assertEqual(self.entry(same_number).verdict, "ready")
        self.assertEqual(self.entry(new_number).checks[-1].result, "again")  # now because of the one just above
        self.assertIn("Everything agrees now", self.visitor.get("/").text)

    def test_files_that_cannot_be_read(self):
        scan = writers.pdf(demo.invoice("PO-2026-0022", "1", NOW.date(), "en"))
        for content, words in ((b"", "Choose a file first"), (b"hello", "not an electronic invoice"), (scan, "contains no data")):
            page = self.upload(content)
            self.assertEqual(page.status, 422)
            self.assertIn(words, page.text)

    def test_a_scan_is_given_to_the_ai_and_stays_in_the_pile(self):
        x = demo.invoice("PO-2026-0022", "F-9", NOW.date(), "en")
        x.source, x.missing = "claude", ["due"]
        with_ai = app.make_app(self.folder, b"secret for the tests", ai=lambda content: x, clock=lambda: NOW)
        visitor = Client(with_ai)
        page = visitor.get(self.upload(writers.pdf(x), "scan.pdf", visitor).location).text
        self.assertEqual(self.status(11), "open")
        self.assertIn("Compare the figures with the original", page)
        self.assertIn("Not found on the page: due.", page)

    def test_the_ai_is_not_asked_when_the_file_holds_its_data(self):
        def ai(content):
            raise AssertionError("asked for nothing")

        x = demo.invoice("PO-2026-0022", "F-9", NOW.date(), "en")
        self.assertTrue(ledger.receive(self.db, writers.pdf(x, "en", writers.cii(x)), "a.pdf", NOW, ai)[1])
        with self.assertRaises(einvoice.Unreadable):
            ledger.receive(self.db, b"<Invoice", "a.xml", NOW, ai)

    def test_a_folder_with_a_damaged_file(self):
        source = self.folder / "mail"
        source.mkdir()
        for name, content in demo.examples(NOW.date(), "en").items():
            (source / name).write_bytes(content)
        (source / "broken.xml").write_bytes(b"<Invoice")
        (source / "notes.txt").write_bytes(b"not read")
        report = app.import_folder(self.db, source, NOW, i18n.Language(TEXTS, "en"))
        self.assertEqual([line.split(": ", 1)[1] for line in report],
                         ["This is not an electronic invoice we can read.", "Price above the order", "Ready to pay"])
        (source / "empty").mkdir()
        self.assertEqual(app.import_folder(self.db, source / "empty", NOW, i18n.Language(TEXTS, "fr")),
                         ["Il n'y a aucun fichier .pdf ou .xml dans ce dossier."])

    # Looking

    def test_the_wrong_figures_are_ringed(self):
        page = self.visitor.get(f"/invoices/{CHENEVRAL}").text
        self.assertEqual(re.findall(r"<mark>(.*?)</mark> <em>(.*?)</em>", page), [("120", "100 received"), ("54.90", "€52.10 agreed")])

    def test_every_page_in_both_languages(self):
        for language in ("en", "fr"):
            visitor = self.visit(language)
            for url in ["/", "/pay", "/done", "/add", *(f"/invoices/{i}" for i in range(1, 11))]:
                page = visitor.get(url)
                self.assertEqual(page.status, 200, url)
                self.assertNotIn("{", page.text, url)

    def test_every_text_exists_for_every_result(self):
        results = set(re.findall(r'Check\("(\w+)", (?:LOOK|BLOCK), "(\w+)"', Path(matching.__file__).read_text("utf-8")))
        results |= {("order", r) for r in ("missing", "suggested")} | {("lines", r) for r in ("again", "quantity")}
        self.assertGreater(len(results), 18)
        for name, result in results:
            for prefix in ("check", "why") if name == "reading" else ("check", "why", "pen"):
                self.assertIn(f"{prefix}.{name}.{result}", TEXTS)

    def test_both_languages_have_the_same_values(self):
        for key, pair in TEXTS.items():
            names = [sorted(name for _, name, _, _ in string.Formatter().parse(text) if name) for text in pair]
            self.assertEqual(names[0], names[1], key)

    def test_names_from_outside_are_escaped(self):
        x = demo.invoice("PO-2026-0022", "<b>1</b>", NOW.date(), "en", supplier="<script>alert(1)</script>")
        page = self.visitor.get(f"/invoices/{self.receive(x)}").text
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<b>1</b>", page)

    def test_the_original_file_is_only_downloaded(self):
        page = self.visitor.get(f"/invoices/{CHENEVRAL}/file")
        self.assertTrue(page.body.startswith(b"%PDF"))
        self.assertEqual(page.headers["Content-Disposition"], 'attachment; filename="chenevral-4471.pdf"')
        self.assertEqual(einvoice.read(page.body).number, "4471")

    # Deciding

    def test_accepting_a_difference_needs_a_reason(self):
        url = f"/invoices/{LAMORANE}/accept"
        self.assertEqual(self.visitor.post(url, {"note": "  "}).status, 422)
        self.assertEqual(self.status(LAMORANE), "open")
        self.assertEqual(self.visitor.post(url, {"note": "Agreed on the phone"}).status, 303)
        self.assertEqual(self.status(LAMORANE), "accepted")
        self.assertIn("Agreed on the phone", self.visitor.get(f"/invoices/{LAMORANE}").text)

    def test_a_copy_and_a_stranger_can_never_be_accepted(self):
        for invoice_id in (COPY, REGISTER):
            self.assertNotIn("/accept", self.visitor.get(f"/invoices/{invoice_id}").text)
            page = self.visitor.post(f"/invoices/{invoice_id}/accept", {"note": "please", "called": "1"})
            self.assertEqual((page.status, self.status(invoice_id)), (422, "open"))

    def test_a_new_account_needs_a_phone_call(self):
        old, url = self.entry(VENTAREL).supplier.iban, f"/invoices/{VENTAREL}/accept"
        self.assertEqual(self.visitor.post(url, {"note": "Ms Roche"}).status, 422)
        self.assertEqual(self.entry(VENTAREL).supplier.iban, old)
        self.visitor.post(url, {"note": "Ms Roche", "called": "1"})
        entry = self.entry(VENTAREL)
        self.assertEqual((entry.status, entry.supplier.iban), ("accepted", entry.invoice.iban))

    def test_changing_ones_mind_puts_the_former_account_back(self):
        old = self.entry(VENTAREL).supplier.iban
        self.visitor.post(f"/invoices/{VENTAREL}/accept", {"note": "Ms Roche", "called": "1"})
        self.visitor.post(f"/invoices/{VENTAREL}/reopen")
        entry = self.entry(VENTAREL)
        self.assertEqual((entry.status, entry.supplier.iban, entry.verdict), ("open", old, "blocked"))

    def test_the_message_to_the_supplier_is_ready(self):
        page = self.visitor.get(f"/invoices/{CHENEVRAL}").text
        self.assertIn("you invoice 120, we received 100", page)
        message = re.search(r'<textarea id="refuse-note"[^>]*>\n(.*?)</textarea>', page, re.DOTALL)[1]
        self.visitor.post(f"/invoices/{CHENEVRAL}/refuse", {"note": message})
        page = self.visitor.get(f"/invoices/{CHENEVRAL}").text
        self.assertIn("<p>Scierie Chenevral 4471 is refused.</p>", page)
        link = re.search(r'href="(mailto:[^"]+)"', page)[1]
        self.assertTrue(link.startswith("mailto:bureau@scierie-chenevral.example?subject=Your%20invoice%204471"))
        self.assertIn("54.90 instead of the €52.10 agreed", unquote(link))

    def test_nobody_answers_a_doubtful_sender(self):
        for invoice_id in (VENTAREL, REGISTER):
            self.assertIn("Nothing is sent to them", self.visitor.get(f"/invoices/{invoice_id}").text)
            self.visitor.post(f"/invoices/{invoice_id}/refuse", {"note": "Looks like\na fraud\nattempt\nto me"})
        self.assertNotIn("mailto:", self.visitor.get(f"/invoices/{REGISTER}").text)

    def test_adding_the_order_number_is_enough(self):
        self.visitor.post(f"/invoices/{PALLETS}/link", {"order": "PO-2026-0020"})
        self.assertEqual((self.status(PALLETS), self.entry(PALLETS).invoice.order), ("accepted", "PO-2026-0020"))
        self.assertIn("<p>Verlink VL26-3377 now has its order.</p>", self.visitor.get(f"/invoices/{PALLETS}").text)

    def test_an_order_that_does_not_exist_cannot_be_added(self):
        self.assertEqual(self.visitor.post(f"/invoices/{PALLETS}/link", {"order": "PO-9"}).status, 422)
        self.assertEqual(self.visitor.post(f"/invoices/{CHENEVRAL}/link", {"order": "PO-2026-0020"}).status, 422)

    def test_two_people_decide_at_the_same_time(self):
        results, read = [], ledger.get

        def read_slowly(conn, invoice_id):  # leaves the other one the time to read the same thing
            entry = read(conn, invoice_id)
            time.sleep(0.05)
            return entry

        def decide(action):
            conn = ledger.connect(self.folder / "invoices.db")
            try:
                action(conn)
                results.append("done")
            except ledger.NotAllowed as problem:
                results.append(problem.args[0])
            finally:
                conn.close()

        people = [
            threading.Thread(target=decide, args=(lambda c: ledger.accept(c, LAMORANE, "yes", False, NOW),)),
            threading.Thread(target=decide, args=(lambda c: ledger.refuse(c, LAMORANE, "no", NOW),)),
        ]
        with mock.patch.object(ledger, "get", read_slowly):
            for person in people:
                person.start()
            for person in people:
                person.join()
        self.assertEqual(sorted(results), ["done", "error.moved"])

    # Paying

    def transfers(self, run=1):
        root = ElementTree.fromstring(self.visitor.get(f"/runs/{run}").body)
        return {
            node.findtext("p:PmtId/p:EndToEndId", namespaces=BANK):
                (node.findtext("p:CdtrAcct/p:Id/p:IBAN", namespaces=BANK), D(node.findtext("p:Amt/p:InstdAmt", namespaces=BANK)))
            for node in root.iterfind(".//p:CdtTrfTxInf", BANK)
        }

    def test_the_file_for_the_bank(self):
        self.assertEqual(self.visitor.post("/pay").status, 303)
        self.assertIn("File 1 is ready", self.visitor.get("/pay").text)
        expected = {self.entry(i).invoice.number: (self.entry(i).supplier.iban, self.entry(i).invoice.total) for i in (HOLZMEK, LINANDRE, VERLINK)}
        self.assertEqual(self.transfers(), expected)
        root = ElementTree.fromstring(self.visitor.get("/runs/1").body)
        self.assertEqual(root.findtext(".//p:GrpHdr/p:CtrlSum", namespaces=BANK), "12372.00")
        self.assertEqual(root.findtext(".//p:ReqdExctnDt/p:Dt", namespaces=BANK), self.entry(HOLZMEK).invoice.due.isoformat())

    def test_nothing_is_paid_twice(self):
        self.visitor.post("/pay")
        self.assertEqual(self.visitor.post("/pay").status, 422)
        self.assertEqual(self.visitor.post(f"/invoices/{HOLZMEK}/reopen").status, 422)
        self.assertEqual(self.status(HOLZMEK), "sent")
        self.assertEqual(self.visitor.get("/runs/2").status, 404)

    def test_an_account_that_changes_after_the_acceptance_holds_the_payment(self):
        self.db.execute("UPDATE suppliers SET iban = ? WHERE name = 'Holzmek'", (demo.iban("DE", "000000000000999000"),))
        self.visitor.post("/pay")
        self.assertEqual(sorted(self.transfers()), ["2026/1187", "VL26-3301"])
        self.assertEqual((self.status(HOLZMEK), self.entry(HOLZMEK).verdict), ("open", "blocked"))
        self.assertIn("Held back", self.visitor.get(f"/invoices/{HOLZMEK}").text)

    def test_only_what_is_left_to_pay_is_paid_and_late_invoices_leave_tomorrow(self):
        x = demo.invoice("PO-2026-0022", "F-9", NOW.date(), "en", payable=D("100.00"), due=date(2026, 11, 1))
        self.receive(x)
        self.visitor.post("/pay")
        self.assertEqual(self.transfers()["F-9"][1], D("100.00"))
        self.assertIn(b"<ReqdExctnDt><Dt>2026-12-24</Dt></ReqdExctnDt>", self.visitor.get("/runs/1").body)

    def test_without_an_account_on_the_invoice_the_one_on_file_is_used(self):
        invoice_id = self.receive(demo.invoice("PO-2026-0022", "F-9", NOW.date(), "en", iban=""))
        self.visitor.post(f"/invoices/{invoice_id}/accept", {"note": "They forgot it"})
        self.visitor.post("/pay")
        self.assertEqual(self.transfers()["F-9"][0], self.entry(invoice_id).supplier.iban)

    def test_a_file_that_every_bank_accepts(self):
        self.assertEqual(payments.plain("Société d'été & fils <1>", 70), "Societe d'ete fils 1")
        self.assertEqual(payments.plain("a" * 100, 70), "a" * 70)
        self.assertEqual(payments._identifier("//F//18/"), "F/18")
        self.assertEqual(payments._identifier("№"), "No")
        self.assertEqual(payments._identifier("请"), "NOTPROVIDED")

    # Safety

    def test_history_cannot_be_rewritten(self):
        for order in ("UPDATE events SET note = 'x'", "DELETE FROM events"):
            with self.assertRaises(ledger.sqlite3.IntegrityError):
                self.db.execute(order)

    def test_a_forged_form_changes_nothing(self):
        self.assertEqual(self.visitor.post(f"/invoices/{LAMORANE}/accept", {"note": "x"}, token=False).status, 403)
        self.assertEqual(self.visitor.post("/pay", token=False).status, 403)
        self.assertEqual(self.status(LAMORANE), "open")

    def test_everything_on_a_page_is_read_at_the_same_instant(self):
        with mock.patch.object(app.pages, "pile", lambda ctx, entries: str(ctx.conn.in_transaction)):
            self.assertEqual(self.visitor.get("/").text, "True")

    def test_a_first_start_that_is_interrupted_starts_again_from_nothing(self):
        with mock.patch("demo.ledger.receive", side_effect=[None, KeyboardInterrupt]), self.assertRaises(KeyboardInterrupt):
            app.open_folder(self.folder / "new", NOW)
        app.open_folder(self.folder / "new", NOW)
        with closing(ledger.connect(self.folder / "new" / "invoices.db")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM invoices").fetchone()[0], PALLETS)

    def test_unknown_addresses(self):
        for url in ("/invoices/99", "/invoices/99/file", "/runs/9", "/examples/other.xml", "/static/../ledger.py"):
            self.assertEqual(self.visitor.get(url).status, 404, url)


if __name__ == "__main__":
    unittest.main()
