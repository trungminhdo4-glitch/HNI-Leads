"""
Handelsregister.de — erweiterte Suche über mechanize (ohne Playwright).

Navigation entspricht bundesAPI/handelsregister: Startseite → naviForm → Suchmaske „form“,
nicht direkt ``erweitertesuche.xhtml`` (liefert ohne Session oft HTTP 400).
"""

from __future__ import annotations

import logging
import re
import time
import unicodedata
import warnings
from datetime import UTC, datetime
from typing import Any, Literal, Optional
from urllib.parse import parse_qs, urljoin, urlparse, urlencode

import mechanize
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

from legal_osint_tracker.models.entities import CompanyRecord

logger = logging.getLogger(__name__)

HR_ORIGIN = "https://www.handelsregister.de"
USER_AGENT = "Mozilla/5.0 (compatible; HNI-Leads-Research/1.0)"

# Rate: < 60/h → mindestens 60s/60 = 1s; Vorgabe 1.5s zwischen Requests.
RATE_DELAY_SEC = 1.5
HR_TIMEOUT_SEC = 30
HR_MAX_RETRIES = 3

# Bundesland → Checkbox ``form:<Name>_input`` (Bezeichnung wie im Portal).
_BUNDESLAND_LABEL: dict[str, str] = {
    "baden-württemberg": "Baden-Württemberg",
    "baden-wuerttemberg": "Baden-Württemberg",
    "bayern": "Bayern",
    "berlin": "Berlin",
    "brandenburg": "Brandenburg",
    "bremen": "Bremen",
    "hamburg": "Hamburg",
    "hessen": "Hessen",
    "mecklenburg-vorpommern": "Mecklenburg-Vorpommern",
    "niedersachsen": "Niedersachsen",
    "nordrhein-westfalen": "Nordrhein-Westfalen",
    "rheinland-pfalz": "Rheinland-Pfalz",
    "saarland": "Saarland",
    "sachsen": "Sachsen",
    "sachsen-anhalt": "Sachsen-Anhalt",
    "schleswig-holstein": "Schleswig-Holstein",
    "thüringen": "Thüringen",
    "thueringen": "Thüringen",
}

# ISO-Kürzel (Anschluss an Portal-Checkbox über Normalisierung → Bundesland-Name).
_ISO_TO_STATE_NAME: dict[str, str] = {
    "BW": "Baden-Württemberg",
    "BY": "Bayern",
    "BE": "Berlin",
    "BB": "Brandenburg",
    "HB": "Bremen",
    "HH": "Hamburg",
    "HE": "Hessen",
    "MV": "Mecklenburg-Vorpommern",
    "NI": "Niedersachsen",
    "NW": "Nordrhein-Westfalen",
    "RP": "Rheinland-Pfalz",
    "SL": "Saarland",
    "SN": "Sachsen",
    "ST": "Sachsen-Anhalt",
    "SH": "Schleswig-Holstein",
    "TH": "Thüringen",
}

# Rechtsform → ``form:rechtsform_input`` (Werte aus Portal-Select).
_RECHTSFORM_VALUES: dict[str, str] = {
    "ag": "1",
    "aktiengesellschaft": "1",
    "gmbh": "8",
    "gesellschaft mit beschränkter haftung": "8",
    "gesellschaft mit beschraenkter haftung": "8",
    "ug": "8",  # oft HRB wie GmbH; identisch zum Select „GmbH“-nahe Typen — ggf. verfeinern
    "ohg": "12",
    "kg": "10",
    "eg": "2",
    "ev": "3",
    "eingetragene genossenschaft": "2",
    "eingetragener verein": "3",
}

_REG_NR_RE = re.compile(
    r"(HRA|HRB|GsR|GnR|VR|PR)\s*[\dA-Za-z]+(?:\s+[A-Z])?\b",
    flags=re.IGNORECASE,
)


def _sleep_rate_limit(last_ts_holder: list[float]) -> None:
    if not last_ts_holder:
        last_ts_holder.append(0.0)
    now = time.monotonic()
    elapsed = now - last_ts_holder[0]
    if elapsed < RATE_DELAY_SEC:
        time.sleep(RATE_DELAY_SEC - elapsed)
    last_ts_holder[0] = time.monotonic()


def _normalize_bundesland_key(name_or_code: str) -> str:
    raw = (name_or_code or "").strip()
    if not raw:
        return "Berlin"
    up = raw.upper()
    if len(up) == 2 and up in _ISO_TO_STATE_NAME:
        return _ISO_TO_STATE_NAME[up]
    low = (
        raw.lower()
        .replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ß", "ss")
    )
    if low in _BUNDESLAND_LABEL:
        return _BUNDESLAND_LABEL[low]
    # exakter Name wie im Portal
    for label in _BUNDESLAND_LABEL.values():
        if label.lower() == raw.lower():
            return label
    return raw


