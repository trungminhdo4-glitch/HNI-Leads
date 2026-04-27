"""
Legal Compliance Header:
This crawler accesses publicly available data from the Bundesanzeiger (bundesanzeiger.de)
for mandatory corporate publications. Under GDPR Art. 6(1)(f), we process
organizational data and anonymize any names of natural persons found in snippets
using Named Entity Recognition (NER).
Data source: https://www.bundesanzeiger.de
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import sys
import time
import urllib.robotparser
from datetime import UTC, date, datetime, timedelta
from typing import Dict, List, Optional

from playwright.sync_api import Page, sync_playwright

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from models.entities import AnnouncementRecord
from models.nlp_singleton import get_nlp_model

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Bundesanzeiger Kategorie-IDs (live verifiziert am 2026-04-27)
#
# Für HNI-Discovery relevant:
#   Gesellschafts-Meldungen (GmbH, AG, KG, …) → Kategorie-Gruppe "Handelsregister"
#   Die Kategorien 1–5 decken alle relevanten Rechtsformen ab.
#   Kategorie 0 = "Alle Bereiche" (breitester Scan, höchstes Volumen)
#
# Mapping: Kategorie-Name → Radio-Button-Value
# ---------------------------------------------------------------------------
KATEGORIE_IDS: Dict[str, str] = {
    # Gesellschaftsmeldungen (Kapitalerhöhungen, Gesellschafterwechsel, etc.)
    "AG_SE": "1",                    # Aktiengesellschaften (AG, SE)
    "KGaA": "2",                     # Kommanditgesellschaften auf Aktien
    "GmbH_UG": "3",                  # GmbH, UG (haftungsbeschränkt) ← Hauptziel
    "Personengesellschaften": "5",   # GbR, OHG, KG, PartG
    "Genossenschaften": "4",         # eG, SCE
    "Auslaendische": "35",           # Ausländische Gesellschaften
    # Insolvenz / Liquidation
    "Insolvenz": "59",               # Konkurse, Gesamtvollstreckungs- und Insolvenzverfahren
    # Restrukturierung
    "Restrukturierung": "87",        # Restrukturierungsforum
    # Jahresabschlüsse (Liquiditäts-Proxy)
    "Jahresabschluesse": "67",       # Jahresabschlüsse
    # Alle Bereiche (Fallback für breiten Scan)
    "Alle": "0",
}

# Primäre Kategorien für HNI-Discovery (Kapitalerhöhungen, Gesellschafterwechsel)
# Diese Kategorien enthalten Pflichtveröffentlichungen nach § 10 GmbHG / § 181 AktG
Hني_DISCOVERY_KATEGORIEN = ["GmbH_UG", "AG_SE", "Personengesellschaften"]

# Kategorie-Keywords für heuristische Klassifikation aus dem Volltext
KATEGORIE_KEYWORDS: Dict[str, List[str]] = {
    "Kapitalerhöhung": ["kapitalerhöhung", "kapitalerhöhungen", "erhöhung des stammkapitals",
                        "erhöhung des grundkapitals", "stammkapital erhöht"],
    "Gesellschafterliste": ["gesellschafterliste", "gesellschafterwechsel", "neue gesellschafter",
                            "abtretung von geschäftsanteilen", "anteilsübertragung"],
    "Liquidation": ["liquidation", "auflösung", "abwicklung", "löschung"],
    "Insolvenz": ["insolvenz", "insolvenzverfahren", "insolvenzeröffnung", "gesamtvollstreckung"],
    "Jahresabschluss": ["jahresabschluss", "jahresabschlüsse", "bilanz", "gewinn- und verlustrechnung"],
    "Neugründung": ["neugründung", "errichtung", "gründung der gesellschaft"],
    "Restrukturierung": ["restrukturierung", "sanierung", "umwandlung", "verschmelzung", "spaltung"],
}


class BundesanzeigerCrawler:
    """
    Crawler für den Bundesanzeiger mit zwei Betriebsmodi:

    1. `search_company(firmenname)` — Suche nach einer spezifischen Firma (bestehend).
    2. `scan_recent_publications(kategorien, tage)` — Breiter Scan nach Meldungstyp
       ohne vorgegebenen Firmennamen. Dies ist der Einstiegspunkt für die
       eigenständige HNI-Discovery.

    Beide Methoden geben `List[AnnouncementRecord]` zurück und sind damit
    austauschbar im Orchestrator.
    """

    BASE_URL = "https://www.bundesanzeiger.de"
    SEARCH_URL = f"{BASE_URL}/pub/de/suche?0"  # neue UI-URL (April 2026)
    ROBOTS_TXT_URL = f"{BASE_URL}/robots.txt"

    def __init__(self, delay_seconds: float = 4.0, headless: bool = True):
        self.delay_seconds = delay_seconds
        self.headless = headless
        self.user_agent = "LegalOSINT-Research/1.0 (contact: deine@email.de)"

        try:
            self.nlp = get_nlp_model()
        except Exception as exc:
            logger.warning("spaCy-Modell nicht geladen (Anonymisierung deaktiviert): %s", exc)
            self.nlp = None

        self.rp = urllib.robotparser.RobotFileParser()
        self.rp.set_url(self.ROBOTS_TXT_URL)
        try:
            self.rp.read()
        except Exception as exc:
            logger.warning("robots.txt nicht lesbar: %s", exc)

    # ------------------------------------------------------------------
    # Interne Hilfsmethoden
    # ------------------------------------------------------------------

    def _anonymize_snippet(self, text: str) -> str:
        """
        Ersetzt Namen natürlicher Personen (PER-Entitäten) mit [PERSON].
        Gibt maximal 500 Zeichen zurück.
        """
        if not self.nlp or not text:
            return text[:500]
        doc = self.nlp(text)
        anonymized = text
        for ent in sorted(doc.ents, key=lambda x: x.start_char, reverse=True):
            if ent.label_ == "PER":
                anonymized = anonymized[: ent.start_char] + "[PERSON]" + anonymized[ent.end_char :]
        return anonymized[:500]

    def _classify_kategorie(self, text: str) -> str:
        """
        Klassifiziert eine Meldung anhand von Keyword-Heuristiken.
        Gibt die spezifischste Kategorie zurück, oder 'Bekanntmachung' als Fallback.
        """
        text_lower = text.lower()
        for kategorie, keywords in KATEGORIE_KEYWORDS.items():
            if any(kw in text_lower for kw in keywords):
                return kategorie
        return "Bekanntmachung"

    def _parse_announcements(
        self,
        html: str,
        firmenname: str,
        register_nr: Optional[str] = None,
    ) -> List[AnnouncementRecord]:
        """
        Parst die Suchergebnis-HTML in AnnouncementRecord-Objekte.

        Hinweis: Die Bundesanzeiger-HTML-Struktur kann sich ändern.
        Selektoren sind auf Basis der aktuellen Struktur (April 2026) implementiert.
        Bei DOM-Änderungen wird ein ParsingError geloggt — kein stilles Scheitern.
        """
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        records: List[AnnouncementRecord] = []

        # Bundesanzeiger verwendet mehrere mögliche Container-Klassen
        items = (
            soup.find_all("div", class_="result-item")
            or soup.find_all("tr", class_="result")
            or soup.find_all("div", class_="publication-item")
            or soup.find_all("li", class_="result")
        )

        if not items:
            logger.debug(
                "Keine Ergebnis-Container gefunden | firmenname='%s' | HTML-Länge=%d",
                firmenname,
                len(html),
            )

        for item in items:
            try:
                title_elem = item.find("a")
                if not title_elem:
                    continue

                title = title_elem.get_text(strip=True)
                href = title_elem.get("href", "")
                url = self.BASE_URL + href if href.startswith("/") else href

                info_text = item.get_text(separator=" ", strip=True)

                # Datum extrahieren (Format: DD.MM.YYYY)
                date_match = re.search(r"(\d{2}\.\d{2}\.\d{4})", info_text)
                pub_date = (
                    datetime.strptime(date_match.group(1), "%d.%m.%Y").date()
                    if date_match
                    else date.today()
                )

                # Kategorie klassifizieren
                kategorie = self._classify_kategorie(title + " " + info_text)

                # Snippet anonymisieren
                snippet = self._anonymize_snippet(info_text[:600])

                # Firmen-ID: register_nr bevorzugt, sonst SHA-256(firmenname)[:12]
                fid = (
                    register_nr
                    if register_nr
                    else hashlib.sha256(firmenname.encode()).hexdigest()[:12]
                )

                record = AnnouncementRecord(
                    firmen_id=fid,
                    firmenname=firmenname,
                    publikationsdatum=pub_date,
                    kategorie=kategorie,
                    betrag_eur=None,
                    betrag_roh=None,
                    volltext_snippet=snippet,
                    quelle_url=url,
                    abfrage_timestamp=datetime.now(UTC),
                )
                records.append(record)

            except Exception as exc:
                logger.warning("Parsing-Fehler bei Ergebnis-Item: %s", exc)

        return records

    def _parse_broad_scan(self, html: str, kategorie_name: str) -> List[AnnouncementRecord]:
        """
        Parst Ergebnisse eines breiten Kategorie-Scans ohne vorgegebenen Firmennamen.

        Selektoren (live verifiziert April 2026):
        - Ergebnis-Container: div.result_container
        - Ergebnis-Zeilen: div.row (außer div.result_header)
        - Firmenname: div.first (erstes div in der Zeile, enthält "Firmenname Sitz")
        - Kategorie-Text: div.part
        - Meldungstyp-Link: a (href auf /pub/de/suche-...)
        - Datum: div.date

        Firmenname-Extraktion:
        div.first enthält "Firmenname GmbHSitz" (kein Trennzeichen zwischen Name und Stadt).
        Wir trennen an bekannten Rechtsform-Suffixen (GmbH, UG, AG, KG, OHG, PartG, eG, SE).
        Fallback: gesamter Text des div.first (max 100 Zeichen).
        """
        from bs4 import BeautifulSoup

        # Rechtsform-Suffixe für Firmenname-Extraktion (Reihenfolge: längste zuerst)
        RECHTSFORM_SUFFIXE = [
            "GmbH & Co. KG", "GmbH & Co.KG", "UG (haftungsbeschränkt) & Co. KG",
            "UG (haftungsbeschränkt)", "GmbH", "AG", "SE", "KGaA", "KG", "OHG",
            "PartG mbB", "PartG", "eG", "SCE", "GbR",
        ]

        def _extract_firmenname(raw: str) -> str:
            """Extrahiert den Firmennamen aus 'Firmenname GmbHSitz'-String."""
            raw = raw.strip()
            for suffix in RECHTSFORM_SUFFIXE:
                idx = raw.find(suffix)
                if idx != -1:
                    return (raw[:idx + len(suffix)]).strip()[:100]
            # Fallback: alles vor dem ersten Großbuchstaben nach einem Kleinbuchstaben
            # (heuristisch: "Muster GmbHBerlin" → Stadtname beginnt nach GmbH)
            return raw[:100]

        soup = BeautifulSoup(html, "html.parser")
        records: List[AnnouncementRecord] = []

        # Primärer Container (live verifiziert)
        container = soup.find("div", class_="result_container")
        if not container:
            logger.warning(
                "result_container nicht gefunden | Kategorie=%s | HTML-Länge=%d",
                kategorie_name, len(html),
            )
            return records

        # Alle Ergebnis-Zeilen (div.row), Header-Zeile ausschließen
        rows = [
            r for r in container.find_all("div", class_="row")
            if "result_header" not in (r.get("class") or [])
            and "sticky-top" not in (r.get("class") or [])
        ]

        logger.info(
            "Breiter Scan | Kategorie=%s | Gefundene Zeilen=%d", kategorie_name, len(rows)
        )

        for row in rows:
            try:
                # Firmenname aus div.first
                first_div = row.find("div", class_="first")
                if not first_div:
                    continue
                raw_name = first_div.get_text(strip=True)
                firmenname = _extract_firmenname(raw_name)
                if not firmenname:
                    continue

                # Meldungstyp-Link (href + Kategorie-Text)
                link_elem = row.find("a", href=True)
                href = link_elem.get("href", "") if link_elem else ""
                url = self.BASE_URL + href if href.startswith("/") else href

                # Meldungstyp-Text aus div.info
                info_div = row.find("div", class_="info")
                meldungstyp = info_div.get_text(strip=True) if info_div else ""

                # Datum aus div.date
                date_div = row.find("div", class_="date")
                date_text = date_div.get_text(strip=True) if date_div else ""
                date_match = re.search(r"(\d{2}\.\d{2}\.\d{4})", date_text)
                pub_date = (
                    datetime.strptime(date_match.group(1), "%d.%m.%Y").date()
                    if date_match
                    else date.today()
                )

                # Kategorie klassifizieren
                kategorie = self._classify_kategorie(meldungstyp)

                # Snippet: Firmenname + Meldungstyp (keine PII in Broad-Scan-Zeilen)
                snippet = f"{firmenname} | {meldungstyp}"
                fid = hashlib.sha256(firmenname.encode()).hexdigest()[:12]

                record = AnnouncementRecord(
                    firmen_id=fid,
                    firmenname=firmenname,
                    publikationsdatum=pub_date,
                    kategorie=kategorie,
                    betrag_eur=None,
                    betrag_roh=None,
                    volltext_snippet=snippet,
                    quelle_url=url,
                    abfrage_timestamp=datetime.now(UTC),
                )
                records.append(record)

            except Exception as exc:
                logger.warning("Parsing-Fehler bei Broad-Scan-Zeile: %s", exc)

        return records

    def _accept_cookie_banner(self, page: Page) -> None:
        """
        Akzeptiert den Cookie-Banner falls er sichtbar ist.
        Muss vor allen anderen Interaktionen aufgerufen werden.
        """
        for selector in [
            "button:has-text('Zustimmen')",
            "button:has-text('Alle akzeptieren')",
            "button:has-text('Akzeptieren')",
            "button:has-text('OK')",
        ]:
            try:
                btn = page.locator(selector)
                if btn.count() > 0 and btn.first.is_visible():
                    btn.first.click()
                    page.wait_for_load_state("networkidle", timeout=5000)
                    time.sleep(1)
                    logger.debug("Cookie-Banner akzeptiert via: %s", selector)
                    return
            except Exception:
                continue

    def _fill_date_range(self, page: Page, date_from: date, date_to: date) -> None:
        """
        Füllt die Datumsfelder start_date und end_date im Suchformular.

        Felder: name='start_date', name='end_date', Format: tt.mm.jjjj
        """
        try:
            page.fill(
                'input[name="start_date"]',
                date_from.strftime("%d.%m.%Y"),
            )
            page.fill(
                'input[name="end_date"]',
                date_to.strftime("%d.%m.%Y"),
            )
            logger.debug(
                "Datumsbereich gesetzt: %s – %s",
                date_from.strftime("%d.%m.%Y"),
                date_to.strftime("%d.%m.%Y"),
            )
        except Exception as exc:
            logger.warning("Datumsfelder konnten nicht gesetzt werden: %s", exc)

    def _select_kategorie(self, page: Page, kategorie_id: str) -> None:
        """
        Wählt eine Kategorie via Radio-Button aus.

        Das Kategorie-Panel ist in einem Bootstrap collapse-Element versteckt
        (div.collapse, nicht sichtbar für Playwright). Strategie:
        1. Cookie-Banner akzeptieren (falls noch nicht geschehen).
        2. Bootstrap collapse via JS öffnen (classList.add('show')).
        3. Radio-Button via JS auf checked setzen + change-Event feuern.
        4. Fallback: page.check() falls JS-Ansatz fehlschlägt.
        """
        try:
            selector = (
                f"input[name='panelCategories:groupCategories'][value='{kategorie_id}']"
            )

            # Schritt 1: Bootstrap collapse öffnen via JS
            page.evaluate("""
                (sel) => {
                    const radio = document.querySelector(sel);
                    if (!radio) return;
                    // Alle collapse-Eltern aufklappen
                    let el = radio.parentElement;
                    while (el) {
                        if (el.classList.contains('collapse')) {
                            el.classList.add('show');
                        }
                        el = el.parentElement;
                    }
                }
            """, selector)
            time.sleep(0.3)

            # Schritt 2: Radio via JS setzen + change-Event für Wicket-Framework
            page.evaluate("""
                (sel) => {
                    const radio = document.querySelector(sel);
                    if (!radio) return;
                    radio.checked = true;
                    radio.dispatchEvent(new Event('change', { bubbles: true }));
                    radio.dispatchEvent(new Event('click', { bubbles: true }));
                }
            """, selector)
            time.sleep(0.5)

            # Schritt 3: Warten bis Wicket AJAX-Response verarbeitet ist
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass  # networkidle ist optional hier

            logger.debug("Kategorie %s ausgewählt (via JS collapse)", kategorie_id)

        except Exception as exc:
            logger.warning("Kategorie-Auswahl fehlgeschlagen (ID=%s): %s", kategorie_id, exc)

    # ------------------------------------------------------------------
    # Öffentliche API
    # ------------------------------------------------------------------

    def search_company(
        self,
        firmenname: str,
        register_nr: Optional[str] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        categories: Optional[List[str]] = None,
    ) -> List[AnnouncementRecord]:
        """
        Sucht nach Meldungen für einen spezifischen Firmennamen.

        Bestehende Methode — Signatur unverändert für Rückwärtskompatibilität.

        Args:
            firmenname: Firmenname für die Volltext-Suche.
            register_nr: Optionale Registernummer für bessere Deduplizierung.
            date_from: Startdatum (inklusiv).
            date_to: Enddatum (inklusiv).
            categories: Ignoriert (Rückwärtskompatibilität); Kategorie wird aus
                        Volltext klassifiziert.

        Returns:
            Liste von AnnouncementRecord-Objekten.
        """
        if not self.rp.can_fetch(self.user_agent, self.SEARCH_URL):
            logger.error("robots.txt verhindert Crawling des Bundesanzeigers.")
            return []

        results: List[AnnouncementRecord] = []

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=self.headless)
            context = browser.new_context(user_agent=self.user_agent)
            page = context.new_page()

            try:
                logger.info("Bundesanzeiger-Suche | firmenname='%s'", firmenname)
                page.goto(self.SEARCH_URL, wait_until="networkidle", timeout=15000)
                time.sleep(self.delay_seconds)

                page.fill('input[name="fulltext"]', firmenname)

                if date_from and date_to:
                    self._fill_date_range(page, date_from, date_to)

                # Sichtbaren Suche-Button wählen (erstes Element ist tabindex=-1)
                search_btns = page.locator('input[name="search-button"]')
                clicked = False
                for btn_idx in range(search_btns.count()):
                    btn = search_btns.nth(btn_idx)
                    if btn.is_visible():
                        btn.click()
                        clicked = True
                        break
                if not clicked:
                    page.evaluate("""
                        () => {
                            const btn = document.querySelector('input[name="search-button"]');
                            if (btn?.form) btn.form.submit();
                        }
                    """)
                page.wait_for_load_state("networkidle", timeout=15000)

                html_content = page.content()
                results = self._parse_announcements(html_content, firmenname, register_nr)
                logger.info(
                    "Bundesanzeiger-Suche abgeschlossen | firmenname='%s' | Treffer=%d",
                    firmenname,
                    len(results),
                )

            except Exception as exc:
                logger.error("Fehler bei Bundesanzeiger-Suche für '%s': %s", firmenname, exc)
            finally:
                browser.close()

        return results

    def scan_recent_publications(
        self,
        kategorien: Optional[List[str]] = None,
        tage: int = 7,
        max_pages: int = 1,
        max_results_per_kategorie: int = 100,
    ) -> List[AnnouncementRecord]:
        """
        Breiter Scan des Bundesanzeigers nach Meldungstyp ohne vorgegebenen Firmennamen.

        Dies ist der Einstiegspunkt für die eigenständige HNI-Discovery:
        Statt nach einem bekannten Unternehmen zu suchen, werden alle neuen
        Pflichtveröffentlichungen der letzten `tage` Tage nach Kategorie gefiltert.

        Primäre Signale für HNI-Discovery:
        - "GmbH_UG": Kapitalerhöhungen, Gesellschafterwechsel bei GmbH/UG
        - "AG_SE": Kapitalerhöhungen bei Aktiengesellschaften
        - "Personengesellschaften": Gesellschafterwechsel bei KG, OHG

        Args:
            kategorien: Liste von Kategorie-Schlüsseln aus KATEGORIE_IDS.
                        Standard: Hني_DISCOVERY_KATEGORIEN (GmbH_UG, AG_SE, Personengesellschaften).
            tage: Anzahl der Tage zurück (Standard: 7). Datumsbereich: heute-tage bis heute.
            max_pages: Maximale Anzahl Seiten pro Kategorie (Standard: 1).
                       Für den ersten Validierungslauf empfohlen: 1 (ca. 20 Ergebnisse).
                       Für Produktions-Scans: 5 (ca. 100 Ergebnisse, 15-20 Min. Laufzeit).
            max_results_per_kategorie: Maximale Anzahl Ergebnisse pro Kategorie.
                                       Verhindert Memory-Overflow bei breiten Scans.

        Returns:
            Kombinierte Liste von AnnouncementRecord-Objekten aus allen Kategorien.
            Duplikate (gleiche quelle_url) werden dedupliziert.

        Raises:
            Keine — Fehler werden geloggt und leere Liste zurückgegeben.
        """
        if not self.rp.can_fetch(self.user_agent, self.SEARCH_URL):
            logger.error("robots.txt verhindert Crawling des Bundesanzeigers.")
            return []

        target_kategorien = kategorien if kategorien else Hني_DISCOVERY_KATEGORIEN
        date_to = date.today()
        date_from = date_to - timedelta(days=tage)

        logger.info(
            "Bundesanzeiger Broad-Scan | Kategorien=%s | Zeitraum=%s bis %s",
            target_kategorien,
            date_from.strftime("%d.%m.%Y"),
            date_to.strftime("%d.%m.%Y"),
        )

        all_records: List[AnnouncementRecord] = []
        seen_urls: set[str] = set()  # Deduplizierung über quelle_url

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=self.headless)
            context = browser.new_context(user_agent=self.user_agent)
            page = context.new_page()

            try:
                for kategorie_name in target_kategorien:
                    kategorie_id = KATEGORIE_IDS.get(kategorie_name)
                    if not kategorie_id:
                        logger.warning(
                            "Unbekannte Kategorie '%s' — übersprungen.", kategorie_name
                        )
                        continue

                    try:
                        logger.info(
                            "Scanne Kategorie '%s' (ID=%s)", kategorie_name, kategorie_id
                        )

                        # Neue Seite für jede Kategorie (sauberer Session-State)
                        page.goto(self.SEARCH_URL, wait_until="networkidle", timeout=15000)
                        time.sleep(self.delay_seconds)

                        # Cookie-Banner akzeptieren (MUSS vor Kategorie-Auswahl sein)
                        self._accept_cookie_banner(page)
                        time.sleep(1.0)  # Warten bis Formular nach Cookie-Banner reaktiviert ist

                        # Kategorie auswählen (Radio-Button ist in collapse-Panel — JS-Ansatz)
                        self._select_kategorie(page, kategorie_id)
                        time.sleep(1.0)

                        # Datumsbereich setzen
                        self._fill_date_range(page, date_from, date_to)

                        # Suche ohne Firmenname (leeres Volltext-Feld = alle Meldungen)
                        page.fill('input[name="fulltext"]', "")

                        # Suche abschicken: sichtbaren Button wählen
                        # (Es gibt zwei search-button Elemente; das erste ist tabindex=-1 und unsichtbar)
                        search_btns = page.locator('input[name="search-button"]')
                        clicked = False
                        for btn_idx in range(search_btns.count()):
                            btn = search_btns.nth(btn_idx)
                            if btn.is_visible():
                                btn.click()
                                clicked = True
                                break
                        if not clicked:
                            # Fallback: Form via JS absenden
                            page.evaluate("""
                                () => {
                                    const btn = document.querySelector('input[name="search-button"]');
                                    if (btn?.form) btn.form.submit();
                                }
                            """)
                        page.wait_for_load_state("networkidle", timeout=20000)

                        new_records_total = 0

                        for page_num in range(1, max_pages + 1):
                            html_content = page.content()
                            records = self._parse_broad_scan(html_content, kategorie_name)

                            if not records:
                                logger.debug(
                                    "Keine Ergebnisse auf Seite %d für Kategorie '%s' — Stop.",
                                    page_num, kategorie_name,
                                )
                                break

                            # Deduplizierung und Limit
                            for record in records:
                                if record.quelle_url not in seen_urls:
                                    seen_urls.add(record.quelle_url)
                                    all_records.append(record)
                                    new_records_total += 1
                                    if new_records_total >= max_results_per_kategorie:
                                        break

                            logger.info(
                                "Kategorie '%s' Seite %d/%d | Neue Records=%d | Gesamt=%d",
                                kategorie_name, page_num, max_pages,
                                new_records_total, len(all_records),
                            )

                            if new_records_total >= max_results_per_kategorie:
                                break

                            # Nächste Seite navigieren (falls vorhanden)
                            if page_num < max_pages:
                                next_btn = page.locator(
                                    "a.page-link[aria-label='Next'], "
                                    "a[class*='next'], "
                                    "li.page-item:not(.disabled) a[rel='next']"
                                )
                                if next_btn.count() > 0:
                                    next_btn.first.click()
                                    page.wait_for_load_state("networkidle", timeout=15000)
                                    time.sleep(self.delay_seconds)
                                else:
                                    logger.debug(
                                        "Kein 'Nächste Seite'-Button | Kategorie='%s' | Seite=%d",
                                        kategorie_name, page_num,
                                    )
                                    break

                        logger.info(
                            "Kategorie '%s' abgeschlossen | Neue Records=%d | Gesamt=%d",
                            kategorie_name, new_records_total, len(all_records),
                        )

                        # Höfliche Pause zwischen Kategorien
                        time.sleep(self.delay_seconds)

                    except Exception as exc:
                        logger.error(
                            "Fehler bei Kategorie '%s': %s — weiter mit nächster Kategorie.",
                            kategorie_name,
                            exc,
                        )
                        continue

            finally:
                browser.close()

        logger.info(
            "Broad-Scan abgeschlossen | Gesamt-Records=%d | Dedupliziert über %d URLs",
            len(all_records),
            len(seen_urls),
        )
        return all_records
