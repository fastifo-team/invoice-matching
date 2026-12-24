"""The file to give to the bank: SEPA credit transfers, standard ISO 20022, message pain.001.001.09."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from itertools import groupby
from xml.sax.saxutils import escape


@dataclass
class Transfer:
    day: date  # when the money must leave
    name: str
    iban: str
    amount: Decimal
    reference: str  # what the supplier will read on the bank statement


def write(run_id: int, created: datetime, payer: str, account: str, transfers: list[Transfer]) -> bytes:
    """One group of transfers for each day of payment."""
    message = f"INV-{run_id:05}-{created:%Y%m%d%H%M%S}"
    groups = ""
    for day, members in groupby(sorted(transfers, key=lambda x: x.day), key=lambda x: x.day):
        members = list(members)
        groups += f"""
  <PmtInf>
   <PmtInfId>{message}-{day:%d%m%y}</PmtInfId>
   <PmtMtd>TRF</PmtMtd>
   <NbOfTxs>{len(members)}</NbOfTxs>
   <CtrlSum>{_total(members)}</CtrlSum>
   <PmtTpInf><SvcLvl><Cd>SEPA</Cd></SvcLvl></PmtTpInf>
   <ReqdExctnDt><Dt>{day}</Dt></ReqdExctnDt>
   <Dbtr><Nm>{plain(payer, 70)}</Nm></Dbtr>
   <DbtrAcct><Id><IBAN>{account}</IBAN></Id></DbtrAcct>
   <DbtrAgt><FinInstnId><Othr><Id>NOTPROVIDED</Id></Othr></FinInstnId></DbtrAgt>
   <ChrgBr>SLEV</ChrgBr>{"".join(_transfer(x) for x in members)}
  </PmtInf>"""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.09">
 <CstmrCdtTrfInitn>
  <GrpHdr>
   <MsgId>{message}</MsgId>
   <CreDtTm>{created:%Y-%m-%dT%H:%M:%S}</CreDtTm>
   <NbOfTxs>{len(transfers)}</NbOfTxs>
   <CtrlSum>{_total(transfers)}</CtrlSum>
   <InitgPty><Nm>{plain(payer, 70)}</Nm></InitgPty>
  </GrpHdr>{groups}
 </CstmrCdtTrfInitn>
</Document>
""".encode()


def _transfer(x: Transfer) -> str:
    return f"""
   <CdtTrfTxInf>
    <PmtId><EndToEndId>{_identifier(x.reference)}</EndToEndId></PmtId>
    <Amt><InstdAmt Ccy="EUR">{x.amount:.2f}</InstdAmt></Amt>
    <Cdtr><Nm>{plain(x.name, 70)}</Nm></Cdtr>
    <CdtrAcct><Id><IBAN>{x.iban}</IBAN></Id></CdtrAcct>
    <RmtInf><Ustrd>{plain(x.reference, 140)}</Ustrd></RmtInf>
   </CdtTrfTxInf>"""


def _identifier(text: str) -> str:
    """Identifiers have one more rule: no slash at either end, never two in a row."""
    return re.sub("/+", "/", plain(text, 35)).strip("/") or "NOTPROVIDED"


def _total(transfers: list[Transfer]) -> str:
    return f"{sum(x.amount for x in transfers):.2f}"


def plain(text: str, size: int) -> str:
    """Banks only guarantee the plain Latin alphabet and a few signs: é becomes e, & becomes a space."""
    bare = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return escape(" ".join(re.sub(r"[^A-Za-z0-9/?:().,'+ -]", " ", bare).split())[:size].strip())
