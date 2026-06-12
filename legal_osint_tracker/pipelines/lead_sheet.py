"""
Lead-Pipeline: Sheet-Zeilen → Scoring, Qualifikation, PropertyMatcher → Google Sheet.
Schreibt nur ins Sheet (keine Qualifikations-Persistenz in Kùzu).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, List, Mapping, Optional

from legal_osint_tracker.config.config_loader import get_kuzu_reset_graph, get_settings
import gspread
from gspread.exceptions import WorksheetNotFound
from gspread.utils import rowcol_to_a1

from legal_osint_tracker.integrations.google_sheets import (
    get_leads_worksheet,
    open_workbook,
    read_a1,
    read_worksheet_records,
    update_a1,
    update_column_by_header,
)
from legal_osint_tracker.integrations.sheet_rate_limiter import default_sheet_rate_limiter
from legal_osint_tracker.models.company_key import company_register_key
from legal_osint_tracker.models.entities import CompanyRecord
from legal_osint_tracker.models.kuzu_connector import KuzuConnector
from legal_osint_tracker.pipelines.cross_reference import CrossReferenceConfig, CrossReferenceMatcher
from legal_osint_tracker.pipelines.liquidity_scorer import (
    LiquidityScorer,
    compute_aggregated_person_detail,
)
from legal_osint_tracker.pipelines.ma_listing_filter import ma_kuzu_row_passes_sheet_filter, ma_kuzu_row_sheet_sort_key
from legal_osint_tracker.pipelines.property_matcher import PropertyMatcher
from legal_osint_tracker.suppression import SuppressionList

logger = logging.getLogger(__name__)

EMPFOHLENE_OBJEKTE = "Empfohlene Objekte"
QUALIFIKATION = "Qualifikation"
CROSS_REF = "Cross-Ref"
ERFASST_AM = "Erfasst am"
NEU_MARK = "Neu"
LETZTER_KONTAKT = "Letzter Kontakt"
STATUS_COL = "Status"
NOTIZEN = "Notizen"
QUELLE_COL = "Quelle"
DATENQUALITAET_COL = "Datenqualität"
GF_COL = "Geschäftsführer"
RECHTSFORM_COL = "Rechtsform"
EK_QUOTE_COL = "EK-Quote"

# Seed-Demo (`scripts/seed_demo_data.py`): gleiche `register_nr` wie dort.
DEMO_COMPANY_REGISTER_NR: frozenset[str] = frozenset(
    {
        "HRB 200001 B",
        "HRB 200002 B",
        "HRB 200003 B",
        "HRA 200004 B",
        "HRB 200005 B",
        "HRB 200006 B",
        "HRB 200007 B",
        "HRB 200008 B",
        "HRB 200009 B",
        "HRB 200010 B",
    }
)


@dataclass(frozen=True)
class SheetSyncResult:
    """Ergebnis von ``dashboard_sheet_sync`` (Kùzu → Leads + Neu-Markierung + Demo-Tag)."""

    neu_marked: int
    companies_synced: int
    ma_listings_synced: int
    demo_rows_tagged: int


# Einzige Quelle der Wahrheit für Lead-Spalten (Cross-Ref nach Qualifikation, vor Erfasst am).
LEAD_COLUMNS: list[str] = [
    "Firma",
    "register_nr",
    "Sitz",
    RECHTSFORM_COL,
    GF_COL,
    "liquiditaet_score",
    "Branche",
    "Umsatz",
    "Eigenkapital",
    "Bilanzsumme",
    EK_QUOTE_COL,
    "Gewinn/Verlust",
    QUALIFIKATION,
    CROSS_REF,
    ERFASST_AM,
    NEU_MARK,
    LETZTER_KONTAKT,
    STATUS_COL,
    NOTIZEN,
    QUELLE_COL,
    EMPFOHLENE_OBJEKTE,
    DATENQUALITAET_COL,
]

PERSON_LEAD_COLUMNS: list[str] = [
    "Name",
    "Anzahl Firmen",
    "Aggregierter Score",
    "Firmen",
    "Cross-Ref-Status",
    "Kontakt",
    "Notizen",
]

_SHEET_CELLS_CHUNK = 500
# Spalte Z = Login-Zeitstempel (read_a1/update_acell „Z1“). Kopfzeile darf A:Y nicht überschreiten,
# sonst landet der ISO-String aus Z1 als „zusätzliche Header-Spalte“ in row 1.
_SHEET_HEADER_SCAN_LAST_COL = 25  # Y


def _row1_cells_a_through_y(ws: gspread.Worksheet) -> list[str]:
    rng = f"A1:{rowcol_to_a1(1, _SHEET_HEADER_SCAN_LAST_COL)}"
    default_sheet_rate_limiter.wait_if_needed()
    raw = ws.get(rng) or [[]]
    row0 = list(raw[0]) if raw and raw[0] else []
    out = ["" if c is None else str(c).strip() for c in row0]
    if len(out) < _SHEET_HEADER_SCAN_LAST_COL:
        out.extend([""] * (_SHEET_HEADER_SCAN_LAST_COL - len(out)))
    return out[:_SHEET_HEADER_SCAN_LAST_COL]


def _pick(row: dict[str, Any], *keys: str) -> str:
    for k in keys:
        v = row.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def _parse_money(value: Any) -> Optional[float]:
    """Grobe Euro-Zahl aus Sheet-Zelle (z. B. 5000000, 5.000.000, 5.000.000,00)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s:
        return None
    s = re.sub(r"[^\d,.-]", "", s.replace("€", "").replace("EUR", "").replace(" ", ""))
    if not s:
        return None
    if "," in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def _fetch_kuzu_company_status(register_nr: str, firmenname: str) -> Optional[str]:
    """Liest Firmenstatus aus Kùzu (Primärschlüssel oder Firmenname)."""
    try:
        db_path = (get_settings().get("kuzu") or {}).get("db_path", "./data/kuzu")
        with KuzuConnector(db_path, reset_graph=get_kuzu_reset_graph()) as db:
            r = db.run(
                "MATCH (c:Company {register_nr: $nr}) RETURN coalesce(c.status, '') AS st LIMIT 1",
                {"nr": register_nr},
            )
            if r and (r[0].get("st") or "").strip():
                return str(r[0]["st"]).strip()
            r2 = db.run(
                """
                MATCH (c:Company)
                WHERE toLower(trim(c.firmenname)) = toLower(trim($name))
                RETURN coalesce(c.status, '') AS st LIMIT 1
                """,
                {"name": firmenname},
            )
            if r2 and (r2[0].get("st") or "").strip():
                return str(r2[0]["st"]).strip()
    except Exception:
        logger.exception("Kùzu-Statuslookup fehlgeschlagen")
    return None


