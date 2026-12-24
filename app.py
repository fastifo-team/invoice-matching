"""Reads supplier invoices, checks them against orders and deliveries, and prepares the payments.

    python3 app.py                      start, then open http://127.0.0.1:8000
    python3 app.py import FOLDER        read the .pdf and .xml files of a folder
    python3 app.py --ai claude          have scanned PDFs read by Claude (see the README)
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Callable

import demo
import i18n
import ledger
import pages
import web
from einvoice import Unreadable
from texts import TEXTS

HERE = Path(__file__).resolve().parent
COMPANY = "Orvane"


def make_app(
    folder: Path, secret: bytes, ai: ledger.Reader | None = None, clock: Callable[[], datetime] = datetime.now
) -> web.App:
    """Build the application. The tests give it an empty folder, a stand-in for the AI and a clock that does not move."""
    app = web.App(secret, HERE / "static")
    database = folder / "invoices.db"

    def page(view: Callable) -> Callable:
        """Give the view a database connection and the visit in progress."""

        def run(req: web.Request, **values):
            conn = ledger.connect(database)
            try:
                if req.method in ("GET", "HEAD"):
                    conn.execute("BEGIN")  # everything on a page is read at the same instant, whatever the others are doing
                ctx = pages.Context(req, conn, i18n.Language(TEXTS, i18n.choose(req)), clock())
                if "id" in values:
                    values["entry"] = ledger.get(conn, values.pop("id"))
                    if values["entry"] is None:
                        raise web.HTTPError(404, ctx.t("error.unknown"))
                return view(ctx, **values)
            finally:
                conn.close()

        return run

    app.on_error = lambda req, status, text: page(lambda ctx: pages.error(ctx, status, text))(req)

    def download(content: bytes, name: str) -> web.Response:
        # Always a download, never displayed: a file sent by someone else stays a file.
        safe = "".join(c if c.isascii() and (c.isalnum() or c in "-_. ") else "_" for c in name)
        return web.Response(content, 200, "application/octet-stream", [("Content-Disposition", f'attachment; filename="{safe}"')])

    @app.get("/")
    @page
    def pile(ctx):
        return pages.pile(ctx, ledger.entries(ctx.conn, "open"))

    @app.get("/done")
    @page
    def done(ctx):
        return pages.done(ctx, ledger.entries(ctx.conn, "sent", "refused"))

    @app.get("/invoices/{id:int}")
    @page
    def show(ctx, entry):
        return pages.invoice(ctx, entry)

    @app.get("/invoices/{id:int}/file")
    @page
    def original(ctx, entry):
        return download(*ledger.original(ctx.conn, entry.id))

    def decide(ctx, entry, form: str, act: Callable, said: str, back: str = "") -> web.Response:
        """Do it, then say so on the invoice or on the page to go `back` to. If it cannot be done, say why."""
        note = ctx.req.form.get("note", "").replace("\r\n", "\n")
        try:
            act(note)
        except ledger.NotAllowed as problem:
            typed = {"form": form, form: note, "called": ctx.req.form.get("called")}
            return web.Response(pages.invoice(ctx, ledger.get(ctx.conn, entry.id), problem.args[0], typed), 422)
        ctx.req.session["said"] = {"what": said, "id": entry.id}
        return web.redirect(back or f"/invoices/{entry.id}")

    @app.post("/invoices/{id:int}/link")
    @page
    def link(ctx, entry):
        order = ctx.req.form.get("order", "")
        return decide(ctx, entry, "link", lambda note: ledger.link(ctx.conn, entry.id, order, ctx.now), "said.linked")

    @app.post("/invoices/{id:int}/accept")
    @page
    def accept(ctx, entry):
        called = bool(ctx.req.form.get("called"))
        return decide(ctx, entry, "accept", lambda note: ledger.accept(ctx.conn, entry.id, note, called, ctx.now),
                      "said.accepted", "/")

    @app.post("/invoices/{id:int}/refuse")
    @page
    def refuse(ctx, entry):
        return decide(ctx, entry, "refuse", lambda note: ledger.refuse(ctx.conn, entry.id, note, ctx.now), "said.refused")

    @app.post("/invoices/{id:int}/reopen")
    @page
    def reopen(ctx, entry):
        return decide(ctx, entry, "reopen", lambda note: ledger.reopen(ctx.conn, entry.id, ctx.now), "said.reopened")

    @app.get("/pay")
    @page
    def pay(ctx):
        return pages.pay(ctx, ledger.entries(ctx.conn, "accepted"), ledger.runs(ctx.conn))

    @app.post("/pay")
    @page
    def prepare(ctx):
        try:
            ctx.req.session["said"] = {"run": ledger.prepare_run(ctx.conn, COMPANY, demo.ACCOUNT, ctx.now)}
        except ledger.NotAllowed as problem:
            return web.Response(pages.pay(ctx, [], ledger.runs(ctx.conn), problem.args[0]), 422)
        return web.redirect("/pay")

    @app.get("/runs/{number:int}")
    @page
    def run_file(ctx, number):
        content = ledger.run_file(ctx.conn, number)
        if content is None:
            raise web.HTTPError(404)
        return download(content, f"transfers-{number}.xml")

    @app.get("/add")
    @page
    def add(ctx):
        return pages.add(ctx, demo.examples(ctx.now.date(), ctx.t.code), bool(ai))

    @app.post("/add")
    @page
    def receive(ctx):
        file = ctx.req.files.get("file")
        try:
            if not file:
                raise Unreadable("file.none")
            invoice_id, new = ledger.receive(ctx.conn, file.content, file.name, ctx.now, ai)
        except Unreadable as problem:
            examples = demo.examples(ctx.now.date(), ctx.t.code)
            return web.Response(pages.add(ctx, examples, bool(ai), problem.args[0]), 422)
        if not new:
            ctx.req.session["said"] = {"what": "said.known", "id": invoice_id}
        return web.redirect(f"/invoices/{invoice_id}")

    @app.get("/examples/{name}")
    @page
    def example(ctx, name):
        content = demo.examples(ctx.now.date(), ctx.t.code).get(name)
        if content is None:
            raise web.HTTPError(404)
        return download(content, name)

    return app


def open_folder(folder: Path, now: datetime, language: str = "en") -> None:
    """Create the database, and the invented company the first time."""
    folder.mkdir(parents=True, exist_ok=True)
    with closing(ledger.connect(folder / "invoices.db")) as conn:
        ledger.create_tables(conn)
        with ledger.transaction(conn):  # interrupted in the middle, it starts again from nothing
            if not conn.execute("SELECT 1 FROM suppliers").fetchone():
                demo.fill(conn, now, language)


def import_folder(conn, source: Path, now: datetime, t: i18n.Language, ai: ledger.Reader | None = None) -> list[str]:
    """Read every file. One that cannot be read is named, and does not stop the others."""
    report = []
    files = [path for path in source.iterdir() if path.suffix.lower() in (".pdf", ".xml")]
    for path in sorted(files, key=lambda path: path.name.lower()):  # the same order on every system
        try:
            invoice_id, new = ledger.receive(conn, path.read_bytes(), path.name, now, ai)
        except Unreadable as problem:
            report.append(f"{path.name}: {t(problem.args[0])}")
            continue
        found = [pages.say(t, "check", c) for c in pages.problems(ledger.get(conn, invoice_id))]
        report.append(f"{path.name}: {', '.join(found) or t('verdict.ready')}{'' if new else ' (' + t('said.known') + ')'}")
    return report or [t("said.nothing")]


def main() -> None:
    parser = argparse.ArgumentParser(description="Reads supplier invoices and checks them before they are paid.")
    parser.add_argument("command", nargs="?", choices=["serve", "import"], default="serve")
    parser.add_argument("folder", nargs="?", type=Path, help="folder of .pdf and .xml files, for import")
    parser.add_argument("--ai", choices=["claude"], help="who reads the PDFs that contain no data")
    parser.add_argument("--lang", choices=list(i18n.LANGUAGES), default="en",
                        help="language of the import report, and of the invented data the first time")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data", type=Path, default=HERE / "data", help="folder of the database")
    options = parser.parse_args()
    if options.command == "import" and not (options.folder and options.folder.is_dir()):
        parser.error("import needs a folder of .pdf and .xml files")
    now, ai = datetime.now(), None
    if options.ai:
        import claude_reader

        ai = claude_reader.connect()
    open_folder(options.data, now, options.lang)
    if options.command == "import":
        conn = ledger.connect(options.data / "invoices.db")
        print(*import_folder(conn, options.folder, now, i18n.Language(TEXTS, options.lang), ai), sep="\n")
        conn.close()
        return
    web.serve(make_app(options.data, web.load_secret(options.data / "secret.key"), ai), options.port)


if __name__ == "__main__":
    main()
