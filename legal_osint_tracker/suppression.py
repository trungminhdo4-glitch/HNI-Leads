"""Do-Not-Contact-/Suppression-Guard fuer alle Outreach-Exporte.

DSGVO Art. 21: Personen/Firmen, die der Verarbeitung widersprochen haben,
duerfen nie wieder in einem Export (Google Sheets, OLF) auftauchen.

Die Liste liegt in ``data/suppression_list.json`` (gitignored via ``data/``,
wird lokal vom Owner gepflegt) im Format::

    {
      "entries": [
        {
          "name": "Max Beispiel",
          "company": "Beispiel GmbH",
          "register_nr": "HRB 12345 B",
          "email": "max@beispiel.de",
          "phone": "+49 30 1234567",
          "reason": "Widerspruch 2026-06-01",
          "added_at": "2026-06-01"
        }
      ]
    }

Jedes Feld eines Eintrags ist optional; JEDES gesetzte Feld blockt eigenstaendig
(eine gesperrte E-Mail blockt auch dann, wenn der Name nicht uebereinstimmt).

Fail-Policy: fehlende Datei => leere Liste (kein Widerspruch erfasst).
Kaputte/unlesbare Datei => ``SuppressionLoadError`` (fail-closed: lieber kein
Export als ein Export an Widersprechende).
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

from legal_osint_tracker.models.hni_profile import HNIProfile

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SUPPRESSION_PATH = _REPO_ROOT / "data" / "suppression_list.json"

_WHITESPACE_RE = re.compile(r"\s+")
_NON_DIGIT_RE = re.compile(r"\D+")
# Telefonnummern werden als Suffix verglichen; unterhalb dieser Stellenzahl
# waere ein Suffix-Match zu unscharf.
_PHONE_MIN_MATCH_DIGITS = 7
# Projekt ist Berlin/DE-fokussiert: +49/0049 und nationale 0 werden auf die
# "significant number" reduziert, damit +49301234567 == 0301234567 matcht.
_DE_COUNTRY_CODE = "49"
_INTL_CALL_PREFIX = "00"
_NATIONAL_TRUNK_PREFIX = "0"
# Laendervorwahl nur strippen, wenn danach noch eine volle Rufnummer uebrig bleibt
_MIN_DIGITS_AFTER_COUNTRY_CODE = 8


class SuppressionLoadError(RuntimeError):
    """Suppression-Liste existiert, ist aber nicht lesbar/parsebar (fail-closed)."""


def _norm_text(value: Optional[str]) -> str:
    if not value:
        return ""
    return _WHITESPACE_RE.sub(" ", str(value)).strip().casefold()


def _norm_phone(value: Optional[str]) -> str:
    if not value:
        return ""
    digits = _NON_DIGIT_RE.sub("", str(value))
    if digits.startswith(_INTL_CALL_PREFIX):
        digits = digits[len(_INTL_CALL_PREFIX):]
    if (
        digits.startswith(_DE_COUNTRY_CODE)
        and len(digits) >= len(_DE_COUNTRY_CODE) + _MIN_DIGITS_AFTER_COUNTRY_CODE
    ):
        return digits[len(_DE_COUNTRY_CODE):]
    if digits.startswith(_NATIONAL_TRUNK_PREFIX) and len(digits) > len(_NATIONAL_TRUNK_PREFIX):
        return digits[len(_NATIONAL_TRUNK_PREFIX):]
    return digits


def _phones_match(a: str, b: str) -> bool:
    """Suffix-Vergleich normalisierter Nummern (laenderpraefix-tolerant)."""
    if len(a) < _PHONE_MIN_MATCH_DIGITS or len(b) < _PHONE_MIN_MATCH_DIGITS:
        return a == b and a != ""
    return a.endswith(b) or b.endswith(a)


class SuppressionList:
    """In-Memory-Sicht auf die Do-Not-Contact-Liste; Matching nur auf normalisierten Feldern."""

    def __init__(self, entries: Sequence[dict[str, Any]]):
        self._names: set[str] = set()
        self._companies: set[str] = set()
        self._register_nrs: set[str] = set()
        self._emails: set[str] = set()
        self._phones: list[str] = []
        for entry in entries:
            name = _norm_text(entry.get("name"))
            company = _norm_text(entry.get("company"))
            register_nr = _norm_text(entry.get("register_nr"))
            email = _norm_text(entry.get("email"))
            phone = _norm_phone(entry.get("phone"))
            if name:
                self._names.add(name)
            if company:
                self._companies.add(company)
            if register_nr:
                self._register_nrs.add(register_nr)
            if email:
                self._emails.add(email)
            if phone:
                self._phones.append(phone)

    def __len__(self) -> int:
        return (
            len(self._names)
            + len(self._companies)
            + len(self._register_nrs)
            + len(self._emails)
            + len(self._phones)
        )

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "SuppressionList":
        """Laedt die Liste; fehlende Datei = leer, kaputte Datei = SuppressionLoadError."""
        source = Path(path) if path is not None else DEFAULT_SUPPRESSION_PATH
        if not source.exists():
            return cls([])
        try:
            with open(source, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            raise SuppressionLoadError(
                f"Suppression-Liste unlesbar ({source.name}): {type(exc).__name__}"
            ) from exc
        entries = raw.get("entries", []) if isinstance(raw, dict) else []
        if not isinstance(entries, list):
            raise SuppressionLoadError(
                f"Suppression-Liste hat kein 'entries'-Array ({source.name})"
            )
        return cls([e for e in entries if isinstance(e, dict)])

    def is_suppressed(
        self,
        *,
        name: Optional[str] = None,
        company: Optional[str] = None,
        register_nr: Optional[str] = None,
        email: Optional[str] = None,
        phone: Optional[str] = None,
    ) -> bool:
        if _norm_text(name) and _norm_text(name) in self._names:
            return True
        if _norm_text(company) and _norm_text(company) in self._companies:
            return True
        if _norm_text(register_nr) and _norm_text(register_nr) in self._register_nrs:
            return True
        if _norm_text(email) and _norm_text(email) in self._emails:
            return True
        candidate_phone = _norm_phone(phone)
        if candidate_phone:
            return any(_phones_match(candidate_phone, p) for p in self._phones)
        return False

    def is_suppressed_profile(self, profile: HNIProfile) -> bool:
        if self.is_suppressed(
            name=profile.name,
            company=profile.company_affiliation,
            register_nr=profile.register_nr,
            email=profile.kontakt_email,
            phone=profile.kontakt_telefon,
        ):
            return True
        # Juristische Person: der Firmenname steht in ``name``, nicht in
        # ``company_affiliation`` (das ist die Firma einer natuerlichen Person).
        # Ohne diese Pruefung wuerde ein {"company": "X GmbH"}-Eintrag ein
        # Firmen-Profil nie blocken (DSGVO Art. 21 Bypass). Spiegelt die
        # Robustheit von is_suppressed_row (firmenname gegen Company-Liste).
        if profile.entity_type == "juristische_person" and self.is_suppressed(
            company=profile.name
        ):
            return True
        return False

    def is_suppressed_row(self, row: dict[str, Any]) -> bool:
        """Prueft eine buyer_leads-/Kuzu-Sheet-Row (Keys: firmenname, geschaeftsfuehrer, ...)."""
        return self.is_suppressed(
            name=row.get("geschaeftsfuehrer"),
            company=row.get("firmenname"),
            register_nr=row.get("register_nr"),
            email=row.get("email"),
            phone=row.get("telefon"),
        ) or self.is_suppressed(name=row.get("firmenname"))

    def filter_profiles(
        self, profiles: Iterable[HNIProfile]
    ) -> tuple[list[HNIProfile], int]:
        """Returns (erlaubte Profile, Anzahl unterdrueckt). Loggt nur Zaehler, nie PII."""
        kept: list[HNIProfile] = []
        suppressed = 0
        for p in profiles:
            if self.is_suppressed_profile(p):
                suppressed += 1
            else:
                kept.append(p)
        if suppressed:
            logger.warning(
                "Do-Not-Contact: %d Profil(e) vom Export ausgeschlossen.", suppressed
            )
        return kept, suppressed