def _checkbox_control_name(bundesland_display: str) -> str:
    return f"form:{bundesland_display}_input"


def _status_to_literal(
    raw: str,
) -> Literal["aktiv", "geloescht", "insolvent", "unbekannt"]:
    """Mappt HR-Status-Text auf CompanyRecord.status."""
    t = (raw or "").strip().lower()
    if "aktuell" in t or "active" in t:
        return "aktiv"
    if "gelösch" in t or "geloesch" in t or ("auf" in t and "gel" in t):
        return "geloescht"
    if "insolvenz" in t:
        return "insolvent"
    return "unbekannt"


def _register_nr_suffix(register_nr: str, bundesland: str, reg_type: str) -> str:
    """Berlin/Bremen: implizites Suffix wie in bundesAPI ``parse_result``."""
    r = (register_nr or "").strip()
    if not r:
        return r
    suffix_map = {
        "Berlin": {
            "HRB": " B",
            "HRA": " B",
            "GsR": " B",
            "GnR": " B",
            "VR": " B",
            "PR": " B",
        },
        "Bremen": {
            "HRA": " HB",
            "HRB": " HB",
            "GnR": " HB",
            "VR": " HB",
            "PR": " HB",
            "GsR": " HB",
        },
    }
    suff = suffix_map.get(bundesland, {}).get(reg_type.upper() if reg_type else "", "")
    if suff and not r.endswith(suff.strip()):
        return r + suff
    return r


_FAMILY_TOKEN_DENY = frozenset(
    {
        "bestellt",
        "allein",
        "wenn",
        "sind",
        "wird",
        "oder",
        "die",
        "mit",
        "nicht",
        "kein",
        "sie",
        "der",
        "das",
        "ein",
        "eine",
    }
)


# Oft im Gegenstand/Produkt-Text, nicht Personenname
_NON_PERSON_SUBSTRINGS = (
    "anlagen",
    "vertrieb",
    "handels",
    "gesellschaft",
    "betrieb",
    "ausstattungen",
    "verpackungs",
    "baustoff",
    "immobilie",
    "wohnungs",
)


_GIVEN_FIRST_TOKEN_DENY = frozenset(
    {
        "der",
        "die",
        "das",
        "und",
        "oder",
        "mit",
        "von",
        "zu",
        "im",
        "am",
        "beim",
        "vom",
        "an",
        "auf",
        "es",
        "sich",
    }
)


_BOILERPLATE_HINTS = (
    "so vertritt",
    "vertritt er die gesellschaft",
    "gemeinschaftlich durch",
    "mehrere geschäftsführer",
    "einzelvertretungsberechtigt",
    "mit einem prokuristen",
    "geschäftsführer in gemeinschaft",
)


def _token_looks_like_boilerplate(token: str) -> bool:
    low = (token or "").strip().lower()
    if len(low) < 3:
        return True
    if any(h in low for h in _BOILERPLATE_HINTS):
        return True
    if low in {"bestellt", "allein", "oder"}:
        return True
    return False


def _looks_like_family_name_chunk(chunk: str) -> bool:
    s = (chunk or "").strip()
    if len(s) < 2 or len(s) > 90:
        return False
    low = s.lower()
    if any(sub in low for sub in _NON_PERSON_SUBSTRINGS):
        return False
    if _token_looks_like_boilerplate(s):
        return False
    first_tok = s.split()[0].lower() if s.split() else ""
    if first_tok in _FAMILY_TOKEN_DENY:
        return False
    # Nachname / Doppelname: Meier, von Müller, Müller-Schmidt
    return bool(
        re.match(
            r"^(?:von\s+der\s+|von\s+|zu\s+)?[A-ZÄÖÜ][\w\-]*(?:[\s\-]+[A-ZÄÖÜ][\w\-]*)*$",
            s,
        )
    )


def _looks_like_given_name_chunk(chunk: str) -> bool:
    s = (chunk or "").strip()
    if len(s) < 2 or len(s) > 90:
        return False
    low = s.lower()
    if any(sub in low for sub in _NON_PERSON_SUBSTRINGS):
        return False
    if s.startswith("*"):
        return False
    if _token_looks_like_boilerplate(s):
        return False
    first_tok = s.split()[0].lower()
    if first_tok in _GIVEN_FIRST_TOKEN_DENY:
        return False
    # HR zeigt üblicherweise Vornamen mit Großbuchstaben (inkl. „McDonald“)
    if not re.match(r"^[A-ZÄÖÜ]", s.strip()):
        return False
    # Vornamen (ein oder mehrere Wörter)
    return bool(
        re.match(r"^[A-ZÄÖÜ][a-zäöüß\-]*(?:\s+[A-ZÄÖÜ][a-zäöüß\-]*)*$", s)
        or re.match(r"^[A-ZÄÖÜ][a-zäöüß\-]*(?:\s+[a-zäöüß][a-zäöüß\-]*)+$", s)
    )


