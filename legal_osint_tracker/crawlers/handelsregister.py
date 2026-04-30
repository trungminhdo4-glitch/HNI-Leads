from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from bs4 import BeautifulSoup


@dataclass(frozen=True)
class HandelsregisterCompanyDetails:
    register_nr: str
    registergericht: str
    geschaeftsfuehrer: Optional[str]


class HandelsregisterCrawler:
    """
    Leichtgewichtige HR-Detailparser-Fassade.
    """

    _GF_PATTERNS: tuple[re.Pattern[str], ...] = (
        re.compile(
            r"(?:Gesch[aä]ftsführer|Geschaeftsfuehrer|Vertretungsberechtigung)\s*[:\-]?\s*(.+?)(?:\n|$)",
            flags=re.IGNORECASE,
        ),
        re.compile(
            r"(?:Herr|Frau|Dr\.)\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-\s\.]+",
            flags=re.IGNORECASE,
        ),
    )

    def search_by_name(self, company_name: str) -> list[dict[str, str]]:
        """
        Placeholder: Für Live-HR-Suche wird ein browsergestützter Flow benötigt.
        """
        _ = company_name
        return []

    def get_company_details(
        self, register_nr: str, registergericht: str, detail_html: str
    ) -> HandelsregisterCompanyDetails:
        return HandelsregisterCompanyDetails(
            register_nr=register_nr,
            registergericht=registergericht,
            geschaeftsfuehrer=self.extract_geschaeftsfuehrer(detail_html),
        )

    def extract_geschaeftsfuehrer(self, detail_html: str) -> Optional[str]:
        soup = BeautifulSoup(detail_html or "", "html.parser")
        text = soup.get_text("\n", strip=True)
        if not text:
            return None

        for pattern in self._GF_PATTERNS:
            match = pattern.search(text)
            if not match:
                continue
            candidate = match.group(1) if match.lastindex else match.group(0)
            names = self._normalize_names(candidate)
            if names:
                return ", ".join(names)

        return None

    @staticmethod
    def _normalize_names(raw: str) -> list[str]:
        tokens = re.split(r"[;\n]| und ", raw)
        out: list[str] = []
        for token in tokens:
            cleaned = re.sub(r"\s+", " ", token).strip(" ,.-")
            if len(cleaned) < 4:
                continue
            if cleaned.lower().startswith(("vertretungsberechtigung", "geschäftsführer", "geschaeftsfuehrer")):
                continue
            if not re.search(
                r"^(?:(?:Herr|Frau|Dr\.)\s+)?[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]+(?:\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]+)+$",
                cleaned,
            ):
                continue
            out.append(cleaned)
        seen: set[str] = set()
        unique: list[str] = []
        for name in out:
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            unique.append(name[:120])
        return unique
