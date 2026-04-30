"""
Insolvenzbekanntmachungen (alt.insolvenzbekanntmachungen.de) via PyPI-Paket ``InsolvencyAnnouncementsGer``.

Hinweis: Das Paket nutzt fest verdrahtete HTML-Selektoren; bei Portal-Umbauten kann ``insol_proc_scr``
fehlschlagen — dann leere Liste und WARNING, kein Raise nach außen.
"""

from __future__ import annotations

import logging
import re
import warnings
from datetime import date, datetime, timedelta
from typing import Any, Callable, List, Optional, Tuple

import pandas as pd
import requests

from legal_osint_tracker.models.entities import InsolvenzLead

logger = logging.getLogger(__name__)


def _get_insolvenz_lib() -> Tuple[Callable[..., Any], Callable[..., Any]]:
    """
    Lädt ``insol_proc_scr`` / ``insol_proc_scrpar`` erst bei Bedarf
    (Tests können die Funktion patchen, ohne die echte lib zu installieren).
    """
    try:
        from InsolvencyAnnouncementsGer import insol_proc_scr, insol_proc_scrpar
    except ImportError as e:
        raise ImportError(
            "InsolvencyAnnouncementsGer not installed. "
            "Run: pip install InsolvencyAnnouncementsGer"
        ) from e
    return insol_proc_scr, insol_proc_scrpar


def _invoke_insol_proc_scr(**kwargs: object):
    """Ruft ``insol_proc_scr`` auf; bei SSL-Problemen einmal mit ``verify=False`` wiederholen."""
    import urllib3

    orig_get = requests.get

    def try_call() -> object:
        insol_proc_scr, _ = _get_insolvenz_lib()
        return insol_proc_scr(**kwargs)

    try:
        return try_call()
    except requests.exceptions.SSLError as e:
        logger.warning("insol_proc_scr SSL-Fehler, Wiederholung ohne Zertifikatsprüfung: %s", e)

        def loose_get(*args, **kw):  # type: ignore[no-untyped-def]
            kw = dict(kw)
            kw["verify"] = False
            return orig_get(*args, **kw)

        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        requests.get = loose_get  # type: ignore[method-assign]
        try:
            return try_call()
        finally:
            requests.get = orig_get  # type: ignore[method-assign]
    except Exception as e:
        logger.warning("insol_proc_scr fehlgeschlagen (%s)", e)
        return None


def _parse_datum(raw: object) -> Optional[date]:
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return None
    s = str(raw).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    try:
        return pd.Timestamp(s).date()
    except Exception:
        return None


def _compose_register_nr(row: pd.Series) -> Optional[str]:
    rt = row["register_type"] if "register_type" in row.index else row.get("registry")
    rn = row.get("register_number")
    if rt is None or (isinstance(rt, float) and pd.isna(rt)):
        rt = None
    else:
        rt = str(rt).strip()
    if rn is None or (isinstance(rn, float) and pd.isna(rn)):
        rn = None
    else:
        rn = str(rn).strip()
    if rt and rn:
        return f"{rt} {rn}".strip()
    if rn:
        return rn
    return None