def _split_multi_person_chunks(blob: str) -> list[str]:
    """Teilt GF-Abschnitt an typischen Trennern für mehrere Personen."""
    b = re.sub(r"\s+", " ", (blob or "").strip())
    if not b:
        return []
    parts = re.split(r"\s*(?:;|\|)\s*|\s*\n+", b)
    out = [p.strip() for p in parts if p.strip()]
    return out if out else [b]


def _first_family_given_pair(chunk: str) -> Optional[tuple[str, str]]:
    """
    Aus einem Teilstück wie „Müller, Hans, Berlin“ oder „Mustermann, Eva Maria, Hamburg“
    das Paar (Nachname(n), Vorname(n)) ermitteln.
    """
    chunk = chunk.strip()
    if not chunk:
        return None
    # Text vor erstem Komma kann noch Label-Müll enthalten — schneide ab letztem „: “ vor Namen
    if ":" in chunk.split(",")[0]:
        chunk = re.sub(r"^.*?:\s*", "", chunk, count=1)
    parts = [p.strip() for p in chunk.split(",")]
    parts = [p for p in parts if p]
    if len(parts) < 2:
        return None
    fam = parts[0].strip()
    vor = parts[1].strip()
    # „bestellt“ o. Ä. als Pseudo-Familienname
    if not _looks_like_family_name_chunk(fam):
        return None
    if not _looks_like_given_name_chunk(vor):
        return None
    return (fam, vor)


def _extract_si_pipe_geschaeftsfuehrer(text: str) -> Optional[str]:
    """
    Strukturierter SI-Export (Handelsregister): oft ``…| Vorname | Nachname | YYYY-MM-DD |…``.
    Felder sind pipe-getrennt; vor dem Vornamen steht nicht immer eine Pipe am Zeilenanfang.
    """
    if not text or not text.strip():
        return None
    # SI liefert oft Felder durch Zeilenumbruch getrennt — zu Pipes normalisieren (nicht nur echtes "|" im Roh-HTML).
    compact = re.sub(r"\s+", " ", text.replace("\n", "|")).strip()
    fence = f"|{compact}|"
    names: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(
        r"\|\s*([^|]{2,55}?)\s*\|\s*([^|]{2,55}?)\s*\|\s*(\d{4}-\d{2}-\d{2})\s*\|",
        fence,
    ):
        vor, nach = m.group(1).strip(), m.group(2).strip()
        if len(vor) < 2 or len(nach) < 2:
            continue
        # Nur ASCII-Buchstaben prüfen — vermeidet kaputte UTF-8-Zeichenklassen in Regex;
        # Umlaute im Nachnamen werden über weiteres [A-Za-z] (z. B. „S“ in „Störmer“) erkannt.
        if not re.search(r"[A-Za-z]", vor) or not re.search(r"[A-Za-z]", nach):
            continue
        if re.search(r"^\d+$", vor) or re.search(r"^\d+$", nach):
            continue
        if any(sub in vor.lower() for sub in _NON_PERSON_SUBSTRINGS) or any(
            sub in nach.lower() for sub in _NON_PERSON_SUBSTRINGS
        ):
            continue
        if vor.split()[0].lower() in _GIVEN_FIRST_TOKEN_DENY:
            continue
        pair = f"{nach}, {vor}"
        if pair not in seen:
            seen.add(pair)
            names.append(pair)
    return "; ".join(names) if names else None


