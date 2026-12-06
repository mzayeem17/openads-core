"""Read a partner report (DSP, SSP, CM360, IAS, DV, or an ad-server export) from CSV or TSV.

Columns are found by their common names, so most exports load without a mapping. Every
choice the importer makes (which column, which date order, which rows it skipped) is recorded
in ``notes`` so the result can be checked.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

# canonical field -> header names, best first. Headers are compared after `_norm`.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "date": (
        "date",
        "day",
        "report date",
        "event date",
        "delivery date",
        "date utc",
        "date et",
        "date (utc)",
        "stat date",
        "dt",
    ),
    "id": (
        "line item id",
        "lineitem id",
        "li id",
        "deal id",
        "deal / tag id",
        "deal/tag id",
        "tag id",
        "demand tag id",
        "demand id",
        "placement id",
        "campaign id",
        "order id",
        "ad id",
        "creative id",
        "io line id",
        "id",
    ),
    "name": (
        "line item",
        "line item name",
        "lineitem",
        "campaign",
        "campaign name",
        "deal name",
        "deal",
        "placement",
        "placement name",
        "tag name",
        "demand tag",
        "demand tag name",
        "insertion order",
        "io line",
        "ad name",
        "order",
        "order name",
        "name",
    ),
    "device": (
        "device",
        "device type",
        "device category",
        "device class",
        "platform type",
        "environment",
        "inventory type",
    ),
    "country": ("country", "country code", "geo", "geo country", "market", "country name"),
    "impressions": (
        "net impressions",
        "billable impressions",
        "impressions",
        "impression",
        "imps",
        "delivered impressions",
        "impressions delivered",
        "served impressions",
        "ad server impressions",
        "paid impressions",
        "impressions (net)",
    ),
    "gross_impressions": ("gross impressions", "total impressions", "impressions (gross)"),
    "ivt": (
        "ivt impressions",
        "invalid impressions",
        "filtered impressions",
        "ivt",
        "invalid traffic impressions",
        "ivt filtered impressions",
    ),
    "givt": ("givt impressions", "givt"),
    "sivt": ("sivt impressions", "sivt"),
    "viewable": (
        "viewable impressions",
        "in-view impressions",
        "in view impressions",
        "inview impressions",
        "active view viewable impressions",
        "viewable imps",
    ),
    "measured": (
        "measured impressions",
        "measurable impressions",
        "active view measurable impressions",
    ),
    "clicks": ("clicks", "click", "total clicks"),
    "spend": (
        "net revenue",
        "revenue",
        "spend",
        "media cost",
        "media spend",
        "cost",
        "net spend",
        "gross revenue",
        "earnings",
        "billable cost",
        "amount",
        "total cost",
        "payout",
    ),
}

CURRENCY_HINT = re.compile(r"\b(USD|EUR|GBP|INR|CAD|AUD|JPY|BRL|MXN|SGD)\b", re.I)
SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY"}

DEVICE_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "ctv",
        (
            "connected tv",
            "ctv",
            "ott",
            "smart tv",
            "tv",
            "set top box",
            "settop",
            "stb",
            "streaming device",
            "game console",
        ),
    ),
    ("tablet", ("tablet", "tablets", "ipad")),
    (
        "mobile",
        (
            "mobile",
            "smartphone",
            "phone",
            "mobile web",
            "mobile app",
            "app",
            "in-app",
            "high-end mobile devices",
            "mobile devices",
            "handset",
        ),
    ),
    ("desktop", ("desktop", "pc", "computer", "computers", "web", "desktop web")),
)

COUNTRY_NAMES = {
    "united states": "US",
    "usa": "US",
    "united states of america": "US",
    "canada": "CA",
    "united kingdom": "GB",
    "uk": "GB",
    "great britain": "GB",
    "germany": "DE",
    "france": "FR",
    "india": "IN",
    "australia": "AU",
    "japan": "JP",
    "brazil": "BR",
    "mexico": "MX",
    "spain": "ES",
    "italy": "IT",
    "netherlands": "NL",
    "singapore": "SG",
    "ireland": "IE",
}

TOTAL_WORDS = ("total", "totals", "grand total", "summary", "sum")


@dataclass
class PartnerRow:
    line: int
    day: date | None = None
    entity_id: str | None = None
    entity_name: str | None = None
    device: str | None = None
    country: str | None = None
    impressions: float = 0.0
    gross_impressions: float | None = None
    ivt: float | None = None
    viewable: float | None = None
    measured: float | None = None
    clicks: float | None = None
    spend: float | None = None

    @property
    def key_label(self) -> str:
        return self.entity_id or self.entity_name or "(no id or name)"


@dataclass
class PartnerTable:
    rows: list[PartnerRow]
    columns: dict[str, str]  # canonical -> header used
    currency: str | None = None
    notes: list[str] = field(default_factory=list)
    skipped: int = 0

    def has(self, name: str) -> bool:
        if name == "ivt":
            return any(n in self.columns for n in ("ivt", "givt", "sivt"))
        return name in self.columns

    @property
    def dates(self) -> list[date]:
        return sorted({r.day for r in self.rows if r.day})

    def describe(self) -> dict[str, object]:
        ds = self.dates
        return {
            "rows": len(self.rows),
            "skipped_rows": self.skipped,
            "columns": self.columns,
            "currency": self.currency,
            "date_range": [ds[0].isoformat(), ds[-1].isoformat()] if ds else None,
            "notes": self.notes,
        }


class ReportImportError(ValueError):
    """The report could not be read."""


def load_text(source: str) -> str:
    """CSV text, or a path to a file. Raises if a path-looking string does not exist."""
    s = source.strip()
    if (
        "\n" not in s
        and len(s) < 1024
        and (s.lower().endswith((".csv", ".tsv", ".txt")) or "/" in s)
    ):
        p = Path(s).expanduser()
        if p.is_file():
            return p.read_text(encoding="utf-8-sig", errors="replace")
        if s.lower().endswith((".csv", ".tsv", ".txt")):
            raise ReportImportError(f"file not found: {s}")
    return source


def _norm(h: str) -> str:
    h = h.strip().lower().replace("_", " ")
    h = re.sub(r"\((usd|eur|gbp|inr|cad|aud|jpy|brl|mxn|sgd|\$|€|£)\)", "", h)
    h = re.sub(r"\b(usd|eur|gbp)\b", "", h)
    h = re.sub(r"\s+", " ", h).strip(" :")
    return h


def detect_columns(headers: list[str]) -> dict[str, str]:
    """Map canonical fields to header names. Exact name matches win over partial ones."""
    normed = {h: _norm(h) for h in headers}
    taken: set[str] = set()
    out: dict[str, str] = {}
    # exact matches first, in synonym priority order, then "contains" matches
    for exact in (True, False):
        for canon, names in SYNONYMS.items():
            if canon in out:
                continue
            for name in names:
                hit = next(
                    (
                        h
                        for h, n in normed.items()
                        if h not in taken
                        and (
                            n == name
                            if exact
                            else (len(name) > 3 and re.search(rf"\b{re.escape(name)}\b", n))
                        )
                    ),
                    None,
                )
                if hit:
                    out[canon] = hit
                    taken.add(hit)
                    break
    return out


def parse_number(raw: str | None) -> float | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s or s in ("-", "--", "n/a", "N/A", "null", "None"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[^\d.,\-eE]", "", s)
    if s.count(",") and s.count(".") == 0 and re.fullmatch(r"-?\d{1,3}(,\d{3})+", s) is None:
        s = s.replace(",", ".")  # decimal comma, e.g. 12,5
    s = s.replace(",", "")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y%m%d",
    "%d-%b-%Y",
    "%d %b %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%d-%b-%y",
    "%Y.%m.%d",
)


def _date_order(values: list[str]) -> str:
    """'mdy' or 'dmy' for slash/dot dates: day-first only if a first part is over 12."""
    for v in values:
        m = re.match(r"^\s*(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})", v)
        if m and int(m.group(1)) > 12:
            return "dmy"
    return "mdy"


def parse_date(raw: str | None, order: str = "mdy") -> date | None:
    if not raw:
        return None
    s = raw.strip()
    if not s:
        return None
    s = re.split(r"[T ](?=\d{1,2}:\d{2})", s)[0].strip()
    m = re.match(r"^(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})$", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = y + 2000 if y < 100 else y
        mo, d = (a, b) if order == "mdy" else (b, a)
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def normalise_device(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    s = raw.strip().lower().replace("_", " ")
    for canon, words in DEVICE_WORDS:
        if s in words:
            return canon
    for canon, words in DEVICE_WORDS:
        if any(re.search(rf"\b{re.escape(w)}\b", s) for w in words if len(w) > 2):
            return canon
    return s


def normalise_country(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    s = raw.strip()
    if len(s) == 2 and s.isalpha():
        return s.upper()
    return COUNTRY_NAMES.get(s.lower(), s)


def _sniff(text: str) -> csv.Dialect | type[csv.Dialect]:
    head = "\n".join(text.splitlines()[:20])
    try:
        return csv.Sniffer().sniff(head, delimiters=",\t;|")
    except csv.Error:
        return csv.excel_tab if head.count("\t") > head.count(",") else csv.excel


def _header_index(rows: list[list[str]]) -> int:
    """Skip report preambles (titles, filters): the header is the first row with ≥ 2 known "
    "columns."""
    for i, row in enumerate(rows[:30]):
        if len(detect_columns([c for c in row if c.strip()])) >= 2:
            return i
    return 0


