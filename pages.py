"""The HTML of every page. Texts come from texts.py, values are escaped by web.tpl."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Callable
from urllib.parse import quote

import ledger
from i18n import LANGUAGES, Language
from ledger import Entry
from matching import BLOCK, LEVELS, OK, Check, spaced
from web import Request, Safe, esc, tpl, with_query

ICONS = {
    "ok": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "look": '<path d="M12 5v9M12 18.5v.01"/>',
    "block": '<path d="M7 7l10 10M17 7L7 17"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "back": '<path d="M15 5l-7 7 7 7"/>',
    "file": '<path d="M7 3h7l4 4v14H7zM14 3v4h4"/>',
    "down": '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
    "phone": '<path d="M6 4h4l1.5 4.5L9 10a11 11 0 005 5l1.5-2.5L20 14v4a2 2 0 01-2 2A14 14 0 014 6a2 2 0 012-2z"/>',
}
MONEY = {"expected", "found", "total", "price", "agreed"}


@dataclass
class Context:
    """What every page needs to know about the visit in progress."""

    req: Request
    conn: object
    t: Language
    now: datetime


def icon(name: str) -> Safe:
    return Safe(f'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">{ICONS[name]}</svg>')


def csrf(ctx: Context) -> Safe:
    return tpl('<input type="hidden" name="_csrf" value="{v}">', v=ctx.req.csrf_token())


def figure(t: Language, value: Decimal, places: int = 0) -> str:
    """As many decimals as the number has, four at most, and never fewer than `places`."""
    needed = min(4, max(places, -value.normalize().as_tuple().exponent))
    text = f"{value:,.{needed}f}"
    return text.replace(",", "\u00a0").replace(".", ",") if t.code == "fr" else text


def money(t: Language, value: Decimal, currency: str = "EUR") -> str:
    text = figure(t, value, 2)
    if currency != "EUR":
        return f"{text}\u00a0{currency}"
    return f"{text}\u00a0€" if t.code == "fr" else f"€{text}"


def problems(entry: Entry) -> list[Check]:
    """What a person has to look at, the most serious first."""
    return sorted((c for c in entry.checks if c.level != OK), key=lambda c: -LEVELS.index(c.level))


def say(t: Language, prefix: str, check: Check) -> str:
    """The text of a check, with its values written for a reader."""
    values = {}
    for name, value in check.values.items():
        if isinstance(value, Decimal):
            value = money(t, value) if name in MONEY else figure(t, value)
        values[name] = t.day(value) if isinstance(value, date) else value
    return t(f"{prefix}.{check.name}.{check.result}", **values)


def layout(ctx: Context, title: str, body: Safe, current: str = "") -> Safe:
    t, counts = ctx.t, ledger.counts(ctx.conn)
    links = [
        tpl('<a href="{h}"{c}>{l}{n}</a>', h=href, l=t(key), c=Safe(' aria-current="page"') if key == current else "",
            n=tpl(" <b>{n}</b>", n=count) if count else "")
        for href, key, count in (("/", "nav.check", counts.get("open")), ("/pay", "nav.pay", counts.get("accepted")),
                                 ("/done", "nav.done", 0))
    ]
    languages = [
        tpl('<a href="{h}" lang="{c}" title="{n}"{a}>{u}</a>', h=with_query(ctx.req.path, lang=code), c=code,
            n=name, u=code.upper(), a=Safe(' aria-current="true"') if code == t.code else "")
        for code, name in LANGUAGES.items()
    ]
    return tpl(
        """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Orvane</title>
