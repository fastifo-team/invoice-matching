"""The AI reader, with a stand-in for the service: what is sent, and what is done with each kind of answer."""
import base64
import inspect
import json
import os
import sys
import unittest
from datetime import date
from decimal import Decimal as D
from importlib.util import find_spec
from types import SimpleNamespace
from unittest import mock

import claude_reader
from einvoice import Unreadable

PDF = b"%PDF-1.7 a scanned page"
GOOD = {
    "is_invoice": True, "number": "4471", "day": "2026-12-17", "due": None, "currency": "EUR", "supplier": "Chenevral",
    "vat_id": "FR 105", "iban": "de94 0000 0000 0000 1010 00", "order": "PO-1", "net": "384.00", "vat": "76.80", "total": "460.80",
    "payable": None,
    "lines": [{"label": "Oak board", "code": None, "quantity": "10", "price": "38.40", "total": "384.00", "vat_rate": "20"}],
}


class Busy(Exception):
    pass


class WrongKey(Exception):
    pass


class StandIn:
    """Answers like the service, and remembers what it was asked."""

    def __init__(self, answer=None, stop="end_turn", error=None, text=None):
        self.answer, self.stop, self.error, self.text, self.asked = answer, stop, error, text, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **asked):
        self.asked.append(asked)
        if self.error:
            raise self.error
        text = self.text if self.text is not None else json.dumps(self.answer)
        content = [SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)]
        return SimpleNamespace(stop_reason=self.stop, content=content if text else [])


def read(client):
    return claude_reader.make_reader(client, Busy)(PDF)


class Reading(unittest.TestCase):
    def test_what_is_sent(self):
        client = StandIn(GOOD)
        read(client)
        document, question = client.asked[0]["messages"][0]["content"]
        self.assertEqual(base64.b64decode(document["source"]["data"]), PDF)
        self.assertEqual(question["type"], "text")

    def test_every_object_of_the_form_is_closed(self):
        form = claude_reader.SCHEMA
        for part in (form, form["properties"]["lines"]["items"]):
            self.assertEqual(part["required"], list(part["properties"]))
            self.assertIs(part["additionalProperties"], False)

    def test_what_is_understood(self):
        x = read(StandIn(GOOD))
        self.assertEqual((x.number, x.day, x.total, x.payable), ("4471", date(2026, 12, 17), D("460.80"), D("460.80")))
        self.assertEqual((x.iban, x.vat_id), ("DE94000000000000101000", "FR105"))
        self.assertEqual((x.source, x.missing), ("claude", ["due"]))

    def test_an_unreadable_figure_stays_a_question(self):
        x = read(StandIn({**GOOD, "iban": None, "vat": None}))
        self.assertEqual((x.iban, x.missing), ("", ["due", "iban", "vat"]))

    def test_every_other_answer(self):
        cases = {
            "busy": (StandIn(error=Busy()), "file.ai_busy"),
            "refused": (StandIn(GOOD, stop="refusal"), "file.ai_failed"),
            "cut short": (StandIn(GOOD, stop="max_tokens"), "file.ai_failed"),
            "wrong form": (StandIn(GOOD, stop="schema_enforcement_failed"), "file.ai_failed"),
            "not JSON": (StandIn(text="Here is"), "file.ai_failed"),
            "empty": (StandIn(text=""), "file.ai_failed"),
            "a field is missing": (StandIn({"is_invoice": True}), "file.ai_failed"),
            "wrong date": (StandIn({**GOOD, "day": "17/12/2026"}), "file.ai_failed"),
            "another document": (StandIn({**GOOD, "is_invoice": False}), "file.not_invoice"),
            "no total": (StandIn({**GOOD, "total": None}), "file.incomplete"),
            "no lines": (StandIn({**GOOD, "lines": []}), "file.incomplete"),
            "amount in words": (StandIn({**GOOD, "total": "four hundred"}), "file.incomplete"),
        }
        for name, (client, expected) in cases.items():
            with self.subTest(name), self.assertRaises(Unreadable) as caught:
                read(client)
            self.assertEqual(caught.exception.args[0], expected, name)

    def test_a_wrong_key_is_not_hidden(self):
        with self.assertRaises(WrongKey):
            read(StandIn(error=WrongKey()))


class WithoutTheLibrary(unittest.TestCase):
    def test_it_says_what_to_install(self):
        with mock.patch.dict(sys.modules, {"anthropic": None}), self.assertRaisesRegex(SystemExit, "pip install anthropic"):
            claude_reader.connect()


@unittest.skipUnless(find_spec("anthropic"), "pip install anthropic")
class OfficialLibrary(unittest.TestCase):
    """Nothing is asked from the service: only that the library knows everything we use."""

    def test_it_knows_what_we_send_and_the_errors_we_expect(self):
        import anthropic

        client = StandIn(GOOD)
        read(client)
        create = anthropic.Anthropic(api_key="not a key").beta.messages.create
        self.assertLessEqual(set(client.asked[0]), set(inspect.signature(create).parameters))
        with mock.patch.dict(os.environ, ANTHROPIC_API_KEY="not a key"):
            self.assertTrue(callable(claude_reader.connect()))


if __name__ == "__main__":
    unittest.main()