def qualify_lead(company: CompanyRecord, sheet_row: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """
    Drei Checks → Ampel (nur für Sheet, kein Graph-Write).
    sheet_row: Umsatz/Eigenkapital/Branche aus dem Lead-Tabellenblatt.
    """
    cfg = get_settings().get("lead_qualification") or {}
    umsatz_min = float(cfg.get("umsatz_min_eur", 5_000_000))
    ek_min = float(cfg.get("eigenkapital_min_eur", 500_000))
    br_kw = [str(x).lower() for x in (cfg.get("branchen_hoch_keywords") or [])]

    sheet_row = sheet_row or {}
    neo = _fetch_kuzu_company_status(company.register_nr, company.firmenname)

    # a) Firmenstatus im Graph
    if neo in ("geloescht", "insolvent"):
        a_pts = 0.0
    elif neo == "aktiv":
        a_pts = 1.0
    else:
        a_pts = 0.5

    branche_txt = (
        _pick(sheet_row, "Branche", "branche", "Segment", "Industry").lower()
        + " "
        + company.firmenname.lower()
    )
    b_pts = 1.0 if any(k in branche_txt for k in br_kw if k) else 0.0

    raw_u = _pick(sheet_row, "Umsatz", "umsatz", "Jahresumsatz", "Umsatz p.a.")
    umsatz = _parse_money(raw_u) if raw_u else None
    raw_ek = _pick(sheet_row, "Eigenkapital", "eigenkapital", "EK")
    ek = _parse_money(raw_ek) if raw_ek else None
    c_pts = 0.0
    if umsatz is not None or ek is not None:
        if (umsatz is not None and umsatz >= umsatz_min) or (ek is not None and ek >= ek_min):
            c_pts = 1.0
        else:
            c_pts = 0.5
    else:
        c_pts = 0.0

    total = a_pts + b_pts + c_pts
    if total >= 2.99:
        ampel = "🟢"
        label = "anrufen"
    elif total >= 1.0:
        ampel = "🟡"
        label = "beobachten"
    else:
        ampel = "🔴"
        label = "ignorieren"

    details = {
        "kuzu_status": neo,
        "umsatz_eur": umsatz,
        "eigenkapital_eur": ek,
        "branche_hoch": b_pts >= 1.0,
        "punkte": round(total, 2),
    }
    return {
        "ampel": ampel,
        "label": label,
        "text": f"{ampel} ({label})",
        "details": details,
    }


def _parse_iso_dt(s: str) -> Optional[datetime]:
    if not s or not str(s).strip():
        return None
    t = str(s).strip()
    try:
        return datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        return None


def _col_index(headers: List[str], name: str) -> Optional[int]:
    try:
        return headers.index(name)
    except ValueError:
        return None


def _sheet_col_letter_1based(col: int) -> str:
    """Spalte 1 = A, 27 = AA (für gspread `format` A1-Notation)."""
    return "".join(c for c in rowcol_to_a1(1, col) if c.isalpha())


def _format_lead_sheet_data_columns(ws: gspread.Worksheet) -> None:
    """Zahlenformate (Score 4 Nachkomma, Euro ohne Cent, EK-Quote 2 Nachkomma)."""
    last_row = 1000
    for name, pattern in (
        ("liquiditaet_score", "0.0000"),
        ("Umsatz", "#,##0"),
        ("Eigenkapital", "#,##0"),
        ("Bilanzsumme", "#,##0"),
        (EK_QUOTE_COL, "0.00"),
        ("Gewinn/Verlust", "#,##0"),
    ):
        if name not in LEAD_COLUMNS:
            continue
        c = LEAD_COLUMNS.index(name) + 1
        rng = f"{_sheet_col_letter_1based(c)}2:{_sheet_col_letter_1based(c)}{last_row}"
        default_sheet_rate_limiter.wait_if_needed()
        ws.format(rng, {"numberFormat": {"type": "NUMBER", "pattern": pattern}})


def _company_data_quality_label(d: dict[str, Any], *, gf_cell: str) -> str:
    parts: list[str] = []
    if d.get("umsatz_eur") is not None:
        parts.append("Umsatz")
    if d.get("eigenkapital_eur") is not None:
        parts.append("EK")
    if (str(d.get("geschaeftsfuehrer") or "").strip() or (gf_cell or "").strip()):
        parts.append("GF")
    if (d.get("quelle_url") or ""):
        parts.append("URL")
    completeness = len(parts) / 4.0
    pct = int(round(completeness * 100))
    tail = ", ".join(parts) if parts else "keine"
    return f"{pct}% ({tail})"


def _flush_lead_row_writes(
    ws: gspread.Worksheet,
    *,
    update_rows: List[tuple[int, List[Any]]],
    append_rows_data: List[List[Any]],
) -> None:
    """Ein geringe Anzahl Sheets-Requests: Zellen batchen, Anhänge in einem append_rows."""
    cells: List[gspread.Cell] = []
    for rnum, new_row in update_rows:
        for col_idx, val in enumerate(new_row, start=1):
            cells.append(gspread.Cell(rnum, col_idx, val))
    for i in range(0, len(cells), _SHEET_CELLS_CHUNK):
        default_sheet_rate_limiter.wait_if_needed()
        ws.update_cells(
            cells[i : i + _SHEET_CELLS_CHUNK],
            value_input_option="RAW",
        )
    if append_rows_data:
        default_sheet_rate_limiter.wait_if_needed()
        ws.append_rows(append_rows_data, value_input_option="RAW")


def _normalize_status_raw(s: Optional[str]) -> str:
    if not s:
        return "unbekannt"
    x = str(s).strip().lower()
    if x in ("aktiv", "geloescht", "insolvent", "unbekannt"):
        return x
    return "unbekannt"


def format_score_for_sheet(value: Any) -> str:
    """
    Liquiditätsscore als String mit Punkt und 4 Nachkommastellen.
    Unter RAW wird nicht nach Tabellen-Locale geparst — vermeidet 0/1-Ganzzahl-Anzeige.
    """
    if value is None or value == "":
        return ""
    if hasattr(value, "item"):
        try:
            value = value.item()
        except (AttributeError, ValueError, TypeError):
            pass
    try:
        return f"{round(float(value), 4):.4f}"
    except (TypeError, ValueError):
        return ""


_FIN_EUR_HEADERS = frozenset({"Umsatz", "Eigenkapital", "Bilanzsumme", "Gewinn/Verlust"})


def _sheet_numeric_cell_value(header: str, v: Any) -> Any:
    """RAW + JSON-Number: float für Score, Euro, EK-Quote; sonst leer."""
    if v in (None, ""):
        return ""
    if hasattr(v, "item"):
        try:
            v = v.item()
        except (AttributeError, ValueError, TypeError):
            pass
    try:
        x = float(v)
    except (TypeError, ValueError):
        return ""
    if header == "liquiditaet_score":
        return round(x, 4)
    if header == EK_QUOTE_COL:
        return round(x, 2)
    return x


def _money_cell_plain(value: Any) -> str:
    """Euro-Zahl als String ohne Tausenderpunkte (RAW-sicher)."""
    if value is None or value == "":
        return ""
    if hasattr(value, "item"):
        try:
            value = value.item()
        except (AttributeError, ValueError, TypeError):
            pass
    try:
        x = float(value)
        r = round(x)
        if abs(x - r) < 1e-6:
            return str(int(r))
        return f"{x:.2f}"
    except (TypeError, ValueError):
        return ""


def _quelle_display(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    if "demo.example.com" in u.lower():
        return "demo.example.com"
    return u[:2000]


def _lead_row_datensatz_flag(row_data: Mapping[str, Any], *, is_ma_listing: bool) -> str:
    """
    Mindestens 3 von 5 Qualitätskriterien: Name, Score>0, Finanzwert, Quelle, GF.
    Listings ohne GF: GF-Kriterium gilt als erfüllt.
    """
    has_name = bool(str(row_data.get("Firma") or "").strip())
    sc_raw = row_data.get("liquiditaet_score")
    has_score = False
    if sc_raw not in (None, ""):
        try:
            if isinstance(sc_raw, (int, float)):
                has_score = float(sc_raw) > 0
            else:
                has_score = float(str(sc_raw).replace(",", ".").strip()) > 0
        except ValueError:
            has_score = False
    has_fin = False
    for k in ("Umsatz", "Eigenkapital", "Bilanzsumme", "Gewinn/Verlust", EK_QUOTE_COL):
        val = row_data.get(k)
        if isinstance(val, (int, float)) and abs(float(val)) > 1e-12:
            has_fin = True
            break
        n = _parse_money(val)
        if n is not None and abs(float(n)) > 1e-9:
            has_fin = True
            break
    if is_ma_listing and not has_fin:
        nz = str(row_data.get(NOTIZEN) or "")
        if "preis" in nz.lower() or "eur" in nz.lower():
            has_fin = True
    has_quelle = bool(str(row_data.get(QUELLE_COL) or "").strip())
    has_gf = is_ma_listing or bool(str(row_data.get(GF_COL) or "").strip())
    checks = sum([has_name, has_score, has_fin, has_quelle, has_gf])
    if checks < 2:
        return "unbrauchbar"
    if checks >= 3:
        return "OK"
    return "lückenhaft"


def _lead_sheet_row_list(headers: List[str], row_data: Mapping[str, Any]) -> List[Any]:
    """Eine Zeile fürs Sheet: Score/Finanzen als Zahlen (RAW → Sheets API number)."""
    out: List[Any] = []
    for h in headers:
        v = row_data.get(h, "")
        if h == "liquiditaet_score" or h in _FIN_EUR_HEADERS or h == EK_QUOTE_COL:
            out.append(_sheet_numeric_cell_value(h, v))
        else:
            out.append("" if v in (None, "") else str(v))
    return out


def _float_or_none(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    if hasattr(v, "item"):
        try:
            v = v.item()
        except (AttributeError, ValueError, TypeError):
            pass
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _company_record_from_kuzu(d: dict[str, Any]) -> CompanyRecord:
    qurl = str(d.get("quelle_url") or "").strip()
    if not qurl:
        qurl = "kuzu:lead_sync"
    gf = str(d.get("geschaeftsfuehrer") or "").strip()
    return CompanyRecord(
        firmenname=(d.get("firmenname") or "unbekannt").strip() or "unbekannt",
        register_nr=(d.get("register_nr") or "unbekannt").strip() or "unbekannt",
        rechtsform=(d.get("rechtsform") or "unbekannt").strip() or "unbekannt",
        sitz=(d.get("sitz") or "Berlin").strip() or "Berlin",
        registergericht=(d.get("registergericht") or "unbekannt").strip() or "unbekannt",
        status=_normalize_status_raw(d.get("status")),
        letzte_eintragung_datum=None,
        quelle_url=qurl[:2000],
        abfrage_timestamp=datetime.now(UTC),
        bilanzsumme_eur=_float_or_none(d.get("bilanzsumme_eur")),
        eigenkapital_eur=_float_or_none(d.get("eigenkapital_eur")),
        umsatz_eur=_float_or_none(d.get("umsatz_eur")),
        gewinn_verlust_eur=_float_or_none(d.get("gewinn_verlust_eur")),
        geschaeftsfuehrer=gf or None,
    )


def _ensure_all_lead_headers(ws: gspread.Worksheet) -> List[str]:
    """
    Setzt Zeile 1 exakt auf LEAD_COLUMNS (A…M) und leert N1:Y1.
    Werte in Z1 (Login) werden nicht als Header gelesen oder überschrieben.
    """
    merged = list(LEAD_COLUMNS)
    n = len(merged)
    scan = _row1_cells_a_through_y(ws)
    prior_head = scan[:n]
    tail_has_values = any(bool(scan[i]) for i in range(n, _SHEET_HEADER_SCAN_LAST_COL))
    if prior_head == merged and not tail_has_values:
        return merged

    end = rowcol_to_a1(1, n)
    default_sheet_rate_limiter.wait_if_needed()
    ws.update(f"A1:{end}", [merged], value_input_option="USER_ENTERED")
    if n < _SHEET_HEADER_SCAN_LAST_COL:
        tl = rowcol_to_a1(1, n + 1)
        br = rowcol_to_a1(1, _SHEET_HEADER_SCAN_LAST_COL)
        default_sheet_rate_limiter.wait_if_needed()
        ws.update(f"{tl}:{br}", [[""] * (_SHEET_HEADER_SCAN_LAST_COL - n)], value_input_option="USER_ENTERED")
    return merged


def _tag_demo_notizen_in_worksheet(ws: gspread.Worksheet, headers: List[str]) -> int:
    """Setzt ``Notizen`` auf ``DEMO`` für Zeilen mit Demo-``register_nr`` (Sheet wird nicht gelöscht)."""
    reg_i = _col_index(headers, "register_nr")
    not_i = _col_index(headers, NOTIZEN)
    if reg_i is None or not_i is None:
        return 0
    rows = ws.get_all_values() or []
    if len(rows) < 2:
        return 0
    cells: List[gspread.Cell] = []
    tagged = 0
    for r in range(2, len(rows) + 1):
        row = (rows[r - 1] if r - 1 < len(rows) else []) + [""] * len(headers)
        row = row[: len(headers)]
        reg = (row[reg_i] if reg_i < len(row) else "").strip()
        if reg not in DEMO_COMPANY_REGISTER_NR:
            continue
        cur = (row[not_i] if not_i < len(row) else "").strip()
        if "DEMO" in cur.upper():
            continue
        new_val = "DEMO" if not cur else f"{cur} | DEMO"
        cells.append(gspread.Cell(r, not_i + 1, new_val))
        tagged += 1
    if cells:
        default_sheet_rate_limiter.wait_if_needed()
        ws.update_cells(cells, value_input_option="USER_ENTERED")
    return tagged


def _kuzu_company_is_suppressed(
    suppression: SuppressionList, kuzu_row: Mapping[str, Any], gf_names: list[str]
) -> bool:
    """Do-Not-Contact-Check fuer eine Kuzu-Company-Zeile (Firma, Register-Nr, alle GF-Namen)."""
    if suppression.is_suppressed(
        company=kuzu_row.get("firmenname"), register_nr=kuzu_row.get("register_nr")
    ):
        return True
    # Firmenname auch gegen die Personen-Namensliste (Einzelunternehmer als Firma)
    if suppression.is_suppressed(name=kuzu_row.get("firmenname")):
        return True
    candidates = list(gf_names)
    raw_gf = str(kuzu_row.get("geschaeftsfuehrer") or "").strip()
    if raw_gf:
        candidates.append(raw_gf)
    return any(suppression.is_suppressed(name=n) for n in candidates)


def _sync_kuzu_leads_into_worksheet(
    worksheet_title: str, *, kuzu_db_path: Optional[str] = None
) -> tuple[int, int]:
    """
    Liest Company- und MAListing-Knoten, schreibt/aktualisiert Leads.
    Companies: liquider Score > 0 oder NULL.
    MAListings: alle (nexxt/DUB) mit synthetischer ``register_nr`` ``MLIST-…``.
    """
    gf_rows: list[dict[str, Any]] = []
    try:
        db_path = kuzu_db_path or (get_settings().get("kuzu") or {}).get("db_path", "./data/kuzu")
        with KuzuConnector(db_path, reset_graph=get_kuzu_reset_graph()) as db:
            company_q = """
                MATCH (c:Company)
                WHERE coalesce(c.liquiditaet_score, 0) > 0 OR c.liquiditaet_score IS NULL
                RETURN c.firmenname AS firmenname,
                       c.register_nr AS register_nr,
                       c.sitz AS sitz,
                       c.liquiditaet_score AS liquiditaet_score,
                       c.status AS status,
                       c.rechtsform AS rechtsform,
                       c.registergericht AS registergericht,
                       c.bilanzsumme_eur AS bilanzsumme_eur,
                       c.eigenkapital_eur AS eigenkapital_eur,
                       c.umsatz_eur AS umsatz_eur,
                       c.gewinn_verlust_eur AS gewinn_verlust_eur,
                       c.quelle_url AS quelle_url,
                       c.geschaeftsfuehrer AS geschaeftsfuehrer
                ORDER BY coalesce(c.liquiditaet_score, 0) DESC
                LIMIT 500
                """
            logger.info("Lead-Sync Kùzu Company-Query (Auszug): %s", " ".join(company_q.split())[:220])
            neo_rows = db.run(company_q) or []
            if neo_rows:
                logger.info(
                    "Lead-Sync Kùzu Company Stichprobe (max 3, Finanzen + quelle_url): %s",
                    [
                        {k: r.get(k) for k in ("firmenname", "umsatz_eur", "eigenkapital_eur", "quelle_url")}
                        for r in neo_rows[:3]
                    ],
                )
            ma_rows = db.run(
                """
                MATCH (m:MAListing)
                RETURN m.listing_id AS listing_id,
                       m.titel AS titel,
                       m.branche AS branche,
                       m.standort AS standort,
                       m.kaufpreis_min AS kaufpreis_min,
                       m.kaufpreis_max AS kaufpreis_max,
                       m.listing_typ AS listing_typ,
                       m.quelle_url AS quelle_url
                LIMIT 500
                """
            ) or []
            ma_rows = [m for m in ma_rows if ma_kuzu_row_passes_sheet_filter(m)]
            ma_rows.sort(key=ma_kuzu_row_sheet_sort_key)
            gf_rows = (
                db.run(
                    """
                    MATCH (p:Person)-[:IST_GESCHAEFTSFUEHRER]->(c:Company)
                    RETURN c.register_nr AS register_nr, p.name AS name
                    """
                )
                or []
            )
    except Exception:
        logger.exception("Kùzu-Abfrage für Lead-Sync fehlgeschlagen")
        raise

    gf_by_reg: dict[str, list[str]] = {}
    for gr in gf_rows:
        rk = str(gr.get("register_nr") or "").strip()
        nm = str(gr.get("name") or "").strip()
        if rk and nm:
            gf_by_reg.setdefault(rk, []).append(nm)

    if not neo_rows and not ma_rows:
        return (0, 0)

    _, ws = get_leads_worksheet(worksheet_title)
    headers = _ensure_all_lead_headers(ws)
    try:
        _format_lead_sheet_data_columns(ws)
    except Exception:
        logger.exception("gspread: Zahlenformat (Score/Finanzen) konnte nicht gesetzt werden")
    ncols = len(headers)
    hmap = {h: i for i, h in enumerate(headers)}

    all_vals = ws.get_all_values() or [headers]
    reg_idx = _col_index(headers, "register_nr")
    if reg_idx is None:
        reg_idx = 0
    by_reg: dict[str, int] = {}
    for r in range(2, len(all_vals) + 1):
        rowv = (all_vals[r - 1] if r - 1 < len(all_vals) else []) + [""] * ncols
        regv = (rowv[reg_idx] if reg_idx < len(rowv) else "").strip()
        if regv:
            by_reg[regv] = r

    pm_cfg = get_settings().get("property_matching") or {}
    matcher = PropertyMatcher(
        min_name_score=float(pm_cfg.get("min_score", 0.75)),
        min_location_score=float(pm_cfg.get("min_location_match", 0.35)),
    )
    cr_cfg = get_settings().get("cross_reference") or {}
    cr_matcher = CrossReferenceMatcher(
        CrossReferenceConfig(
            homeowner_db_path=str(cr_cfg.get("homeowner_db_path", "") or ""),
            fuzzy_name_threshold=int(cr_cfg.get("fuzzy_name_threshold", 85)),
            score_bonus=int(cr_cfg.get("score_bonus", 30)),
        )
    )
    # Do-Not-Contact-Gate (DSGVO Art. 21) — auch der Kuzu-Sync-Pfad darf
    # Widersprechende weder neu anlegen noch deren Zeilen aktualisieren.
    # Bereits frueher exportierte Zeilen bleiben stehen (Entfernung = Owner-Aktion).
    suppression = SuppressionList.load()
    suppressed_companies = 0

    to_append: List[List[Any]] = []
    row_updates: List[tuple[int, List[Any]]] = []
    logged_example_row = False

    for d in neo_rows:
        company = _company_record_from_kuzu(d)
        liq = d.get("liquiditaet_score")
        if liq is not None and hasattr(liq, "item"):
            liq = liq.item()
        liq_cell: Any = liq

        reg_key = str(d.get("register_nr") or "").strip()
        names_gf = gf_by_reg.get(reg_key, [])
        if _kuzu_company_is_suppressed(suppression, d, names_gf):
            suppressed_companies += 1
            continue
        gf_cell = (
            "; ".join(sorted(set(names_gf)))
            if names_gf
            else str(d.get("geschaeftsfuehrer") or "").strip()
        )
        q_raw = str(d.get("quelle_url") or company.quelle_url or "").strip()
        ums = d.get("umsatz_eur")
        ek = d.get("eigenkapital_eur")
        bil = d.get("bilanzsumme_eur")
        gv = d.get("gewinn_verlust_eur")
        ekf = _float_or_none(ek)
        bilf = _float_or_none(bil)
        ek_quote: Any = ""
        if ekf is not None and bilf is not None and bilf > 0:
            ek_quote = round(ekf / bilf, 4)

        row_data: dict[str, Any] = {h: "" for h in headers}
        for k, v in {
            "Firma": (d.get("firmenname") or "")[:2000],
            "register_nr": (d.get("register_nr") or "")[:200],
            "Sitz": (d.get("sitz") or "Berlin")[:200],
            RECHTSFORM_COL: (str(d.get("rechtsform") or ""))[:50],
            GF_COL: (gf_cell or "")[:500],
            "liquiditaet_score": liq_cell,
            "Branche": "",
            "Umsatz": ums,
            "Eigenkapital": ek,
            "Bilanzsumme": bil,
            EK_QUOTE_COL: ek_quote,
            "Gewinn/Verlust": gv,
            QUELLE_COL: _quelle_display(q_raw),
        }.items():
            if k in row_data:
                row_data[k] = v

        sheet_for_qual: dict[str, Any] = {
            "Branche": row_data.get("Branche") or "",
            "Umsatz": _money_cell_plain(ums) or "",
            "Eigenkapital": _money_cell_plain(ek) or "",
        }
        q = qualify_lead(company, sheet_row=sheet_for_qual)
        cr_hit = cr_matcher.match_person(company.firmenname, company.sitz, "")
        matches = matcher.find_matches(
            [company.firmenname], company_sitze=[company.sitz]
        )
        top = matches[:5]
        emp = ""
        if top:
            emp = "; ".join(
                f"{m.lage}: {m.adresse_geschaeftssitz} ({m.match_score:.0%})" for m in top
            )
        row_data[QUALIFIKATION] = q["text"]
        row_data[CROSS_REF] = "✅ Homeowner" if cr_hit else ""
        row_data[EMPFOHLENE_OBJEKTE] = emp
        if STATUS_COL in row_data and not row_data[STATUS_COL]:
            row_data[STATUS_COL] = "neu"
        row_data[DATENQUALITAET_COL] = _company_data_quality_label(d, gf_cell=gf_cell)

        new_row = _lead_sheet_row_list(headers, row_data)
        if not logged_example_row:
            logger.info("Lead-Sync Beispiel-Zeile (vor Write): %s", dict(zip(headers, new_row)))
            logged_example_row = True
        reg = (d.get("register_nr") or "").strip()
        rnum = by_reg.get(reg) if reg else None

        if rnum is not None:
            old = (all_vals[rnum - 1] if rnum - 1 < len(all_vals) else []) + [""] * ncols
            old = old[:ncols]
            for pr in (LETZTER_KONTAKT, NOTIZEN):
                pi = hmap.get(pr)
                if pi is not None and pi < len(old) and str(old[pi]).strip():
                    new_row[pi] = str(old[pi])
            s_pi = hmap.get(STATUS_COL)
            if (
                s_pi is not None
                and s_pi < len(old)
                and str(old[s_pi]).strip()
                and str(old[s_pi]).strip() != "neu"
            ):
                new_row[s_pi] = str(old[s_pi])
            row_updates.append((rnum, new_row))
        else:
            to_append.append(new_row)

    def _fmt_eur(v: Any) -> str:
        if v is None:
            return ""
        try:
            if hasattr(v, "item"):
                v = v.item()
            x = float(v)
            if x == int(x):
                return str(int(x))
            return f"{x:.0f}"
        except (TypeError, ValueError):
            return str(v)

    for m in ma_rows:
        lid = str(m.get("listing_id") or "").strip()
        if not lid:
            continue
        reg = f"MLIST-{lid}"
        titel = (m.get("titel") or "M&A Listing")[:2000]
        standort = (m.get("standort") or "Berlin")[:200]
        branche = (m.get("branche") or "").strip()
        ltyp = (m.get("listing_typ") or "Verkauf").strip()
        url = (m.get("quelle_url") or "").strip()[:2000]
        kmin = m.get("kaufpreis_min")
        kmax = m.get("kaufpreis_max")
        price_bits = []
        if kmin is not None or kmax is not None:
            price_bits.append(f"{_fmt_eur(kmin)}–{_fmt_eur(kmax)} EUR".replace("––", "–"))
        branche_cell = branche or ltyp
        src = "nexxt-change" if "nexxt-change" in url.lower() else ("DUB" if "dub.de" in url.lower() else "M&A")
        notiz = f"{src} | {ltyp}"
        if price_bits:
            notiz += f" | Preis {price_bits[0]}"

        fake_company = CompanyRecord(
            firmenname=titel[:200] or "Listing",
            register_nr=reg,
            rechtsform="M&A-Listing",
            sitz=standort,
            registergericht="n/a",
            status="aktiv",
            letzte_eintragung_datum=None,
            quelle_url=url or "kuzu:MAListing",
            abfrage_timestamp=datetime.now(UTC),
        )
        sheet_for_qual: dict[str, Any] = {"Branche": branche_cell}
        q = qualify_lead(fake_company, sheet_row=sheet_for_qual)
        cr_hit = cr_matcher.match_person(fake_company.firmenname, fake_company.sitz, "")
        try:
            matches = matcher.find_matches([fake_company.firmenname], company_sitze=[fake_company.sitz])
        except Exception:
            logger.debug("PropertyMatcher für Listing übersprungen", exc_info=True)
            matches = []
        top = matches[:3]
        emp = ""
        if top:
            emp = "; ".join(
                f"{x.lage}: {x.adresse_geschaeftssitz} ({x.match_score:.0%})" for x in top
            )
        if url and not emp:
            emp = url[:500]

        row_data: dict[str, Any] = {h: "" for h in headers}
        for k, v in {
            "Firma": titel,
            "register_nr": reg[:200],
            "Sitz": standort,
            RECHTSFORM_COL: "",
            GF_COL: "",
            "liquiditaet_score": "",
            "Branche": branche_cell[:500],
            EK_QUOTE_COL: "",
            QUALIFIKATION: q["text"],
            CROSS_REF: "✅ Homeowner" if cr_hit else "",
            EMPFOHLENE_OBJEKTE: emp,
            NOTIZEN: notiz[:2000],
            QUELLE_COL: _quelle_display(url),
        }.items():
            if k in row_data:
                row_data[k] = v
        if STATUS_COL in row_data and not row_data[STATUS_COL]:
            row_data[STATUS_COL] = "neu"
        row_data[DATENQUALITAET_COL] = _lead_row_datensatz_flag(row_data, is_ma_listing=True)

        new_row = _lead_sheet_row_list(headers, row_data)
        rnum = by_reg.get(reg)
        if rnum is not None:
            old = (all_vals[rnum - 1] if rnum - 1 < len(all_vals) else []) + [""] * ncols
            old = old[:ncols]
            for pr in (LETZTER_KONTAKT, NOTIZEN):
                pi = hmap.get(pr)
                if pi is not None and pi < len(old) and str(old[pi]).strip():
                    new_row[pi] = str(old[pi])
            s_pi = hmap.get(STATUS_COL)
            if (
                s_pi is not None
                and s_pi < len(old)
                and str(old[s_pi]).strip()
                and str(old[s_pi]).strip() != "neu"
            ):
                new_row[s_pi] = str(old[s_pi])
            row_updates.append((rnum, new_row))
        else:
            to_append.append(new_row)

    if suppressed_companies:
        logger.warning(
            "Lead-Sync: %d Firma/Firmen durch Do-Not-Contact-Liste unterdrueckt.",
            suppressed_companies,
        )
    _flush_lead_row_writes(ws, update_rows=row_updates, append_rows_data=to_append)
    return (len(neo_rows) - suppressed_companies, len(ma_rows))


def export_person_leads(
    person_sheet_title: Optional[str] = None,
    *,
    leads_worksheet_title: Optional[str] = None,
    kuzu_db_path: Optional[str] = None,
) -> int:
    """
    Schreibt aggregierte Person-Leads (Graph) auf ein separates Tabellenblatt.
    `leads_worksheet_title` ist reserviert für künftige Verknüpfung mit dem Firmen-Blatt.
    """
    _ = leads_worksheet_title
    gs = get_settings().get("google_sheets") or {}
    ptitle = person_sheet_title or gs.get("personen_leads_worksheet") or "Personen-Leads"
    db_path = kuzu_db_path or (get_settings().get("kuzu") or {}).get("db_path", "./data/kuzu")
    cr_cfg = get_settings().get("cross_reference") or {}
    cr_matcher = CrossReferenceMatcher(
        CrossReferenceConfig(
            homeowner_db_path=str(cr_cfg.get("homeowner_db_path", "") or ""),
            fuzzy_name_threshold=int(cr_cfg.get("fuzzy_name_threshold", 85)),
            score_bonus=int(cr_cfg.get("score_bonus", 30)),
        )
    )
    with KuzuConnector(db_path, reset_graph=get_kuzu_reset_graph()) as db:
        persons = db.run(
            """
            MATCH (p:Person)
            RETURN p.id AS id,
                   p.name AS name,
                   coalesce(p.phone, '') AS phone,
                   coalesce(p.plz, '') AS plz
            """,
            {},
        )
        if not persons:
            return 0
        # Do-Not-Contact-Gate: natuerliche Personen (Name + Telefon!) sind der
        # sensibelste Export-Pfad — Widersprechende werden hier hart gefiltert.
        suppression = SuppressionList.load()
        suppressed_persons = 0
        rows_out: List[List[Any]] = []
        for pr in persons:
            pid = str(pr.get("id") or "")
            name = str(pr.get("name") or "")
            phone = str(pr.get("phone") or "")
            plz = str(pr.get("plz") or "")
            if suppression.is_suppressed(name=name, phone=phone):
                suppressed_persons += 1
                continue
            detail = compute_aggregated_person_detail(pid, db)
            cr_hit = cr_matcher.match_person(name, plz, phone)
            rows_out.append(
                [
                    name,
                    str(detail["anzahl_firmen"]),
                    round(float(detail["total_score"]), 4),
                    ", ".join(detail["firmen"]),
                    "✅ Homeowner" if cr_hit else "",
                    phone,
                    "",
                ]
            )

    if suppressed_persons:
        logger.warning(
            "Personen-Leads: %d Person(en) durch Do-Not-Contact-Liste unterdrueckt.",
            suppressed_persons,
        )

    sh = open_workbook()
    try:
        pws = sh.worksheet(ptitle)
    except WorksheetNotFound:
        pws = sh.add_worksheet(title=ptitle, rows=1000, cols=20)

    end_h = rowcol_to_a1(1, len(PERSON_LEAD_COLUMNS))
    default_sheet_rate_limiter.wait_if_needed()
    pws.update(f"A1:{end_h}", [PERSON_LEAD_COLUMNS], value_input_option="RAW")
    if rows_out:
        ncols = len(PERSON_LEAD_COLUMNS)
        nrows = len(rows_out)
        end_b = rowcol_to_a1(1 + nrows, ncols)
        default_sheet_rate_limiter.wait_if_needed()
        pws.update(f"A2:{end_b}", rows_out, value_input_option="RAW")
    return len(rows_out)


def dashboard_sheet_sync(
    worksheet_title: Optional[str] = None, *, kuzu_db_path: Optional[str] = None
) -> SheetSyncResult:
    """
    Zuerst Kùzu → Leads-Blatt (Company + MAListing); dann Z1=Login, Erfasst/Neu/CRM; Demo-Zeilen taggen.
    """
    gs = get_settings().get("google_sheets") or {}
    title = worksheet_title or gs.get("leads_worksheet") or "Leads"
    n_companies = 0
    n_ma = 0

    try:
        n_companies, n_ma = _sync_kuzu_leads_into_worksheet(title, kuzu_db_path=kuzu_db_path)
        if n_companies or n_ma:
            logger.info(
                "Kùzu → Leads-Sheet: %d Firmen, %d M&A-Listings verarbeitet",
                n_companies,
                n_ma,
            )
    except Exception:
        logger.exception("Kùzu → Leads-Sheet Sync fehlgeschlagen (Sheet bleibt unverändert aus Sicht des Graph-Teils)")

    prev_login_raw = read_a1(title, "Z1")
    prev_login_dt = _parse_iso_dt(prev_login_raw)

    _, ws = get_leads_worksheet(title)
    headers = _ensure_all_lead_headers(ws)
    all_rows = ws.get_all_values()
    if len(all_rows) < 2:
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
        update_a1(title, "Z1", now_iso)
        return SheetSyncResult(0, n_companies, n_ma, 0)

    ncol = len(headers)
    idx_erfasst = _col_index(headers, ERFASST_AM)
    idx_neu = _col_index(headers, NEU_MARK)
    idx_kontakt = _col_index(headers, LETZTER_KONTAKT)
    idx_status = _col_index(headers, STATUS_COL)
    idx_notizen = _col_index(headers, NOTIZEN)

    now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
    cells: List[gspread.Cell] = []
    neu_count = 0

    for r in range(2, len(all_rows) + 1):
        row = all_rows[r - 1] + [""] * (ncol - len(all_rows[r - 1]))
        row = row[:ncol]

        def _cell_ci(ci: Optional[int]) -> str:
            if ci is None or ci >= len(row):
                return ""
            return str(row[ci]).strip()

        def _set_ci(ci: Optional[int], val: str) -> None:
            if ci is not None:
                cells.append(gspread.Cell(r, ci + 1, val))

        erfasst_raw = _cell_ci(idx_erfasst)
        if not erfasst_raw:
            _set_ci(idx_erfasst, now_iso)
            erfasst_dt = _parse_iso_dt(now_iso)
        else:
            erfasst_dt = _parse_iso_dt(erfasst_raw)

        if idx_neu is not None:
            if prev_login_dt and erfasst_dt and erfasst_dt > prev_login_dt:
                _set_ci(idx_neu, "✓")
                neu_count += 1
            else:
                _set_ci(idx_neu, "")

        if idx_status is not None and not _cell_ci(idx_status):
            _set_ci(idx_status, "neu")
        if idx_kontakt is not None and not _cell_ci(idx_kontakt):
            _set_ci(idx_kontakt, "")
        if idx_notizen is not None and not _cell_ci(idx_notizen):
            _set_ci(idx_notizen, "")

    if cells:
        default_sheet_rate_limiter.wait_if_needed()
        ws.update_cells(cells, value_input_option="USER_ENTERED")

    demo_tagged = 0
    try:
        _, ws2 = get_leads_worksheet(title)
        headers2 = _ensure_all_lead_headers(ws2)
        demo_tagged = _tag_demo_notizen_in_worksheet(ws2, headers2)
    except Exception:
        logger.exception("Demo-Notizen-Tagging fehlgeschlagen")

    update_a1(title, "Z1", now_iso)
    return SheetSyncResult(neu_count, n_companies, n_ma, demo_tagged)


def row_to_company(row: dict[str, Any]) -> CompanyRecord:
    """Baut ein minimales CompanyRecord aus flexiblen Sheet-Spalten."""
    name = _pick(row, "Firma", "firmenname", "Firmenname", "Name", "Unternehmen")
    sitz = _pick(row, "Sitz", "sitz", "Ort", "Stadt") or "Berlin"
    reg = _pick(row, "register_nr", "HRB", "Register", "RegisterNr")
    now = datetime.now(UTC)
    register_nr = company_register_key(reg or None, name, sitz)
    return CompanyRecord(
        firmenname=name or "unbekannt",
        register_nr=register_nr,
        rechtsform="unbekannt",
        sitz=sitz,
        registergericht="unbekannt",
        status="aktiv",
        letzte_eintragung_datum=None,
        quelle_url="google_sheet:leads",
        abfrage_timestamp=now,
    )


def enrich_leads_recommendations(worksheet_title: Optional[str] = None) -> int:
    """
    Liest Leads, schreibt Empfohlene Objekte, Qualifikation (Ampel).
    """
    gs = get_settings().get("google_sheets") or {}
    title = worksheet_title or gs.get("leads_worksheet") or "Leads"
    records = read_worksheet_records(title, expected_headers=LEAD_COLUMNS)
    if not records:
        logger.info("Keine Lead-Zeilen im Sheet.")
        return 0

    pm_cfg = get_settings().get("property_matching") or {}
    scorer = LiquidityScorer()
    matcher = PropertyMatcher(
        min_name_score=float(pm_cfg.get("min_score", 0.75)),
        min_location_score=float(pm_cfg.get("min_location_match", 0.35)),
    )
    recommendations: List[str] = []
    qualifikationen: List[str] = []

    for row in records:
        company = row_to_company(row)
        _ = scorer.score(company, [])
        matches = matcher.find_matches([company.firmenname], company_sitze=[company.sitz])
        top = matches[:5]
        if top:
            recommendations.append(
                "; ".join(
                    f"{m.lage}: {m.adresse_geschaeftssitz} ({m.match_score:.0%})" for m in top
                )
            )
        else:
            recommendations.append("")

        q = qualify_lead(company, sheet_row=row)
        qualifikationen.append(q["text"])

    update_column_by_header(title, EMPFOHLENE_OBJEKTE, recommendations, start_data_row=2)
    update_column_by_header(title, QUALIFIKATION, qualifikationen, start_data_row=2)
    return len(recommendations)