def _extract_geschaeftsfuehrer(text: str) -> Optional[str]:
    """
    Extrahiert Geschäftsführer-Namen aus HR-Auszug-Klartext (kein reiner Vertretungs-/Formularblock).
    Rückgabe z. B. ``Müller, Hans`` oder ``Müller, Hans; Schmidt, Eva``.
    """
    if not text or not text.strip():
        return None
    si_gf = _extract_si_pipe_geschaeftsfuehrer(text)
    if si_gf:
        return si_gf

    compact = re.sub(r"\s+", " ", text.strip())
    collected: list[str] = []
    seen: set[str] = set()

    def add_pair(fam: str, vor: str) -> None:
        pair = f"{fam.strip()}, {vor.strip()}"
        if pair in seen:
            return
        seen.add(pair)
        collected.append(pair)

    # 1) Explizite Schlüsselwörter mit Komma-Namen direkt dahinter
    kw_pat = re.compile(
        r"(?:Geschäftsführer(?:in)?|Vorstand|Inhaber(?:in)?|persönlich haftende(?:r)? Gesellschafter)\s*:\s*",
        flags=re.IGNORECASE,
    )
    for m in kw_pat.finditer(compact):
        tail = compact[m.end() : m.end() + 550]
        cut = re.split(
            r"(?=Unternehmensgegenstand|Prokura\b|Stammkapital|Gesch[aä]ftsf[uü]hrer\b)",
            tail,
            maxsplit=1,
        )[0]
        for piece in _split_multi_person_chunks(cut):
            pair = _first_family_given_pair(piece)
            if pair:
                add_pair(pair[0], pair[1])

    # 2) „bestellt:“ mit Namen (nicht „bestellt, so vertritt“ — dort kein Doppelpunkt nach bestellt)
    bestellt_pat = re.compile(
        r"\bbestellt\s*:\s*(?![,\s]*so\b)([A-ZÄÖÜ][^,:]{0,90}?),\s*([A-ZÄÖÜa-zäöüß][^,:]{0,90}?)"
        r"(?=\s*,|\s*$|\s+\*)",
        flags=re.IGNORECASE,
    )
    for m in bestellt_pat.finditer(compact):
        fam, vor = m.group(1).strip(), m.group(2).strip()
        if _looks_like_family_name_chunk(fam) and _looks_like_given_name_chunk(vor):
            add_pair(fam, vor)

    # 3) Fallback: typisches „Nachname, Vorname, Stadt“ im gesamten Text (ohne Boilerplate-Zeilen)
    if not collected:
        for m in re.finditer(
            r"\b([A-ZÄÖÜ][a-zäöüß\-]+(?:\s+[A-ZÄÖÜ][a-zäöüß\-]+)?),\s*"
            r"([A-ZÄÖÜa-zäöüß][a-zäöüß\-]*(?:\s+[A-ZÄÖÜa-zäöüß][a-zäöüß\-]*)*),"
            r"\s*(?:Berlin|Hamburg|München|Frankfurt|Köln|Leipzig|Dresden|[A-ZÄÖÜ][a-zäöüß\-]{2,20}|(?:\*|\d{1,2}\.\d{1,2}\.\d{4}))",
            compact,
        ):
            fam, vor = m.group(1).strip(), m.group(2).strip()
            low_ctx = compact[max(0, m.start() - 120) : m.end() + 40].lower()
            if any(h in low_ctx for h in _BOILERPLATE_HINTS):
                continue
            if _looks_like_family_name_chunk(fam) and _looks_like_given_name_chunk(vor):
                add_pair(fam, vor)

    return "; ".join(collected) if collected else None


def _parse_money_eur(text: str) -> Optional[float]:
    if not text:
        return None
    s = text.replace("\xa0", " ").strip()
    m = re.search(
        r"([\d\.]+,\d{2})\s*(?:EUR|€)|(?:EUR|€)\s*([\d\.]+,\d{2})",
        s,
        flags=re.IGNORECASE,
    )
    chunk = None
    if m:
        chunk = m.group(1) or m.group(2)
    else:
        m2 = re.search(r"([\d]{1,3}(?:\.\d{3})*(?:,\d{2})?)", s)
        if m2:
            chunk = m2.group(1)
    if not chunk:
        return None
    norm = chunk.replace(".", "").replace(",", ".")
    try:
        return float(norm)
    except ValueError:
        return None


