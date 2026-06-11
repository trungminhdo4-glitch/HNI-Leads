"""
Whois Lookup Crawler — Domain-Inhaber-Daten via python-whois.
Extrahiert admin_email, admin_name, admin_phone aus Whois-Eintraegen.
DSGVO-bedingt sind .de-Domains groesstenteils leer, aber .com/.org/.net haben oft Daten.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import whois

from legal_osint_tracker.sources.http_retry import with_retry

logger = logging.getLogger(__name__)

_TIMEOUT_SEC = 20
_DELAY_SEC = 2.0
_DB_PATH = Path(__file__).resolve().parent.parent.parent / "buyer_leads.db"


class WhoisResult:
    __slots__ = (
        "domain",
        "registrar",
        "admin_name",
        "admin_phone",
        "admin_email",
        "admin_org",
        "creation_date",
        "expiration_date",
        "found_at",
        "error",
    )

    def __init__(self, domain: str) -> None:
        self.domain = domain
        self.registrar: str = ""
        self.admin_name: str = ""
        self.admin_phone: str = ""
        self.admin_email: str = ""
        self.admin_org: str = ""
        self.creation_date: str = ""
        self.expiration_date: str = ""
        self.found_at: str = datetime.now(timezone.utc).isoformat()
        self.error: str = ""


def extract_domain(website: str) -> str:
    """Extrahiert die Domain aus einer Website-URL."""
    url = (website or "").strip()
    if not url:
        return ""
    if not url.startswith("http"):
        url = "https://" + url
    try:
        parsed = urlparse(url)
        domain = parsed.netloc or parsed.hostname or ""
        # Remove www. prefix
        if domain.startswith("www."):
            domain = domain[4:]
        return domain.lower()
    except Exception:
        return ""


@with_retry(max_attempts=2, base_delay_s=2.0, max_delay_s=15.0)
def lookup_whois(domain: str) -> WhoisResult:
    """Whois-Abfrage fuer eine Domain. Gibt WhoisResult zurueck."""
    result = WhoisResult(domain)
    if not domain or "." not in domain:
        result.error = "Invalid domain"
        return result

    try:
        w = whois.whois(domain)
    except Exception as exc:
        result.error = str(exc)[:200]
        logger.debug("Whois failed for %s: %s", domain, exc)
        return result

    # Registrar
    result.registrar = str(w.registrar or "")[:100]

    # Admin contact - check nested and flat fields
    # For .com/.org: admin data is nested in w.admin, w.registrant, w.tech
    # For .de: all data is at top level (but GDPR-redacted)
    result.admin_name = _first_str(
        getattr(w, "name", None),
        getattr(w, "registrant_name", None),
        getattr(w, "admin_name", None),
    )
    result.admin_org = _first_str(
        getattr(w, "org", None),
        getattr(w, "organization", None),
        getattr(w, "registrant_organization", None),
    )
    result.admin_phone = _first_str(
        getattr(w, "phone", None),
        getattr(w, "registrant_phone", None),
        getattr(w, "admin_phone", None),
    )

    # Emails
    emails = getattr(w, "emails", None)
    if emails:
        if isinstance(emails, list):
            result.admin_email = str(emails[0])[:120] if emails else ""
        elif isinstance(emails, str):
            result.admin_email = emails[:120]

    # Dates
    try:
        cd = getattr(w, "creation_date", None)
        if cd:
            if isinstance(cd, list):
                cd = cd[0]
            if hasattr(cd, "isoformat"):
                result.creation_date = cd.isoformat()
            else:
                result.creation_date = str(cd)[:30]
    except Exception:
        pass

    try:
        ed = getattr(w, "expiration_date", None)
        if ed:
            if isinstance(ed, list):
                ed = ed[0]
            if hasattr(ed, "isoformat"):
                result.expiration_date = ed.isoformat()
            else:
                result.expiration_date = str(ed)[:30]
    except Exception:
        pass

    return result


def _first_str(*values) -> str:
    """Ersten nicht-leeren String zurueckgeben."""
    for v in values:
        if v:
            s = str(v).strip()
            if s and s.lower() not in ("none", "redacted for privacy", "redacted"):
                return s[:200]
    return ""


def ensure_whois_columns(db_path: Path | None = None) -> None:
    """Stellt sicher dass die Whois-Spalten in buyer_leads existieren."""
    path = db_path or _DB_PATH
    with sqlite3.connect(str(path)) as conn:
        existing = {
            r[1] for r in conn.execute("PRAGMA table_info(buyer_leads)").fetchall()
        }
        for col, col_type in [
            ("whois_admin_email", "TEXT"),
            ("whois_admin_phone", "TEXT"),
            ("whois_admin_name", "TEXT"),
            ("whois_admin_org", "TEXT"),
            ("whois_domain", "TEXT"),
            ("whois_registrar", "TEXT"),
            ("whois_creation_date", "TEXT"),
        ]:
            if col not in existing:
                conn.execute(f"ALTER TABLE buyer_leads ADD COLUMN {col} {col_type}")
        conn.commit()
    logger.info("Whois-Spalten in buyer_leads sichergestellt.")


def backfill_whois(db_path: Path | None = None, dry_run: bool = False) -> dict:
    """
    Fuehrt Whois-Abfrage fuer ALLE Leads mit website durch.
    Persistiert Ergebnisse in buyer_leads.
    """
    path = db_path or _DB_PATH
    ensure_whois_columns(path)

    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row

    # Alle Leads mit Website (nur juristische Personen)
    rows = conn.execute("""
        SELECT register_nr, firmenname, website FROM buyer_leads
        WHERE website IS NOT NULL AND website != ''
        AND (is_natural_person IS NULL OR is_natural_person = 0)
        ORDER BY firmenname
    """).fetchall()
    conn.close()

    stats = {
        "total": len(rows),
        "with_email": 0,
        "with_phone": 0,
        "with_name": 0,
        "errors": 0,
    }

    logger.info("Whois-Backfill: %d Leads mit Website...", len(rows))
    for i, row in enumerate(rows):
        firmenname = row["firmenname"] or "Unbekannt"
        website = row["website"] or ""
        register_nr = row["register_nr"] or ""

        domain = extract_domain(website)
        if not domain:
            continue

        result = lookup_whois(domain)
        if result.error:
            stats["errors"] += 1

        if result.admin_email:
            stats["with_email"] += 1
        if result.admin_phone:
            stats["with_phone"] += 1
        if result.admin_name:
            stats["with_name"] += 1

        if any(
            (
                result.admin_email,
                result.admin_phone,
                result.admin_name,
                result.admin_org,
            )
        ):
            logger.info(
                "Whois [%d/%d] %s (%s): email=%s phone=%s name=%s",
                i + 1,
                len(rows),
                firmenname[:40],
                domain,
                result.admin_email[:25] if result.admin_email else "-",
                result.admin_phone[:15] if result.admin_phone else "-",
                result.admin_name[:25] if result.admin_name else "-",
            )

        if not dry_run and register_nr:
            conn = sqlite3.connect(str(path))
            conn.execute(
                """UPDATE buyer_leads SET 
                    whois_admin_email = ?, whois_admin_phone = ?, whois_admin_name = ?,
                    whois_admin_org = ?, whois_domain = ?, whois_registrar = ?,
                    whois_creation_date = ?
                WHERE register_nr = ?""",
                (
                    result.admin_email,
                    result.admin_phone,
                    result.admin_name,
                    result.admin_org,
                    result.domain,
                    result.registrar,
                    result.creation_date,
                    register_nr,
                ),
            )
            conn.commit()
            conn.close()

        time.sleep(_DELAY_SEC)

    logger.info(
        "Whois-Backfill fertig: %d leads, %d emails, %d phones, %d names, %d errors",
        stats["total"],
        stats["with_email"],
        stats["with_phone"],
        stats["with_name"],
        stats["errors"],
    )
    return stats