def read_partner_report(source: str) -> PartnerTable:
    text = load_text(source).lstrip("﻿")
    if not text.strip():
        raise ReportImportError("the report is empty")
    raw = [r for r in csv.reader(io.StringIO(text), _sniff(text)) if any(c.strip() for c in r)]
    hi = _header_index(raw)
    headers = [h.strip() for h in raw[hi]]
    body = raw[hi + 1 :]
    cols = detect_columns(headers)
    notes: list[str] = []
    if hi:
        notes.append(f"Skipped {hi} line(s) above the header row.")
    if "impressions" not in cols:
        if "gross_impressions" in cols:
            cols["impressions"] = cols.pop("gross_impressions")
        else:
            raise ReportImportError(f"no impressions column found in: {', '.join(headers)}")
    if "id" not in cols and "name" not in cols:
        raise ReportImportError(
            f"no line item / deal / campaign column found in: {', '.join(headers)}. "
            "Name a column 'line_item_id', 'deal_id', 'campaign' or similar."
        )
    idx = {canon: headers.index(h) for canon, h in cols.items()}

    def cell(row: list[str], canon: str) -> str | None:
        i = idx.get(canon)
        return row[i] if i is not None and i < len(row) else None

    order = _date_order([cell(r, "date") or "" for r in body]) if "date" in cols else "mdy"
    if "date" in cols:
        slashy = any(re.match(r"^\s*\d{1,2}[/.]\d{1,2}[/.]", cell(r, "date") or "") for r in body)
        if slashy:
            notes.append(
                "Dates read as day/month/year."
                if order == "dmy"
                else "Dates read as month/day/year (no day above 12 was seen; "
                "check if the report is day-first)."
            )

    currency = None
    if "spend" in cols:
        m = CURRENCY_HINT.search(cols["spend"])
        if m:
            currency = m.group(1).upper()
        else:
            sample = next((cell(r, "spend") for r in body if cell(r, "spend")), "") or ""
            currency = next((c for sym, c in SYMBOLS.items() if sym in sample), None)

    rows: list[PartnerRow] = []
    skipped = 0
    for n, r in enumerate(body, start=hi + 2):
        first = (r[0] if r else "").strip().lower()
        if first in TOTAL_WORDS or (cell(r, "date") or "").strip().lower() in TOTAL_WORDS:
            skipped += 1
            continue
        imps = parse_number(cell(r, "impressions"))
        if imps is None:
            skipped += 1
            continue
        day = parse_date(cell(r, "date"), order) if "date" in cols else None
        if "date" in cols and day is None:
            skipped += 1
            continue
        ivt = parse_number(cell(r, "ivt"))
        if ivt is None and ("givt" in cols or "sivt" in cols):
            parts = [parse_number(cell(r, k)) for k in ("givt", "sivt")]
            ivt = (
                sum(p for p in parts if p is not None)
                if any(p is not None for p in parts)
                else None
            )
        rows.append(
            PartnerRow(
                line=n,
                day=day,
                entity_id=(cell(r, "id") or "").strip() or None,
                entity_name=(cell(r, "name") or "").strip() or None,
                device=normalise_device(cell(r, "device")),
                country=normalise_country(cell(r, "country")),
                impressions=imps,
                gross_impressions=parse_number(cell(r, "gross_impressions")),
                ivt=ivt,
                viewable=parse_number(cell(r, "viewable")),
                measured=parse_number(cell(r, "measured")),
                clicks=parse_number(cell(r, "clicks")),
                spend=parse_number(cell(r, "spend")),
            )
        )
    if skipped:
        notes.append(
            f"Skipped {skipped} row(s) with no impressions, no readable date, or a total line."
        )
    if not rows:
        raise ReportImportError("no data rows could be read")
    if "gross_impressions" in cols and cols["impressions"] != cols["gross_impressions"]:
        notes.append(f"Compared '{cols['impressions']}' (not '{cols['gross_impressions']}').")
    return PartnerTable(rows=rows, columns=cols, currency=currency, notes=notes, skipped=skipped)