def _parse_search_result_row(tr: Any, *, bundesland: str) -> Optional[dict[str, str]]:
    """
    Parst eine Datenzeile aus ``ergebnissForm:selectedSuchErgebnisFormTable_data``
    (verschachtelte ui-panelgrid-Struktur).
    """
    inner = tr.find("table", class_=lambda c: bool(c) and "ui-panelgrid" in str(c))
    if not inner:
        return None
    tbody_inner = inner.find("tbody") or inner
    rows = tbody_inner.find_all("tr", recursive=False)
    if len(rows) < 2:
        return None
    head_td = rows[0].find("td")
    row_name = rows[1]
    name_td = row_name.find(
        "span", class_=lambda c: bool(c) and "marginLeft20" in str(c)
    )
    if name_td:
        name_td = name_td.find_parent("td") or row_name.find("td")
    else:
        name_td = row_name.find("td")
    if not head_td or not name_td:
        return None
    court_span = head_td.find(
        "span", class_=lambda c: bool(c) and "fontWeightBold" in str(c)
    )
    court_block = (
        court_span.get_text(" ", strip=True)
        if court_span
        else head_td.get_text(" ", strip=True)
    )
    firm_span = name_td.find(
        "span", class_=lambda c: bool(c) and "marginLeft20" in str(c)
    )
    firmenname = (
        firm_span.get_text(" ", strip=True)
        if firm_span
        else name_td.get_text(" ", strip=True)
    ).strip()
    vertical = row_name.find_all(
        "span",
        class_=lambda c: bool(c) and "verticalText" in str(c),
    )
    sitz_raw = vertical[0].get_text(" ", strip=True) if len(vertical) >= 1 else ""
    status_raw = vertical[1].get_text(" ", strip=True) if len(vertical) >= 2 else ""
    mreg = _REG_NR_RE.search(court_block)
    register_nr = mreg.group(0).strip() if mreg else ""
    reg_type = mreg.group(1).upper() if mreg else ""
    if register_nr and bundesland:
        register_nr = _register_nr_suffix(register_nr, bundesland, reg_type)
    rechtsform = "unbekannt"
    fn_low = firmenname.lower()
    if " gmbh" in fn_low or fn_low.endswith("gmbh"):
        rechtsform = "GmbH"
    elif " ag" in fn_low or fn_low.endswith("ag"):
        rechtsform = "AG"
    elif " ug" in fn_low:
        rechtsform = "UG"
    elif " kg" in fn_low:
        rechtsform = "KG"
    elif "egbr" in fn_low.replace(" ", "").lower() or "gbr" in fn_low.lower():
        rechtsform = "eGbR"
    return {
        "firmenname": firmenname or "unbekannt",
        "register_nr": register_nr or "unbekannt",
        "rechtsform": rechtsform,
        "sitz": sitz_raw or bundesland,
        "registergericht": court_block[:500] if court_block else "unbekannt",
        "status_raw": status_raw or "",
    }


def _parse_results_table(
    html: str,
) -> tuple[list[dict[str, str]], Optional[BeautifulSoup]]:
    """
    Suchergebnis-Tabelle: ``tbody#ergebnissForm:selectedSuchErgebnisFormTable_data`` /
    Zeilen ``tr[data-ri]``.
    """
    soup = BeautifulSoup(html, "html.parser")
    tbody = soup.find("tbody", id="ergebnissForm:selectedSuchErgebnisFormTable_data")
    if not tbody:
        logger.debug(
            "Kein tbody ergebnissForm:selectedSuchErgebnisFormTable_data — Fallback role=grid"
        )
        grid = soup.find("table", role="grid")
        if not grid:
            return [], soup
        rows = grid.find_all("tr", attrs={"data-ri": True})
    else:
        rows = tbody.find_all("tr", attrs={"data-ri": True})
    out: list[dict[str, str]] = []
    for tr in rows:
        if not tr.get("data-ri"):
            continue
        bund = ""
        inner_tbl = tr.find(
            "table", class_=lambda c: bool(c) and "ui-panelgrid" in str(c)
        )
        if inner_tbl:
            first_row = inner_tbl.find("tr")
            if first_row:
                td0 = first_row.find("td")
                if td0:
                    bund = (
                        td0.get_text(" ", strip=True).split()[0]
                        if td0.get_text(strip=True)
                        else ""
                    ) or ""
        parsed = _parse_search_result_row(tr, bundesland=bund or "Berlin")
        if parsed:
            out.append(parsed)
    return out, soup


