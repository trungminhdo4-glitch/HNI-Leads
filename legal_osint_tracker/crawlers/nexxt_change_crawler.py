from __future__ import annotations

import hashlib
import re
from datetime import date
from urllib.parse import quote, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup

from legal_osint_tracker.crawlers.base_scraper import BaseScraper
from legal_osint_tracker.crawlers.bundesanzeiger import parse_german_number
from legal_osint_tracker.models.entities import MAListingRecord

# NUTS-Code: Berlin > Berlin > Berlin (Verkaufsangebot-/Kaufgesuche-Suche)
BERLIN_AD_NUTS = "[3,12,13]"


class NexxtChangeCrawler(BaseScraper):
    """
    nexxt-change (BMWK): SSR-Formularseiten mit Ergebnisliste unter
    ``ol.inserate-liste`` / ``.inserate-liste-wrapper``.

    Verkaufsangebote liegen auf der *Formular*-URL (nicht nur ``/DE/.../inhalt``),
    sonst liefert die Seite nur die Maske ohne Treffer.
    """

    VERKAUF_LISTING_URL = (
        "https://www.nexxt-change.org/SiteGlobals/Forms/"
        "Verkaufsangebot_Suche/Verkaufsangebotssuche_Formular.html"
    )
    KAUFGESUCH_LISTING_URL = (
        "https://www.nexxt-change.org/SiteGlobals/Forms/"
        "Kaufgesuch_Suche/Kaufgesuche_Formular.html"
    )

    def __init__(
        self,
        *,
        delay_seconds: float = 3.0,
        max_retries: int = 3,
        timeout_seconds: int = 35,
        filter_berlin: bool = True,
    ) -> None:
        super().__init__(delay_seconds=delay_seconds, max_retries=max_retries, timeout_seconds=timeout_seconds)
        self.filter_berlin = filter_berlin

    @staticmethod
    def _with_ad_nuts(url: str, nuts: str | None) -> str:
        if not nuts:
            return url
        parsed = urlparse(url)
        q = f"ad_nuts={quote(nuts, safe='')}"
        sep = "&" if parsed.query else "?"
        new_query = f"{parsed.query}{sep}{q}" if parsed.query else q
        return urlunparse(parsed._replace(query=new_query))

    @staticmethod
    def _strip_publication_dates(text: str) -> str:
        """Entfernt Veröffentlichungsdaten, damit sie nicht als Preis geparst werden."""
        s = text or ""
        s = re.sub(
            r"\b\d{1,2}[.\-/]\d{1,2}[.\-/]\d{2,4}\b",
            " ",
            s,
            flags=re.IGNORECASE,
        )
        # Zusammengeklebtes Datum DDMMYYYY (z. B. 24042026) — typisch wenn Layout bricht
        s = re.sub(
            r"(?<!\d)(?<!\d\.)(\d{2})(\d{2})(\d{4})(?!\d)",
            lambda m: " "
            if 1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 12
            else m.group(0),
            s,
        )
        return s

    @staticmethod
    def _parse_price_range_mio_tsd(text: str) -> tuple[float | None, float | None]:
        """
        Freitext-Preise: „5 Mio. – 200 Mio. EUR“, „50 Tsd.“, Verhandlungsbasis → None.
        """
        t = re.sub(r"\s+", " ", (text or "").strip())
        if re.search(r"(?i)verhandlungsbasis|auf\s*anfrage|ohne\s*preisangabe", t):
            return None, None
        m_mio_dash_mio = re.search(
            r"(\d+(?:[.,]\d+)?)\s*(?:Mio\.?|Mn|million|millionen)\s*[-–—-]\s*(\d+(?:[.,]\d+)?)\s*(?:Mio\.?|Mn|million|millionen)",
            t,
            re.IGNORECASE,
        )
        if m_mio_dash_mio:
            a = float(m_mio_dash_mio.group(1).replace(",", ".")) * 1_000_000
            b = float(m_mio_dash_mio.group(2).replace(",", ".")) * 1_000_000
            return (min(a, b), max(a, b))
        m_dash = re.search(
            r"(\d+(?:[.,]\d+)?)\s*[-–—]\s*(\d+(?:[.,]\d+)?)\s*(?:Mio|Mn|million|millionen)\b",
            t,
            re.IGNORECASE,
        )
        if m_dash:
            a = float(m_dash.group(1).replace(",", ".")) * 1_000_000
            b = float(m_dash.group(2).replace(",", ".")) * 1_000_000
            return (min(a, b), max(a, b))
        m_range = re.search(
            r"(\d+(?:[.,]\d+)?)\s*(?:Mio|Mn|million|millionen)\b[^0-9]{0,8}(\d+(?:[.,]\d+)?)\s*(?:Mio|Mn|million|millionen)",
            t,
            re.IGNORECASE,
        )
        if m_range:
            a = float(m_range.group(1).replace(",", ".")) * 1_000_000
            b = float(m_range.group(2).replace(",", ".")) * 1_000_000
            return (min(a, b), max(a, b))
        m_single_mio = re.search(
            r"(\d+(?:[.,]\d+)?)\s*(?:Mio|Mn|million|millionen)(?:\s*EUR)?",
            t,
            re.IGNORECASE,
        )
        if m_single_mio:
            v = float(m_single_mio.group(1).replace(",", ".")) * 1_000_000
            return v, v
        m_tsd = re.search(
            r"(\d+(?:[.,]\d+)?)\s*(?:Tsd\.|Tsd\b|tausend\b)",
            t,
            re.IGNORECASE,
        )
        if m_tsd:
            v = float(m_tsd.group(1).replace(",", ".")) * 1_000
            if v >= 1000:
                return v, v
        return None, None

    @classmethod
    def _listing_price_range(cls, block_txt: str) -> tuple[float | None, float | None]:
        """
        Kaufpreis aus Listing-Fließtext; Veröffentlichungsdatum bleibt außen vor.
        Nur plausible Euro-Beträge (untere Schwelle vermeidet reine Ordnungszahlen wie „5“).
        """
        cleaned = cls._strip_publication_dates(block_txt or "")
        mio = cls._parse_price_range_mio_tsd(cleaned)
        if mio[0] is not None or mio[1] is not None:
            return mio
        # Nur im Preis-Kontext suchen (nach „Preis“, vor „EUR“)
        m_preis = re.search(r"Preis\s*([^E]{0,200}?)\s*EUR", cleaned, flags=re.IGNORECASE | re.DOTALL)
        window = m_preis.group(1) if m_preis else cleaned
        vals = re.findall(r"-?\d[\d.\s]*,?\d*", window)
        nums: list[float] = []
        for v in vals:
            raw = v.replace(" ", "").strip()
            if re.fullmatch(r"\d{8}", raw):
                continue
            if len(raw) <= 2 and raw.isdigit():
                continue
            n = parse_german_number(v)
            if n is None:
                continue
            if n < 1000:
                continue
            nums.append(n)
        if not nums:
            return None, None
        if len(nums) == 1:
            return nums[0], nums[0]
        return min(nums), max(nums)

    def _parse_listing_page(self, html: str, base_url: str, listing_typ: str) -> list[MAListingRecord]:
        soup = BeautifulSoup(html, "html.parser")
        out: list[MAListingRecord] = []
        items = soup.select("ol.inserate-liste li.inserat-list-item")
        if not items:
            items = soup.select(".inserate-liste-wrapper li.inserat-list-item")
        for li in items:
            a = li.select_one("h3.card-title a[href], h3 a[href]")
            if not a:
                a = li.select_one("a[href*='detailseite_jsp']")
            if not a:
                continue
            href = (a.get("href") or "").strip()
            if not href:
                continue
            title = a.get_text(" ", strip=True)[:300] or "nexxt-change Listing"
            block_txt = li.get_text(" ", strip=True)
            if self.filter_berlin and "berlin" not in block_txt.lower():
                continue
            branche_el = li.select_one("p.card-topline--secondary")
            branche = branche_el.get_text(" ", strip=True)[:200] if branche_el else ""
            kmin, kmax = self._listing_price_range(block_txt)
            out.append(
                MAListingRecord(
                    titel=title,
                    branche=branche,
                    standort="Berlin" if "berlin" in block_txt.lower() else "Berlin/Brandenburg",
                    kaufpreis_min=kmin,
                    kaufpreis_max=kmax,
                    umsatz=None,
                    mitarbeiter=None,
                    listing_typ=listing_typ,
                    quelle_url=urljoin(base_url, href),
                    erfasst_am=date.today(),
                )
            )
        return out

    def _crawl_listing(self, base_url: str, listing_typ: str) -> list[MAListingRecord]:
        url = self._with_ad_nuts(base_url, BERLIN_AD_NUTS if self.filter_berlin else None)
        html = self.get(url)
        return self._parse_listing_page(html, url, listing_typ)

    def crawl_verkaufsangebote(self) -> list[MAListingRecord]:
        return self._crawl_listing(self.VERKAUF_LISTING_URL, "Verkauf")

    def crawl_kaufgesuche(self) -> list[MAListingRecord]:
        return self._crawl_listing(self.KAUFGESUCH_LISTING_URL, "Nachfolge")

    def crawl(self) -> list[MAListingRecord]:
        out: list[MAListingRecord] = []
        seen: set[str] = set()
        for rec in self.crawl_verkaufsangebote() + self.crawl_kaufgesuche():
            if rec.quelle_url in seen:
                continue
            seen.add(rec.quelle_url)
            out.append(rec)
        return out


def listing_id(rec: MAListingRecord) -> str:
    raw = f"{rec.titel}|{rec.quelle_url}|{rec.erfasst_am.isoformat()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
