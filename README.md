# Invoice matching

**Each supplier invoice is compared with what was ordered and what was received, before anybody pays it.**

[Version française](README.fr.md). A demonstration by [Fastifo](https://fastifo.com): the company Orvane, its suppliers and their invoices are invented.

![An invoice with two figures ringed in red: more than was received, and a price above the order](docs/en.png)

## What it changes

Of the ten invoices in this demonstration, three are right and go straight to payment. The other seven are stopped, with €4,872.52 charged in excess:

| What arrives | What the program says |
|---|---|
| A “reminder” that is an invoice already received | Already received: do not pay it |
| A known supplier who gives a new bank account | Call them before paying, on the number you already have. This is how false suppliers get paid |
| An official-looking “trade register” nobody has heard of | Unknown supplier, no order |
| 120 m² of boards when 100 were received, and a price above the order | €880.00 too much, with both figures ringed in red |
| A handling fee that nobody ordered | €35.00 too much |
| VAT that does not add up | €15.52 too much |
| A correct invoice without an order number | It suggests the order that matches; you confirm |

The message to the supplier is already written. What is right is paid with one file for the bank (SEPA transfers), and nothing can be paid twice.

![The list: blocked invoices first, then the differences to settle](docs/detail-en.png)

## Electronic invoices

Since 1 September 2026, every company subject to VAT in France must be able to [receive electronic invoices](https://entreprendre.service-public.gouv.fr/actualites/A18953?lang=fr). They hold data, not only a page to look at, so there is nothing to type again. This program reads the [three formats that are accepted](https://www.impots.gouv.fr/factures-norme-afnor): UBL, CII and Factur-X (ZUGFeRD in Germany).

A scan holds no data. With `python3 app.py --ai claude` it is read by an AI, and never paid before a person has looked at it.

## Try it

You need Python 3.10 or later, and nothing else. On Windows, write `python` instead of `python3`.

```bash
git clone https://github.com/fastifo-team/invoice-matching.git
cd invoice-matching
python3 app.py
```

Then open http://127.0.0.1:8000. Click on “Add an invoice”: two examples can be downloaded there, one that is right and one whose price has gone up. Or give it an electronic invoice of your own: everything stays on your machine.

`python3 app.py import FOLDER` reads a whole folder.

## When things go wrong

| What happens | What the program does |
|---|---|
| The same invoice comes back with its number written differently | It is recognised |
| Two people decide on the same invoice at the same time | One decision counts |
| The bank account changes between the approval and the payment | The payment is held |
| A supplier makes a mistake in your favour | It is shown, and costs nothing |
| A file is damaged, or built to do harm | It is refused, and the others go through |

## In your company

We would connect it to the orders and receipts of your software, to your approval rules, and to the platform or the mailbox where your invoices arrive.

What this demonstration leaves out: signing in, and pages to add suppliers or receipts. Credit notes and other currencies are left to a person. What it has not been through: the payment file has to be tried with your bank's test service, and the AI has only been tested with a stand-in for the real service. The sample PDFs imitate Factur-X, without being certified PDF/A-3 files.

## Inside

Python, with its standard library only, and Anthropic's official library if you want scans to be read.

| File | What it holds |
|---|---|
| [matching.py](matching.py) | The checks, one function each |
| [einvoice.py](einvoice.py) | Reads UBL, CII and Factur-X into one kind of invoice |
| [claude_reader.py](claude_reader.py) | Reads scans with the AI |
| [ledger.py](ledger.py) | Invoices, orders, receipts and decisions, kept in SQLite |
| [payments.py](payments.py) | The file for the bank (pain.001) |
| [app.py](app.py), [pages.py](pages.py), [texts.py](texts.py) | The pages, in English and in French |
| [demo.py](demo.py), [writers.py](writers.py) | The invented company, and the invoices of its suppliers |
| [web.py](web.py), [i18n.py](i18n.py) | The small base shared by our demonstrations |

`python3 -m unittest` runs the 77 tests.

## Contact

Do you check your supplier invoices by hand, or not at all? [Write to us](https://fastifo.com/contact).

© 2026 Fastifo. You may read and run this code to judge our work. For any other use, [ask us](LICENSE).