_VERWALTER_RE = re.compile(
    r"Insolvenzverwalter\s*[:\n]\s*(.+?)(?:\n\n|\n[A-ZÄÖÜa-zäöüß]{3,}\s*:|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)
_TEL_MAIL_RE = re.compile(
    r"(?:Tel(?:efon)?|Telefonnummer)\s*[:\s]*([+\d\s\-/()]{6,40})",
    flags=re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")


def _verwalter_aus_text(text: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if not text or not str(text).strip():
        return None, None
    t = str(text)
    kontakt_bits: list[str] = []
    em = _EMAIL_RE.search(t)
    if em:
        kontakt_bits.append(em.group(0))
    tm = _TEL_MAIL_RE.search(t)
    if tm:
        kontakt_bits.append(tm.group(1).strip())
    kontakt = "; ".join(dict.fromkeys(kontakt_bits)) if kontakt_bits else None

    m = _VERWALTER_RE.search(t)
    name = None
    if m:
        name = re.sub(r"\s+", " ", m.group(1).strip())[:500]
        if len(name) < 2:
            name = None
    return name, kontakt


def _row_to_lead(row: pd.Series) -> Optional[InsolvenzLead]:
    name_deb = row.get("name_debtor")
    firmenname = (
        str(name_deb).strip()
        if name_deb is not None and not (isinstance(name_deb, float) and pd.isna(name_deb))
        else ""
    )
    if not firmenname:
        firmenname = "Unbekannt"

    ins_court = row.get("insolvency_court")
    insolvenzgericht = (
        str(ins_court).strip()
        if ins_court is not None and not (isinstance(ins_court, float) and pd.isna(ins_court))
        else ""
    )

    subj = row.get("subject")
    verfahren = (
        str(subj).strip()
        if subj is not None and not (isinstance(subj, float) and pd.isna(subj))
        else ""
    )
    if not verfahren:
        verfahren = "Insolvenzverfahren"

    d_raw = row.get("date")
    datum = _parse_datum(d_raw)
    if datum is None:
        datum = date.today()

    url_val = row.get("url")
    quelle = str(url_val).strip() if url_val is not None and not pd.isna(url_val) else ""

    reg_c = row.get("registration_court")
    registergericht = (
        str(reg_c).strip()
        if reg_c is not None and not (isinstance(reg_c, float) and pd.isna(reg_c))
        else None
    )
    if registergericht == "":
        registergericht = None

    register_nr = _compose_register_nr(row)

    st = row.get("scraped_text")
    text = str(st) if st is not None and not (isinstance(st, float) and pd.isna(st)) else None
    iv, ivk = _verwalter_aus_text(text)

    return InsolvenzLead(
        firmenname=firmenname,
        register_nr=register_nr,
        registergericht=registergericht,
        insolvenzgericht=insolvenzgericht or "unbekannt",
        verfahrensart=verfahren,
        datum=datum,
        insolvenzverwalter=iv,
        insolvenzverwalter_kontakt=ivk,
        quelle_url=quelle or "https://insolvenzbekanntmachungen.de/",
    )


class InsolvenzClient:
    def get_recent_berlin(
        self,
        days_back: int = 14,
        register_types: Optional[List[str]] = None,
    ) -> List[InsolvenzLead]:
        """
        Scrapt insolvenzbekanntmachungen.de für Berlin über ``insol_proc_scr`` / ``insol_proc_scrpar``.

        Bei Fehler oder leerem Ergebnis: leere Liste (kein Exception-Raise).
        """
        reg_types = register_types if register_types is not None else ["HRA", "HRB"]
        date_from = (date.today() - timedelta(days=days_back)).strftime("%d.%m.%Y")

        frames: list[pd.DataFrame] = []
        for reg in reg_types:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", category=UserWarning)
                    df_part = _invoke_insol_proc_scr(
                        reg=[reg],
                        state="Berlin",
                        date_from=date_from,
                        date_to="",
                        search_type="unlimited",
                        scrape_html=True,
                    )
            except Exception:
                logger.exception("insol_proc_scr Ausnahme für Register %s", reg)
                continue

            if df_part is None:
                continue
            if isinstance(df_part, pd.DataFrame) and not df_part.empty:
                frames.append(df_part)

        if not frames:
            logger.warning(
                "Insolvenz: kein DataFrame oder leer (Berlin, Register %s, ab %s).",
                reg_types,
                date_from,
            )
            return []

        combined = pd.concat(frames, ignore_index=True)
        if combined.empty:
            logger.warning("Insolvenz: kombinierter DataFrame leer.")
            return []

        parsed: Optional[pd.DataFrame] = None
        try:
            _, insol_proc_scrpar = _get_insolvenz_lib()
            parsed = insol_proc_scrpar(combined)
        except Exception:
            logger.exception(
                "insol_proc_scrpar fehlgeschlagen — Rohdaten-Spalten: %s",
                combined.columns.tolist(),
            )
            return []

        if parsed is None or parsed.empty:
            logger.warning("Insolvenz: Parser liefert leeres Ergebnis.")
            return []

        out: list[InsolvenzLead] = []
        for _, row in parsed.iterrows():
            try:
                lead = _row_to_lead(row)
                if lead:
                    out.append(lead)
            except Exception:
                logger.debug("Zeile übersprungen", exc_info=True)
                continue

        return out