<link rel="icon" href="/static/icon.svg">
<link rel="stylesheet" href="/static/base.css">
<link rel="stylesheet" href="/static/app.css">
<script src="/static/app.js" defer></script>
</head>
<body>
<header class="bar">
<a class="brand" href="/"><img src="/static/icon.svg" alt="" width="28" height="28">orvane<span>{app}</span></a>
<nav>{links}</nav>
<a class="plain add" href="/add">{plus}<span>{add}</span></a>
<div class="langs">{languages}</div>
</header>
{said}<main>{body}</main>
<footer class="foot"><p>{footer}</p><a href="https://fastifo.com">fastifo.com</a></footer>
</body>
</html>""",
        lang=t.code, title=title, app=t("app"), links=links, plus=icon("plus"), add=t("nav.add"), languages=languages,
        said=_said(ctx), body=body, footer=t("footer"),
    )


def _said(ctx: Context) -> Safe | str:
    """What has just happened, with the way back when there is one."""
    said, undo = ctx.req.session.pop("said", None), ""
    if said and "run" in said:
        return tpl('<div class="said" role="status"><p>{m}</p><a class="quiet" href="/runs/{id}">{l}</a></div>',
                   m=ctx.t("said.run", n=said["run"]), id=said["run"], l=ctx.t("pay.download"))
    entry = ledger.get(ctx.conn, said["id"]) if said else None
    if not entry:
        return ""
    if entry.status in ("accepted", "refused"):
        undo = tpl('<form method="post" action="/invoices/{id}/reopen">{csrf}<button class="quiet">{l}</button></form>',
                   id=entry.id, csrf=csrf(ctx), l=ctx.t("said.undo"))
    message = ctx.t(said["what"], name=entry.invoice.supplier, number=entry.invoice.number)
    return tpl('<div class="said" role="status"><p>{m}</p>{undo}</div>', undo=undo, m=message[0].upper() + message[1:])


def lead(title: str, text: object = "") -> Safe:
    return tpl('<section class="lead"><h1>{a}</h1>{b}</section>', a=title, b=tpl("<p>{x}</p>", x=text) if text else "")


def error(ctx: Context, status: int, text: str) -> Safe:
    title = ctx.t("error.title", status=status)
    return layout(ctx, title, tpl('{a}<p><a class="button" href="/">{b}</a></p>', a=lead(title, text), b=ctx.t("error.home")))


# ---------------------------------------------------------------- the pile of invoices


def pile(ctx: Context, entries: list[Entry]) -> Safe:
    t = ctx.t
    if not entries:
        return layout(ctx, t("nav.check"), lead(t("pile.empty"), t("pile.empty_lead")), "nav.check")
    excess, ready = sum(e.excess for e in entries), ledger.counts(ctx.conn).get("accepted", 0)
    sentences = [t("pile.excess", amount=money(t, excess))] if excess else []
    sentences += [t.count("pile.ready", ready)] if ready else []
    groups = [
        _group(ctx, t(title), [e for e in entries if e.verdict == verdict], _reasons)
        for verdict, title in (("ready", "pile.agreed"), ("blocked", "pile.blocked"), ("look", "pile.look"))
    ]
    return layout(ctx, t("nav.check"), tpl("{a}{b}", a=lead(t.count("pile.title", len(entries)), " ".join(sentences)), b=groups),
                  "nav.check")


def done(ctx: Context, entries: list[Entry]) -> Safe:
    t = ctx.t
    if not entries:
        return layout(ctx, t("nav.done"), lead(t("done.empty"), t("done.empty_lead")), "nav.done")
    groups = [
        _group(ctx, t("done." + status), [e for e in entries if e.status == status], middle)
        for status, middle in (("sent", lambda t, entry: t("pay.file", n=entry.run_id)), ("refused", _reasons))
    ]
    return layout(ctx, t("nav.done"), tpl("{a}{b}", a=lead(t("done.title")), b=groups), "nav.done")


def _group(ctx: Context, title: str, entries: list[Entry], middle: Callable = lambda t, entry: "") -> Safe | str:
    """Invoices, the first to pay on top. `middle` says what to write in the middle of each line."""
    if not entries:
        return ""
    first_due = sorted(entries, key=lambda e: e.invoice.due or date.max)
    return tpl('<section class="group">{t}<ul>{rows}</ul></section>', t=tpl("<h2>{t}</h2>", t=title) if title else "",
               rows=[_row(ctx, entry, middle) for entry in first_due])


def _reasons(t: Language, entry: Entry) -> list[Safe]:
    return [tpl("<i>{x}</i>", x=say(t, "check", c)) for c in problems(entry)]


def _row(ctx: Context, entry: Entry, middle: Callable) -> Safe:
    t, invoice = ctx.t, entry.invoice
    return tpl(
        '<li><a href="/invoices/{id}"><span class="who"><strong>{name}</strong><small>{number}</small></span>'
        '<span class="why">{why}</span><span class="when">{due}</span>'
        '<span class="sum"><strong>{total}</strong>{excess}</span></a></li>',
        id=entry.id, name=invoice.supplier, number=invoice.number, why=middle(t, entry),
        due=_due(ctx, invoice.due) if entry.status in ("open", "accepted") else "",
        total=money(t, invoice.payable, invoice.currency),
        excess=tpl("<em>{x}</em>", x=t("excess", amount=money(t, entry.excess))) if entry.status == "open" and entry.excess else "",
    )


def _due(ctx: Context, due: date | None) -> str:
    if due is None:
        return ctx.t("due.none")
    days = (due - ctx.now.date()).days
    return ctx.t("due.today") if days == 0 else ctx.t.count("due.in" if days > 0 else "due.late", abs(days))


# ---------------------------------------------------------------- one invoice


def invoice(ctx: Context, entry: Entry, problem: str = "", typed: dict | None = None) -> Safe:
    t = ctx.t
    passed = [c for c in entry.checks if c.level == OK]
    checks = [
        tpl('<li class="{level}">{i}<div><strong>{title}</strong>{why}</div></li>', level=c.level, i=icon(c.level),
            title=say(t, "check", c), why=_why(ctx, entry, c) if c.level != OK else "")
        for c in [*problems(entry), *passed]
    ]
    body = tpl(
        '<div class="two"><div>{paper}</div><div class="side"><h2 class="verdict">{verdict}</h2>'
        '<ul class="checks">{checks}</ul>{decision}{history}</div></div>',
        paper=_paper(ctx, entry), verdict=_verdict(t, entry), checks=checks,
        decision=_decision(ctx, entry, problem, typed or {}) if entry.status == "open" else _outcome(ctx, entry),
        history=_history(ctx, entry),
    )
    section = {"open": "nav.check", "accepted": "nav.pay"}.get(entry.status, "nav.done")
    return layout(ctx, f"{entry.invoice.supplier} {entry.invoice.number}", body, section)


def _verdict(t: Language, entry: Entry) -> str:
    if entry.status != "open":
        return t("outcome." + entry.status, run=entry.run_id)
    if entry.verdict == "ready":
        return t("verdict.ready")
    if not entry.can_be_accepted:
        return t("verdict.blocked")
    if entry.bank_changed:
        return t("verdict.call")
    return t("excess", amount=money(t, entry.excess)) if entry.excess else t("verdict.look")


def _why(ctx: Context, entry: Entry, check: Check) -> Safe:
    t, more = ctx.t, ""
    if check.name == "twin":
        more = tpl(' <a href="/invoices/{id}">{l}</a>', id=check.values["id"], l=t("why.twin.open"))
    if check.result == "suggested" and entry.status == "open":
        more = tpl('<form method="post" action="/invoices/{id}/link">{csrf}<input type="hidden" name="order" value="{o}">'
                   '<button class="button">{l}</button></form>', id=entry.id, csrf=csrf(ctx), o=check.values["order"], l=t("link"))
    return tpl("<p>{a}</p>{b}" if check.result == "suggested" else "<p>{a}{b}</p>", a=say(t, "why", check), b=more)


def _paper(ctx: Context, entry: Entry) -> Safe:
    """The invoice as it was read. A wrong figure is ringed in red, with the right one next to it."""
    t, x = ctx.t, entry.invoice
    marks = {c.place: say(t, "pen", c) for c in reversed(problems(entry)) if c.place}

    def pen(place: str, shown: str) -> Safe:
        if place not in marks:
            return esc(shown)
        return tpl("<mark>{v}</mark> <em>{n}</em>", v=shown or "?", n=marks[place])

    facts = [("number", x.number, "number"), ("day", t.day(x.day), ""), ("due", t.day(x.due) if x.due else "", ""),
             ("order", x.order, "order")]
    lines = [
        tpl("<tr><td>{label}</td><td>{q}</td><td>{p}</td><td>{a}</td></tr>", label=pen(f"line.{i}.label", line.label),
            q=pen(f"line.{i}.quantity", figure(t, line.quantity)), p=pen(f"line.{i}.price", figure(t, line.price, 2)),
            a=pen(f"line.{i}.total", figure(t, line.total, 2)))
        for i, line in enumerate(x.lines)
    ]
    totals = [("net", x.net), ("vat", x.vat), ("total", x.total)] + [("payable", x.payable)] * (x.payable != x.total)
    missing = t("source.missing", fields=", ".join(t("paper." + k).lower() for k in x.missing)) if x.missing else ""
    return tpl(
        '<article class="paper"><header><div><h1>{name}</h1>{unknown}<p>{vat_id}</p></div><dl>{facts}</dl></header>'
        '<table><thead><tr><th>{h1}</th><th>{h2}</th><th>{h3}</th><th>{h4}</th></tr></thead><tbody>{lines}</tbody></table>'
        '<dl class="totals">{totals}</dl><p class="account"><span>{account}</span> {iban}</p></article>'
        '<p class="origin">{read} {missing} <a href="/invoices/{id}/file">{file}</a></p>',
        name=x.supplier, vat_id=x.vat_id, unknown=tpl("<em>{n}</em>", n=marks["supplier"]) if "supplier" in marks else "",
        facts=[tpl("<div><dt>{k}</dt><dd>{v}</dd></div>", k=t("paper." + key), v=pen(place, shown))
               for key, shown, place in facts if shown or place],
        h1=t("paper.item"), h2=t("paper.quantity"), h3=t("paper.price"), h4=t("paper.amount"), lines=lines,
        totals=[tpl('<div class="{k}"><dt>{l}</dt><dd>{v}</dd></div>', k=key, l=t("paper." + key),
                    v=pen(key, money(t, value, x.currency))) for key, value in totals],
        account=t("paper.iban"), iban=pen("iban", spaced(x.iban)), read=t("source." + x.source), missing=missing,
        id=entry.id, file=t("paper.file"),
    )


# ---------------------------------------------------------------- deciding


def _decision(ctx: Context, entry: Entry, problem: str, typed: dict) -> Safe:
    """The likely answer is open, the other one is a click away."""
    t = ctx.t
    refuse, accept = _refuse(ctx, entry, problem, typed), ""
    if entry.can_be_accepted:
        accept = _accept(ctx, entry, problem, typed)
    if entry.verdict == "ready" or entry.bank_changed:
        first, second = accept, refuse
    else:
        first, second = refuse, accept
    settled = any(c.result == "suggested" for c in entry.checks)  # there is a better button just above
    return tpl('<div class="decide">{a}{b}</div>', a=first(not settled), b=second(False) if second else "")


def _folded(title: str, form: Safe, is_open: bool) -> Safe:
    return tpl('<details{o}><summary>{t}</summary>{f}</details>', o=Safe(" open") if is_open else "", t=title, f=form)


def _accept(ctx: Context, entry: Entry, problem: str, typed: dict):
    t = ctx.t
    title = t("accept.new_bank" if entry.bank_changed else "accept.title")
    called = tpl(
        '<label class="tick"><input type="checkbox" name="called" value="1" required{c}><span>{l}</span></label>',
        c=Safe(" checked") if typed.get("called") else "", l=t("accept.called", phone=entry.supplier.phone),
    ) if entry.bank_changed else ""
    note = tpl(
        '<label for="accept-note">{l}</label><input id="accept-note" name="note" maxlength="300" value="{v}" required>',
        l=t("accept.who" if entry.bank_changed else "accept.note"), v=typed.get("accept", ""),
    ) if entry.verdict != "ready" else ""
    form = tpl(
        '<form method="post" action="/invoices/{id}/accept">{csrf}{problem}{called}{note}<button class="button">{b}</button></form>',
        id=entry.id, csrf=csrf(ctx), called=called, note=note, b=t("accept.button"),
        problem=_problem(t, problem) if typed.get("form") == "accept" else "",
    )
    return lambda is_open: _folded(title, form, is_open or typed.get("form") == "accept")


def _refuse(ctx: Context, entry: Entry, problem: str, typed: dict):
    t = ctx.t
    message = letter(t, entry)
    label = t("refuse.message", name=entry.supplier.name) if message else t("refuse.reason")
    form = tpl(
        '<form method="post" action="/invoices/{id}/refuse">{csrf}{problem}<label for="refuse-note">{l}</label>'
        '<textarea id="refuse-note" name="note" rows="{rows}" maxlength="2000" required>\n{v}</textarea>{silent}'
        '<button class="{style}">{b}</button></form>',
        id=entry.id, csrf=csrf(ctx), l=label, rows=11 if message else 2, v=typed.get("refuse", message), b=t("refuse.button"),
        style="plain" if entry.bank_changed or entry.verdict == "ready" else "button",
        silent="" if message else tpl('<p class="soft">{m}</p>', m=t("refuse.silent")),
        problem=_problem(t, problem) if typed.get("form") == "refuse" else "",
    )
    title = t("refuse.title" if message and entry.can_be_accepted else "refuse.only")
    return lambda is_open: _folded(title, form, is_open or typed.get("form") == "refuse")


def _problem(t: Language, key: str) -> Safe:
    return tpl('<p class="problem" role="alert">{m}</p>', m=t(key))


def letter(t: Language, entry: Entry) -> str:
    """What to write to the supplier, prepared from the checks. Nothing for a doubtful sender."""
    found = problems(entry)
    if not entry.supplier or entry.bank_changed or not found:
        return ""
    points = [say(t, "letter", c) for c in found if f"letter.{c.name}.{c.result}" in t.texts]
    ask = t("letter.ask_copy" if found[0].name == "twin" and found[0].level == BLOCK else "letter.ask")
    return t("letter", number=entry.invoice.number, day=t.day(entry.invoice.day), points="\n".join("- " + p for p in points), ask=ask)


def _outcome(ctx: Context, entry: Entry) -> Safe | str:
    t = ctx.t
    note = next((e["note"] for e in reversed(ledger.history(ctx.conn, entry.id)) if e["what"] == "refused"), "")
    note = note if entry.status == "refused" else ""
    write = ""
    if entry.supplier and note.count("\n") > 2:  # a message, not a reason for the records
        address = f"mailto:{entry.supplier.email}?subject={quote(t('letter.subject', number=entry.invoice.number))}&body={quote(note)}"
        write = tpl('<a class="button" href="{h}">{l}</a>', h=address, l=t("outcome.write", name=entry.supplier.name))
    again = tpl('<form method="post" action="/invoices/{id}/reopen">{csrf}<button class="plain">{l}</button></form>', id=entry.id,
                csrf=csrf(ctx), l=t("outcome.reopen")) if entry.status != "sent" else ""
    return tpl('<section class="outcome">{note}<div class="actions">{write}{again}</div></section>', write=write, again=again,
               note=tpl('<p class="note">{n}</p>', n=note) if note else "") if note or again else ""


def _history(ctx: Context, entry: Entry) -> Safe:
    t = ctx.t
    return tpl('<ol class="history">{x}</ol>', x=[
        tpl("<li><time>{at}</time> {what}</li>", at=t.moment(e["at"]), what=t("event." + e["what"], note=e["note"]))
        for e in ledger.history(ctx.conn, entry.id)
    ])


# ---------------------------------------------------------------- payments


def pay(ctx: Context, entries: list[Entry], runs: list, problem: str = "") -> Safe:
    t = ctx.t
    title, text = (t.count("pay.title", len(entries)), t("pay.about")) if entries else (t("pay.empty"), t("pay.empty_lead"))
    table = tpl(
        '{group}<form class="total" method="post" action="/pay">{csrf}<button class="button">{b}</button>'
        '<p>{l} <strong>{x}</strong></p></form>',
        group=_group(ctx, "", entries, lambda t, entry: spaced(entry.supplier.iban)), l=t("pay.total"), x=money(t, sum(e.invoice.payable for e in entries)),
        csrf=csrf(ctx), b=t("pay.button"),
    ) if entries else ""
    files = [
        tpl('<li><a href="/runs/{id}">{i}<strong>{n}</strong></a><span>{d}</span><span>{c}</span><b>{x}</b></li>', id=run.id,
            i=icon("down"), n=t("pay.file", n=run.id), d=t.moment(run.created_at), c=t.count("pay.content", run.count),
            x=money(t, run.total))
        for run in runs
    ]
    return layout(ctx, t("nav.pay"), tpl(
        "{lead}{problem}{table}{files}", lead=lead(title, text), problem=_problem(t, problem) if problem else "", table=table,
        files=tpl('<section class="files"><h2>{h}</h2><ul>{f}</ul></section>', h=t("pay.files"), f=files) if files else "",
    ), "nav.pay")


# ---------------------------------------------------------------- adding a file


def add(ctx: Context, examples: dict[str, bytes], with_ai: bool, problem: str = "") -> Safe:
    t = ctx.t
    notes = [t("add.right"), t("add.wrong")]
    return layout(ctx, t("add.title"), tpl(
        '{lead}<form class="new" method="post" action="/add" enctype="multipart/form-data" data-add>{csrf}{problem}'
        '<label for="file">{l}</label><input id="file" name="file" type="file" accept=".pdf,.xml" required>'
        '<button class="button">{b}</button></form>'
        '<section class="examples"><h2>{h}</h2><p class="soft">{x}</p><ul>{files}</ul></section>',
        lead=lead(t("add.title"), t("add.lead_ai" if with_ai else "add.lead")), csrf=csrf(ctx),
        problem=_problem(t, problem) if problem else "", l=t("add.file"), b=t("add.button"), h=t("add.examples"),
        x=t("add.examples_lead"),
        files=[tpl('<li><a href="/examples/{n}">{i}<strong>{n}</strong></a> <span>{w}</span></li>', n=name, i=icon("down"), w=note)
               for name, note in zip(examples, notes)],
    ))