def parse_structured_register_html(html: str) -> dict[str, Any]:
    """
    Extrahiert typische Felder aus „strukturiertem“ Register-HTML (z. B. Detailseiten).
    Robust gegen Layout-Änderungen: mehrere Regex-/Label-Heuristiken.
    """
    soup = BeautifulSoup(html, "html.parser")
    text = unicodedata.normalize("NFC", soup.get_text("\n", strip=True))
    out: dict[str, Any] = {
        "geschaeftsfuehrer": None,
        "unternehmensgegenstand": None,
        "stammkapital_eur": None,
    }

    gf_section = re.search(
        r"Gesch[aä]ftsf[uü]hrer(?:in)?\s*:?\s*(.*?)"
        r"(?=Unternehmensgegenstand|Prokura\b|Stammkapital|€\s*Stammkapital|Registerbekanntmachung|$)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    gf_blob = gf_section.group(1).strip() if gf_section else ""

    blob_for_extract = gf_blob
    if blob_for_extract and not re.search(
        r"Gesch[aä]ftsf[uü]hrer", blob_for_extract, flags=re.IGNORECASE
    ):
        blob_for_extract = "Geschäftsführer: " + blob_for_extract.strip()

    extracted_gf = (
        _extract_geschaeftsfuehrer(blob_for_extract) if blob_for_extract else None
    )
    if not extracted_gf:
        extracted_gf = _extract_geschaeftsfuehrer(text)

    if extracted_gf:
        out["geschaeftsfuehrer"] = extracted_gf
    elif gf_blob and len(gf_blob) > 15:
        logger.debug(
            "GF-Extraktion: kein Name erkannt; Klartext (1000 Zeichen): %s",
            text[:1000],
        )

    ug_match = re.search(
        r"Unternehmensgegenstand\s*:?\s*(.+?)(?:\n|Stammkapital|Gesch[aä]ftsf|€|$)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if ug_match:
        raw = re.sub(r"\s+", " ", ug_match.group(1).strip())[:2000]
        if raw:
            out["unternehmensgegenstand"] = raw

    st_match = re.search(
        r"Stammkapital\s*:?\s*([^\n]{1,120})",
        text,
        flags=re.IGNORECASE,
    )
    if st_match:
        out["stammkapital_eur"] = _parse_money_eur(st_match.group(1))

    return out


class HandelsregisterClient:
    def __init__(self) -> None:
        self._rate_last: list[float] = []
        self._browser: Optional[mechanize.Browser] = None
        self._last_search_html: str = ""
        self._last_search_url: str = ""
        self._logged_raw_search_response: bool = False
        self._proxy: Optional[dict[str, str]] = None
        self._proxy_pool: list[dict[str, str]] = []
        self._proxy_index: int = 0
        self._retry_count: int = 0
        self._load_proxy_config()

    def _new_browser(self) -> mechanize.Browser:
        br = mechanize.Browser()
        br.set_handle_robots(False)
        br.set_handle_equiv(True)
        br.set_handle_gzip(True)
        br.set_handle_refresh(False)
        br.set_handle_redirect(True)
        br.set_handle_referer(True)
        br.addheaders = [
            ("User-Agent", USER_AGENT),
            ("Accept-Language", "de-DE,de;q=0.9"),
            (
                "Accept",
                "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            ),
        ]
        if self._proxy:
            br.set_proxies(self._proxy)
        return br

    def _throttle(self) -> None:
        _sleep_rate_limit(self._rate_last)

    def _load_proxy_config(self) -> None:
        """Lädt Proxy-Konfiguration aus .env (BrightData) + Fallback-Liste."""
        try:
            import os as _os
            from legal_osint_tracker.config.proxy import load_proxy_config
            from legal_osint_tracker.config.config_loader import get_settings

            self._proxy_pool = []
            pc = load_proxy_config()
            if pc.enabled and pc.is_configured:
                main = {"http": pc.url, "https": pc.url}
                self._proxy = main
                self._proxy_pool.append(main)
                logger.info("HandelsregisterClient: BrightData-Proxy geladen.")

            s = get_settings()
            fallbacks = (s.get("proxy") or {}).get("fallback_proxy_list") or []
            for fb in fallbacks:
                if not isinstance(fb, dict):
                    continue
                host = fb.get("host", "")
                port = fb.get("port", 0)
                user = fb.get("user", "")
                pwd = fb.get("password", "")
                if host and port and user and pwd:
                    url = f"http://{user}:{pwd}@{host}:{port}"
                    entry = {"http": url, "https": url}
                    self._proxy_pool.append(entry)
            logger.info(
                "HandelsregisterClient: %d Proxies im Pool.",
                len(self._proxy_pool),
            )
        except Exception:
            self._proxy = None
            self._proxy_pool = []

    def _rotate_proxy(self) -> None:
        """Rotiert zum nächsten Proxy im Pool. Setzt ``self._proxy``."""
        if not self._proxy_pool:
            logger.warning(
                "HandelsregisterClient: Kein Proxy-Pool — Rotation wirkungslos."
            )
            return
        self._proxy_index = (self._proxy_index + 1) % len(self._proxy_pool)
        self._proxy = self._proxy_pool[self._proxy_index]
        proxy_host = self._proxy.get("http", "") if self._proxy else ""
        logger.info(
            "HandelsregisterClient: Proxy rotiert (%d/%d) — %s",
            self._proxy_index + 1,
            len(self._proxy_pool),
            proxy_host.split("@")[-1] if "@" in proxy_host else proxy_host,
        )

    def _go_extended_search_form(self, br: mechanize.Browser) -> bool:
        """Startseite → naviForm → erweiterte Suche (Maske ``form``)."""
        self._throttle()
        r = br.open(HR_ORIGIN, timeout=HR_TIMEOUT_SEC)
        if r.code != 200:
            logger.warning("Handelsregister Startseite HTTP %s", r.code)
            return False
        self._throttle()
        br.select_form(name="naviForm")
        br.form.new_control(
            "hidden",
            "naviForm:erweiterteSucheLink",
            {"value": "naviForm:erweiterteSucheLink"},
        )
        br.form.new_control("hidden", "target", {"value": "erweiterteSucheLink"})
        r2 = br.submit()
        if r2.code != 200:
            logger.warning(
                "Handelsregister Navigation erweiterte Suche HTTP %s", r2.code
            )
            return False
        return True

    def search_companies(
        self,
        schlagwort: str,
        bundesland: str = "Berlin",
        rechtsform: Optional[str] = None,
        max_results: int = 50,
    ) -> list[CompanyRecord]:
        """
        POST-Suche im HR. Parst die Ergebnistabelle (Suchergebnis-Seite).
        Felder GF / Gegenstand / Stammkapital bleiben leer — Details siehe ``get_company_details``.
        """
        ts = datetime.now(UTC)
        state_name = _normalize_bundesland_key(bundesland)
        br = self._new_browser()
        self._browser = br

        try:
            if not self._go_extended_search_form(br):
                return []

            self._throttle()
            br.select_form(name="form")
            br["form:schlagwoerter"] = schlagwort
            for c in br.form.controls:
                if c.name == "form:schlagwortOptionen":
                    br.form.set_value(["1"], c.name)
                    break
            cb_name = _checkbox_control_name(state_name)
            try:
                br[cb_name] = ["on"]
            except mechanize.ControlNotFoundError:
                logger.warning(
                    "Unbekanntes Bundesland-Checkbox %s — Suche ohne Länderfilter.",
                    cb_name,
                )
            if rechtsform:
                key = rechtsform.strip().lower()
                rf_val = _RECHTSFORM_VALUES.get(key)
                if rf_val:
                    try:
                        br["form:rechtsform_input"] = [rf_val]
                    except Exception:
                        logger.debug(
                            "Rechtsform-Select konnte nicht gesetzt werden",
                            exc_info=True,
                        )

            self._throttle()
            resp = br.submit(name="form:btnSuche")
            resp_code = getattr(resp, "code", 0)
            if resp_code == 429:
                logger.warning(
                    "Handelsregister HTTP 429 (Rate-Limit) — rotiere Proxy + 120s Cooldown."
                )
                self._retry_count += 1
                self._rotate_proxy()
                if self._retry_count <= HR_MAX_RETRIES:
                    time.sleep(120)
                    return self.search_companies(
                        schlagwort=schlagwort,
                        bundesland=bundesland,
                        rechtsform=rechtsform,
                        max_results=max_results,
                    )
                return []
            if resp_code not in (200, 0) and resp_code:
                logger.warning(
                    "Handelsregister Suche HTTP %s — leere Liste.", resp_code
                )
                return []

            html = resp.read().decode("utf-8", errors="replace")
            self._last_search_html = html
            self._last_search_url = br.geturl() or ""

            if not self._logged_raw_search_response:
                self._logged_raw_search_response = True
                logger.debug(
                    "Handelsregister erste Suche: URL=%s HTML-Länge=%d (Ausschnitt)=%s",
                    self._last_search_url,
                    len(html),
                    html[:800].replace("\n", " "),
                )

            try:
                rows, _soup = _parse_results_table(html)
            except Exception:
                logger.error(
                    "Handelsregister Suchergebnis nicht parsebar. HTML-Ausschnitt: %s",
                    html[:500].replace("\n", " "),
                    exc_info=True,
                )
                return []

            if not rows:
                logger.error(
                    "Keine Tabellenzeilen erkannt. HTML-Ausschnitt: %s",
                    html[:500].replace("\n", " "),
                )
                return []

            base_url = br.geturl() or ""
            records: list[CompanyRecord] = []
            for i, row in enumerate(rows[: max(0, max_results)]):
                status_lit = _status_to_literal(row.get("status_raw", ""))
                quelle = f"{base_url}#hr_row={i}"
                records.append(
                    CompanyRecord(
                        firmenname=row["firmenname"],
                        register_nr=row["register_nr"],
                        rechtsform=row["rechtsform"],
                        sitz=row["sitz"],
                        registergericht=row["registergericht"],
                        status=status_lit,
                        letzte_eintragung_datum=None,
                        quelle_url=quelle,
                        abfrage_timestamp=ts,
                        geschaeftsfuehrer=None,
                        unternehmensgegenstand=None,
                        stammkapital_eur=None,
                    )
                )
            return records
        except Exception:
            logger.exception(
                "Handelsregister search_companies — abgebrochen (graceful)"
            )
            return []

    def _si_link_id(self, row_index: int) -> Optional[str]:
        if not self._last_search_html:
            return None
        soup = BeautifulSoup(self._last_search_html, "html.parser")
        tr = soup.find("tr", {"data-ri": str(row_index)})
        if not tr:
            return None
        for a in tr.find_all(
            "a", class_=lambda c: bool(c) and "ui-commandlink" in str(c)
        ):
            sp = a.find("span", class_=lambda c: bool(c) and "underlinedText" in str(c))
            if sp and sp.get_text(strip=True) == "SI":
                return a.get("id")
        return None

    def _post_si_submit(self, br: mechanize.Browser, row_index: int) -> Optional[str]:
        """Versucht strukturierten Registerinhalt (SI) per JSF-POST — optional, oft Download/Serverfehler."""
        if not self._last_search_html:
            return None
        si_id = self._si_link_id(row_index)
        if not si_id:
            return None
        soup = BeautifulSoup(self._last_search_html, "html.parser")
        form_el = soup.find("form", {"name": "ergebnissForm"})
        if not form_el:
            return None
        fields: dict[str, str] = {}
        for inp in form_el.find_all("input"):
            name = inp.get("name")
            if not name:
                continue
            if (inp.get("type") or "text") == "checkbox":
                continue
            fields[name] = inp.get("value") or ""
        fields[si_id] = si_id
        action = form_el.get("action") or ""
        post_url = urljoin(br.geturl(), action)
        try:
            self._throttle()
            data = urlencode(fields).encode("utf-8")
            r = br.open(post_url, data=data)
            if r.code != 200:
                return None
            body = r.read()
            ctype = r.info().get_content_type() if r.info() else ""
            if "pdf" in ctype:
                logger.debug("SI-Antwort PDF — kein HTML-Parse.")
                return None
            return body.decode("utf-8", errors="replace")
        except Exception:
            logger.debug("SI-POST fehlgeschlagen", exc_info=True)
            return None

    def get_company_details(self, detail_url: str) -> Optional[dict[str, Any]]:
        """
        Liest Detailinformationen. Unterstützt:

        - Volle HTTP(S)-URL: GET und Parse nach Kennzeichnern (Geschäftsführer, …).
        - Fragment ``#hr_row=N`` zur Session der letzten ``search_companies``-Antwort optional SI-POST.

        Gibt ``None`` nur bei nicht erreichbarer URL/ganzem Fehler; sonst Dict (Felder können ``None`` sein).
        """
        raw = (detail_url or "").strip()
        if not raw:
            return None

        parsed = urlparse(raw)
        fragment = parsed.fragment or ""
        qflat: dict[str, list[str]] = {}
        if fragment:
            qflat = parse_qs(fragment)

        br = self._browser
        base_for_get = raw.split("#")[0].strip()
        html_to_parse: Optional[str] = None

        try:
            if base_for_get.startswith("http") and "#" not in raw:
                self._throttle()
                r = mechanize.Browser()
                r.set_handle_robots(False)
                r.addheaders = br.addheaders if br else [("User-Agent", USER_AGENT)]
                resp = r.open(base_for_get, timeout=60)
                if resp.code != 200:
                    logger.warning(
                        "get_company_details GET HTTP %s für %s",
                        resp.code,
                        base_for_get[:120],
                    )
                    return None
                html_to_parse = resp.read().decode("utf-8", errors="replace")
            elif qflat.get("hr_row") and br:
                idx_str = (qflat.get("hr_row") or ["0"])[0]
                try:
                    idx = int(idx_str)
                except ValueError:
                    idx = 0
                html_to_parse = self._post_si_submit(br, idx)

            if html_to_parse:
                parsed_dict = parse_structured_register_html(html_to_parse)
                if any(v is not None for v in parsed_dict.values()):
                    return parsed_dict
                if (
                    "Fehler bei der Verarbeitung" in html_to_parse
                    or "error-message-text" in html_to_parse
                ):
                    logger.debug(
                        "Strukturierte Ansicht meldet Portal-Fehler — nur Platzhalter-Daten."
                    )

            # Fallback: keine strukturierten Felder
            out = {
                "geschaeftsfuehrer": None,
                "unternehmensgegenstand": None,
                "stammkapital_eur": None,
            }
            return out
        except Exception:
            logger.exception("get_company_details — Fehler bei %s", raw[:200])
            return None
