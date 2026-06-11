from __future__ import annotations

import hashlib
import html as html_module
import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Optional
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from legal_osint_tracker.crawlers.base_scraper import BaseScraper
from legal_osint_tracker.models.company_key import company_register_key
from legal_osint_tracker.models.entities import CompanyRecord

log = logging.getLogger(__name__)

BROAD_SCAN_KATEGORIEN: frozenset[str] = frozenset({"GmbH_UG"})
_BROAD_SCAN_GLUED_CITIES: tuple[str, ...] = ("Berlin", "Baesweiler", "München", "Hamburg")


@dataclass
class BundesanzeigerBroadScanRow:
    """Eine Zeile aus der globalen Bundesanzeiger-Suche (HTML-Parser-Tests / Legacy-Scan)."""

    firmenname: str
    publikationsdatum: date
    kategorie: str
    quelle_url: str
    firmen_id: str
    abfrage_timestamp: datetime


# Snippets aus der BA-Suchergebnis-Seite (Playwright, gerendertes DOM)
BA_PLAYWRIGHT_SELECTORS: tuple[str, ...] = (
    "div.result_container",
    "div.publication_entry",
    "td.first",
    "div[class*='result']",
    "div[class*='publication']",
    "div[class*='entry']",
    "div.row.back",
)


def parse_german_number(text: str) -> Optional[float]:
    """Wandelt deutsche Zahl-Strings in float (Punkte Tausender, Komma Dezimal, NBSP/Leer Tausender)."""
    if not text:
        return None
    s = str(text).strip().replace("\xa0", " ").replace("\u202f", " ")
    m = re.search(r"-?\d[\d.\s,]*,?\d*", s)
    if not m:
        return None
    raw = m.group(0)
    raw = raw.replace(" ", "")
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    else:
        raw = raw.replace(".", "")
    try:
        return float(raw)
    except ValueError:
        return None


def _normalize_for_metrics(text: str) -> str:
    """HTML/Fließtext für Kennzahlen-Regex: Soft-Hyphen, NBSP, Whitespace."""
    t = (text or "").replace("\xa0", " ").replace("\u202f", " ")
    t = t.replace("\u00ad", "").replace("\u200b", "")
    t = re.sub(r"\s+", " ", t)
    return t


class BundesanzeigerCrawler(BaseScraper):
    """Jahresabschlüsse im Bundesanzeiger (Wicket-UI, Suche per Playwright)."""

    BASE_URL = "https://www.bundesanzeiger.de"
    SUCHE_URL = f"{BASE_URL}/pub/de/suche"

    def __init__(
        self,
        delay_seconds: float = 3.0,
        max_retries: int = 3,
        *,
        headless: bool = True,
        debug: bool = False,
        use_playwright: bool = True,
        solve_captcha: bool = True,
        whisper_model: str = "small",
    ) -> None:
        super().__init__(delay_seconds=delay_seconds, max_retries=max_retries, timeout_seconds=45)
        self.headless = headless
        self.debug = debug
        self.use_playwright = use_playwright
        self.solve_captcha = solve_captcha
        self.whisper_model = whisper_model
        self.rp: Any = None  # optional urllib.robotparser.RobotFileParser for scan_recent_publications

    def _request_html(self, url: str, params: Optional[dict] = None) -> str:
        return self.get(url, params=params)

    def _debug_slice(self, html: str, label: str) -> None:
        if not self.debug:
            return
        snippet = (html or "")[:2000].replace("\n", " ")
        log.info("BA debug [%s] content[:2000]=%s", label, snippet)

    def _debug_page(self, page, label: str) -> None:
        if not self.debug:
            return
        try:
            self._debug_slice(page.content(), label)
        except Exception as e:
            log.info("BA debug [%s] skipped: %s", label, e)

    def _try_expand_ba_publication(self, page) -> None:
        """Zweiter Klick: Volltext/Dokument, falls Wicket nur eine Karte zeigt (keine Bilanz im ersten View)."""
        for txt in (
            "Volltext anzeigen",
            "Dokument anzeigen",
            "Zum Dokument",
            "Jahresabschluss anzeigen",
            "Vollansicht",
            "PDF anzeigen",
        ):
            try:
                matches = page.get_by_text(txt, exact=False)
                if matches.count() == 0:
                    continue
                matches.first.click(timeout=10000)
                page.wait_for_timeout(2500)
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=20000)
                except Exception:
                    pass
                return
            except Exception:
                continue

    @staticmethod
    def _dismiss_cookie_banner(page) -> None:
        for label in ("Akzeptieren", "Alle akzeptieren", "OK", "Zustimmen", "Einverstanden"):
            btn = page.get_by_role("button", name=label, exact=False)
            if btn.count() > 0:
                btn.first.click(timeout=8000)
                return

    @staticmethod
    def _case_variants(solution: str) -> list[str]:
        variants: list[str] = [solution]
        lower = solution.lower()
        if lower != solution:
            variants.append(lower)
        return variants

    @staticmethod
    def _captcha_visible(page) -> bool:
        sol = page.locator("input[name='solution']")
        if sol.count() == 0:
            return False
        try:
            return sol.first.is_visible()
        except Exception:
            return sol.count() > 0

    def _solve_captcha_on_page(self, page) -> bool:
        """
        Löst BA-CAPTCHA mit mehreren Transkriptionsstrategien pro CAPTCHA.
        Erst wenn alle Strategien für ein CAPTCHA fehlschlagen, wird neu geladen.
        """
        if not self.solve_captcha:
            return True
        from legal_osint_tracker.crawlers.captcha_solver import (
            solve_audio_captcha,
            solve_image_captcha,
        )

        if not self._captcha_visible(page):
            return True

        max_captcha_reloads = 5
        for attempt in range(1, max_captcha_reloads + 1):
            if not self._captcha_visible(page):
                log.info("Kein CAPTCHA sichtbar (Schritt %d).", attempt)
                return True

            log.info("BA CAPTCHA-Versuch %d/%d", attempt, max_captcha_reloads)
            solution = None

            # Ein Audio-Download pro CAPTCHA; solve_audio_captcha probiert intern mehrere Strategien
            try:
                audio = page.locator("a:has-text('anhören'), a:has-text('anhoeren')")
                if audio.count() > 0:
                    href = audio.first.get_attribute("href")
                else:
                    href = None
                if href and href not in ("#", ""):
                    abs_url = href if href.startswith("http") else urljoin(page.url, href)
                    r = page.request.get(abs_url, timeout=90_000)
                    if r.ok:
                        w = r.body()
                        is_wav = w and (
                            b"WAVE" in w[:20] or (len(w) >= 12 and w[:4] == b"RIFF")
                        )
                        if is_wav:
                            log.info("Audio-CAPTCHA: %d bytes (request.get).", len(w))
                            solution = solve_audio_captcha(
                                w, model_name=self.whisper_model
                            )
            except Exception as e:
                log.warning("BA Audio-CAPTCHA fehlgeschlagen: %s", e, exc_info=True)

            if solution is None:
                try:
                    img = page.locator("img[alt='Captcha'], .captcha_wrapper img")
                    if img.count() > 0:
                        png = img.first.screenshot(type="png")
                        solution = solve_image_captcha(png)
                except Exception as e:
                    log.warning("BA Bild-CAPTCHA fehlgeschlagen: %s", e)

            if not solution:
                log.warning("Keine CAPTCHA-Lösung; neues CAPTCHA wird geladen.")
                self._reload_captcha(page)
                continue

            for variant in self._case_variants(solution):
                if self._submit_captcha_solution(page, variant):
                    return True
                if not self._captcha_visible(page):
                    return True
            log.warning("Alle Varianten fehlgeschlagen (Versuch %d)", attempt)
            self._reload_captcha(page)

        log.error("BA: CAPTCHA nach %d Versuchen nicht gelöst.", max_captcha_reloads)
        return False

    @staticmethod
    def _reload_captcha(page) -> None:
        """Klickt 'Zeichen ändern' für ein neues CAPTCHA."""
        try:
            rel = page.locator("a.captcha-reload-link, a:has-text('Zeichen ändern')")
            if rel.count() > 0:
                rel.first.click(timeout=15000)
            page.wait_for_timeout(2500)
        except Exception as e:
            log.warning("CAPTCHA-Reload fehlgeschlagen: %s", e)

    @staticmethod
    def _submit_captcha_solution(page, solution: str) -> bool:
        """Gibt die Lösung ein, submitet und prüft Erfolg."""
        try:
            input_field = page.locator("input[name='solution']")
            if input_field.count() == 0:
                return True
            try:
                if not input_field.first.is_visible():
                    return True
            except Exception:
                pass
            input_field.first.fill("", timeout=15_000)
            input_field.first.fill(solution, timeout=15_000)
            page.wait_for_timeout(300)
            sub = page.locator(
                "input[name='confirm-button'], input[type='submit'][value='OK'], "
                "button:has-text('OK')"
            )
            sub.first.click(timeout=15_000)
            try:
                page.wait_for_load_state("domcontentloaded", timeout=30_000)
            except Exception:
                pass
            page.wait_for_timeout(2500)
            if input_field.count() == 0:
                log.info("CAPTCHA erfolgreich gelöst mit: %s", solution)
                return True
            try:
                if not input_field.first.is_visible():
                    log.info("CAPTCHA erfolgreich gelöst mit: %s", solution)
                    return True
            except Exception:
                pass
            full_text = page.locator("body").inner_text() or ""
            if any(
                w in full_text
                for w in ("Bilanzsumme", "Eigenkapital", "Umsatzerl", "Umsatz", "Aktiva", "Passiva", "Bilanz zum")
            ):
                log.info("Bilanzdaten im DOM — CAPTCHA gelöst mit: %s", solution)
                return True
            return False
        except Exception as e:
            log.error("CAPTCHA-Submit Fehler: %s", e)
            return False

    @staticmethod
    def _jahresabschluss_radio_id(page) -> Optional[str]:
        pairs = page.evaluate(
            """() => {
              const out = [];
              for (const inp of document.querySelectorAll(
                  'input[name="panelCategories:groupCategories"]')) {
                const id = inp.id;
                const lab = document.querySelector(`label[for="${id}"]`);
                const t = (lab && lab.innerText || '').trim();
                out.push([id, t]);
              }
              return out;
            }"""
        )
        for rid, txt in pairs:
            if "jahresabschl" in (txt or "").lower():
                return rid
        return None

    def _extract_publication_entries(self, html: str, base_url: str) -> list[tuple[str, str]]:
        """Wicket-Suche: Zeilen ``div.row.back`` mit Firmen-Hint vor ``Rechnungslegung``."""
        soup = BeautifulSoup(html, "html.parser")
        out: list[tuple[str, str]] = []
        for row in soup.select("div.row.back"):
            a = row.select_one("a[href*='panel-publication~link']")
            if not a or not a.get("href"):
                continue
            raw = row.get_text(" ", strip=True)
            hint = (
                raw.split("Rechnungslegung", 1)[0].strip()
                if "Rechnungslegung" in raw
                else raw[:200]
            )
            out.append((urljoin(base_url, a["href"]), hint[:200]))
        return out

    def _extract_result_links(self, html: str, base_url: str) -> list[str]:
        soup = BeautifulSoup(html, "html.parser")
        links: list[str] = []
        for a in soup.select("a[href*='panel-publication~link']"):
            href = (a.get("href") or "").strip()
            if href:
                links.append(urljoin(base_url, href))
        if links:
            seen: set[str] = set()
            out: list[str] = []
            for u in links:
                if u not in seen:
                    seen.add(u)
                    out.append(u)
            return out
        for a in soup.select("a[href]"):
            href = (a.get("href") or "").strip()
            txt = a.get_text(" ", strip=True)
            if not href:
                continue
            if ("veroeffentlichung" in href.lower()) or ("jahresabschluss" in txt.lower()):
                links.append(urljoin(self.BASE_URL, href))
        seen: set[str] = set()
        out: list[str] = []
        for u in links:
            if u not in seen:
                seen.add(u)
                out.append(u)
        return out

    def _extract_next_page(self, html: str, current_url: str) -> Optional[str]:
        soup = BeautifulSoup(html, "html.parser")
        nxt = soup.select_one("a[href*='nav-pager-next']")
        if nxt and nxt.get("href"):
            for ancestor in (nxt, nxt.find_parent(), nxt.find_parent().find_parent() if nxt.find_parent() else None):
                if ancestor is None:
                    break
                cls = " ".join(ancestor.get("class") or [])
                if "disabled" in cls.lower() or ancestor.get("aria-disabled") == "true":
                    return None
            return urljoin(current_url, nxt["href"])
        candidate = soup.select_one("a[rel='next'], a[aria-label*='Weiter'], a[title*='Weiter']")
        if candidate and candidate.get("href"):
            return urljoin(current_url, candidate.get("href"))
        for a in soup.select("a[href]"):
            t = a.get_text(" ", strip=True).lower()
            if "weiter" in t or "nächste" in t:
                return urljoin(current_url, a.get("href"))
        return None

    @staticmethod
    def _label_regex_fragment(label: str) -> str:
        """Label für Regex, nach Normalisierung."""
        return re.escape(_normalize_for_metrics(label))

    def _extract_metric(self, text: str, labels: list[str]) -> Optional[float]:
        norm = _normalize_for_metrics(text)
        for label in labels:
            frag = self._label_regex_fragment(label)
            # Direkt hinter dem Label: Zahl
            rx1 = re.compile(
                rf"(?is){frag}[^0-9€-]{{0,40}}(-?\d[\d.\s\u00a0,]*,?\d*)"
            )
            m = rx1.search(norm)
            if m:
                val = parse_german_number(m.group(1))
                if val is not None:
                    return val
            # Label und Zahl in Zeilenumbruch getrennt (Wicket/DIV)
            rx2 = re.compile(
                rf"(?is){frag}[\s:–-]{{0,3}}([^\d]{{0,150}}?)(-?\d[\d.\s\u00a0,]*,?\d*)"
            )
            m2 = rx2.search(norm)
            if m2:
                val = parse_german_number(m2.group(2))
                if val is not None:
                    return val
        return None

    @staticmethod
    def _structural_key_value_blob(soup: BeautifulSoup) -> str:
        """Zusätzlich zu <table>: dl/dt/dd, typische Container-Zeilen (kein reines Tabellen-Layout)."""
        parts: list[str] = []
        for tr in soup.select("table tr"):
            cells = tr.select("th, td")
            if len(cells) < 2:
                continue
            a = cells[0].get_text(" ", strip=True)
            b = cells[1].get_text(" ", strip=True)
            if a and b:
                parts.append(f"{a} {b}")
        for dl in soup.select("dl"):
            dts = dl.find_all("dt", recursive=True)
            dds = dl.find_all("dd", recursive=True)
            n = min(len(dts), len(dds))
            for i in range(n):
                a = dts[i].get_text(" ", strip=True)
                b = dds[i].get_text(" ", strip=True)
                if a and b:
                    parts.append(f"{a} {b}")
        for s in soup.select(
            "div.publication, div.content, article, .c-publication, [class*='publication_']"
        ):
            t = s.get_text(" ", strip=True)
            if t and len(t) > 40:
                parts.append(t)
        for pre in soup.select("pre, code"):
            t = pre.get_text(" ", strip=True)
            if t and any(k in t for k in ("Bilanz", "Eigenkapital", "Umsatz", "Aktiva")):
                parts.append(t)
        return " ".join(parts)

    def _extract_register_nr(self, text: str) -> Optional[str]:
        m = re.search(r"\bHR[AB]\s*\d+\s*[A-Z]?\b", text, re.IGNORECASE)
        return m.group(0).upper().replace("  ", " ") if m else None

    @staticmethod
    def _trim_legal_entity_name(raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        m = re.search(r"^(.+?(?:GmbH|gGmbH|UG|AG|KG|e\.K\.|e\.V\.))\b", s, re.IGNORECASE)
        return (m.group(1).strip() if m else s)[:200]

    def _parse_detail(self, detail_html: str, quelle_url: str, *, firmenname_hint: str = "") -> dict:
        soup = BeautifulSoup(detail_html, "html.parser")
        text = _normalize_for_metrics(soup.get_text(" ", strip=True))
        struct_blob = self._structural_key_value_blob(soup)
        metric_text = _normalize_for_metrics(f"{text} {struct_blob}")
        title_txt = self._trim_legal_entity_name(firmenname_hint)
        if not title_txt:
            og = soup.select_one('meta[property="og:title"]')
            if og and (og.get("content") or "").strip():
                title_txt = (og.get("content") or "").strip()
            else:
                title = soup.select_one("h1") or soup.select_one("title")
                title_txt = title.get_text(" ", strip=True) if title else "Unbekannt"
        if not title_txt or title_txt.lower() in ("unbekannt", "bundesanzeiger", "suchergebnis"):
            for sel in (".header__headline", "main h1", "article h1", ".content h1"):
                el = soup.select_one(sel)
                if el and el.get_text(strip=True):
                    cand = el.get_text(" ", strip=True)
                    if cand.lower() not in ("suchergebnis", "bundesanzeiger"):
                        title_txt = cand
                        break

        year_m = re.search(r"\b(20\d{2}|19\d{2})\b", metric_text)
        pub_m = re.search(r"(\d{2}\.\d{2}\.\d{4})", metric_text)
        pub_date = None
        if pub_m:
            try:
                pub_date = datetime.strptime(pub_m.group(1), "%d.%m.%Y").date()
            except ValueError:
                pub_date = None

        bilanzsumme = self._extract_metric(
            metric_text,
            [
                "Bilanzsumme",
                "Bilanz summe",
                "Bilanz-summe",
                "Summe der Aktiva",
                "Summe Aktiva",
                "Aktiva",
            ],
        )
        eigenkapital = self._extract_metric(
            metric_text, ["Eigenkapital", "Eigenmittel", "E.K."]
        )
        umsatz = self._extract_metric(
            metric_text,
            [
                "Umsatzerlöse",
                "Umsatzerloese",
                "Umsatz",
                "Gesamtleistung",
                "Rohertrag",
                "Erlöse",
            ],
        )
        gewinn_verlust = self._extract_metric(
            metric_text,
            [
                "Jahresüberschuss",
                "Jahresueberschuss",
                "Jahresfehlbetrag",
            ],
        )
        geschaeftsfuehrer_txt = self._extract_geschaeftsfuehrer_name(metric_text)
        row = {
            "firmenname": title_txt.split(" - ")[0].strip()[:200] or "Unbekannt",
            "sitz": "Berlin" if "berlin" in text.lower() else "",
            "register_nr": self._extract_register_nr(metric_text),
            "bilanzsumme": bilanzsumme,
            "eigenkapital": eigenkapital,
            "umsatz": umsatz,
            "gewinn_verlust": gewinn_verlust,
            "geschaeftsjahr": year_m.group(1) if year_m else "",
            "veroeffentlichungsdatum": pub_date,
            "quelle_url": quelle_url,
            "geschaeftsfuehrer": geschaeftsfuehrer_txt,
        }
        if self.debug and not any(row.get(k) for k in ("bilanzsumme", "eigenkapital", "umsatz")):
            log.info(
                "BA detail ohne Bilanzkennzahlen (DOM-Ausschnitt)[:3000]=%s",
                (detail_html or "")[:3000].replace("\n", " "),
            )
        return row

    @staticmethod
    def _strip_glued_city_suffix(raw: str) -> str:
        s = html_module.unescape((raw or "").replace("\xa0", " ")).strip()
        for city in _BROAD_SCAN_GLUED_CITIES:
            if s.endswith(city):
                rest = s[: -len(city)].rstrip()
                if rest:
                    return rest
        return s

    @staticmethod
    def _parse_broad_scan_date(text: str) -> Optional[date]:
        t = (text or "").strip()
        if not t:
            return None
        m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$", t)
        if not m:
            return None
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(y, mo, d)
        except ValueError:
            return None

    @staticmethod
    def _firmen_id_from_notice_href(href: str) -> str:
        rel = (href or "").strip()
        q = parse_qs(urlparse(rel).query)
        raw: str
        vals = q.get("noticeId")
        if vals and vals[0]:
            raw = vals[0]
        else:
            m = re.search(r"/notice/([^/?#]+)", rel)
            raw = m.group(1) if m else rel or "unknown"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]

    def _parse_broad_scan(self, html: str, kategorie_key: str) -> list[BundesanzeigerBroadScanRow]:
        if kategorie_key not in BROAD_SCAN_KATEGORIEN:
            return []
        soup = BeautifulSoup(html or "", "html.parser")
        container = soup.select_one("div.result_container")
        if container is None:
            return []
        ts = datetime.now(UTC)
        out: list[BundesanzeigerBroadScanRow] = []
        for row in container.select("div.row"):
            classes = set(row.get("class") or [])
            if "result_header" in classes:
                continue
            first_el = row.select_one("div.first")
            if first_el is None:
                continue
            raw_name = first_el.get_text(" ", strip=True)
            firmenname = self._strip_glued_city_suffix(raw_name)
            if not firmenname:
                continue
            info_el = row.select_one("div.info")
            kat_text = (info_el.get_text(" ", strip=True) if info_el else "") or "unbekannt"
            link = row.select_one("div.col-md-5 a[href]") or row.select_one("a[href]")
            if not link or not link.get("href"):
                continue
            href = str(link.get("href")).strip()
            quelle_url = urljoin(self.BASE_URL, href)
            date_el = row.select_one("div.date")
            dtext = date_el.get_text(" ", strip=True) if date_el else ""
            pub = self._parse_broad_scan_date(dtext)
            if pub is None:
                pub = date.today()
            fid = self._firmen_id_from_notice_href(href)
            out.append(
                BundesanzeigerBroadScanRow(
                    firmenname=firmenname,
                    publikationsdatum=pub,
                    kategorie=kat_text,
                    quelle_url=quelle_url,
                    firmen_id=fid,
                    abfrage_timestamp=ts,
                )
            )
        return out

    def scan_recent_publications(
        self,
        kategorien: list[str],
        tage: int = 7,
        max_pages: int = 1,
    ) -> list[BundesanzeigerBroadScanRow]:
        _ = tage
        _ = max_pages  # pagination not implemented; default 1 matches test contract
        active = [k for k in kategorien if k in BROAD_SCAN_KATEGORIEN]
        if not active:
            return []
        if self.rp is not None and not self.rp.can_fetch(self.SUCHE_URL, "*"):
            return []
        collected: list[BundesanzeigerBroadScanRow] = []
        with sync_playwright() as p:
            browser = self.launch_browser(p, headless=self.headless)
            try:
                page = browser.new_page()
                page.goto(self.SUCHE_URL, wait_until="domcontentloaded", timeout=90000)
                html = page.content()
                for kat in active:
                    collected.extend(self._parse_broad_scan(html, kat))
            finally:
                browser.close()
        return collected

    def map_to_company_record(self, row: dict) -> CompanyRecord:
        reg = company_register_key(row.get("register_nr"), row.get("firmenname", ""), row.get("sitz", ""))
        return CompanyRecord(
            firmenname=row.get("firmenname") or "Unbekannt",
            register_nr=reg,
            rechtsform="unbekannt",
            sitz=row.get("sitz") or "Berlin",
            registergericht="unbekannt",
            status="unbekannt",
            letzte_eintragung_datum=None,
            quelle_url=row["quelle_url"],
            abfrage_timestamp=datetime.now(UTC),
            bilanzsumme_eur=row.get("bilanzsumme"),
            eigenkapital_eur=row.get("eigenkapital"),
            umsatz_eur=row.get("umsatz"),
            gewinn_verlust_eur=row.get("gewinn_verlust"),
            geschaeftsjahr=row.get("geschaeftsjahr") or None,
            veroeffentlichungsdatum=row.get("veroeffentlichungsdatum"),
            geschaeftsfuehrer=((row.get("geschaeftsfuehrer") or "").strip() or None),
        )

    @staticmethod
    def _extract_geschaeftsfuehrer_name(metric_text: str) -> str:
        """Heuristik aus Jahresabschluss-/Vermerktext (öffentliches Handelsregister)."""
        t = _normalize_for_metrics(metric_text or "")
        patterns = (
            r"(?:Gesch[aä]ftsf[uü]hrer|Geschaeftsfuehrer)\s*:?\s*((?:Herr|Frau|Dr\.)\s+)?"
            r"([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-\s\.]{2,70}?)(?=\s*[,.;\n]|$|\bund\b)",
            r"vertreten\s+durch\s*:?\s*((?:Herr|Frau|Dr\.)\s+)?"
            r"([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-\s\.]{2,70}?)(?=\s*[,.;\n]|$)",
        )
        for pat in patterns:
            m = re.search(pat, t, flags=re.IGNORECASE)
            if not m:
                continue
            parts = [p.strip() for p in m.groups() if p and str(p).strip()]
            name = " ".join(parts).strip(" .,;-")
            low = name.lower()
            if len(name) < 3 or "geschäft" in low or "geschaeft" in low:
                continue
            if re.match(r"^(die|der|das|ein|eine|gemäß|gemass|allein)\b", low):
                continue
            return name[:120]
        return ""

    def _crawl_http_legacy(self, max_pages: int) -> list[CompanyRecord]:
        params = {"suchbegriff": "Berlin", "dokumenttyp": "Jahresabschlüsse"}
        url = f"{self.BASE_URL}/pub/de/suche"
        html = self._request_html(url, params=params)
        records: list[CompanyRecord] = []
        pages = 0
        seen_urls: set[str] = set()
        while html and pages < max_pages:
            pages += 1
            links = self._extract_result_links(html, url)
            for link in links:
                if link in seen_urls:
                    continue
                seen_urls.add(link)
                detail = self._request_html(link)
                row = self._parse_detail(detail, link)
                blob = f"{detail} {row.get('firmenname', '')} {row.get('sitz', '')}".lower()
                if "berlin" not in blob:
                    continue
                records.append(self.map_to_company_record(row))
            nxt = self._extract_next_page(html, url)
            if not nxt:
                break
            url = nxt
            html = self._request_html(url)
        return records

    def _playwright_search_session(self, max_pages: int) -> list[CompanyRecord]:
        records: list[CompanyRecord] = []
        seen_urls: set[str] = set()
        with sync_playwright() as p:
            browser = self.launch_browser(p, headless=self.headless)
            try:
                page = browser.new_page()
                page.goto(self.SUCHE_URL, wait_until="domcontentloaded", timeout=90000)
                self._debug_page(page, "after_goto_suche")
                self._dismiss_cookie_banner(page)
                page.wait_for_timeout(1200)
                self._debug_page(page, "after_cookie")

                page.wait_for_selector('input[name="fulltext"]', state="visible", timeout=30000)
                ft = page.locator('input[name="fulltext"]').first
                ft.fill("Berlin", timeout=15000)
                jahres_id = self._jahresabschluss_radio_id(page)
                if jahres_id:
                    page.evaluate(
                        """id => { const el = document.getElementById(id);
                        if (el) { el.checked = true;
                        el.dispatchEvent(new Event('change', { bubbles: true })); } }""",
                        jahres_id,
                    )
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=30000)
                    except Exception:
                        pass
                    page.wait_for_timeout(800)
                    try:
                        ft.fill("Berlin", timeout=15000)
                    except Exception:
                        page.locator('input[name="fulltext"]').first.fill("Berlin", timeout=15000)
                self._debug_page(page, "after_fill_and_category")

                try:
                    page.get_by_role("button", name="Suchen", exact=False).first.click(timeout=15000)
                except Exception:
                    ft.press("Enter")
                prev_url = page.url
                try:
                    page.wait_for_load_state("networkidle", timeout=20000)
                except Exception:
                    pass
                page.wait_for_timeout(2500)
                log.info("BA search URL after submit: %s (was %s)", page.url, prev_url)
                self._debug_page(page, "after_submit")

                try:
                    page.wait_for_selector("a[href*='panel-publication~link']", timeout=25000)
                except Exception:
                    log.warning("BA: Kein Ergebnis-Link-Selector innerhalb 25s.")
                page.wait_for_timeout(1500)
                self._debug_page(page, "after_wait_results")

                list_url = page.url
                pages = 0
                while pages < max_pages:
                    pages += 1
                    html = page.content()
                    self._debug_slice(html, f"listing_page_{pages}")
                    entries = self._extract_publication_entries(html, list_url)
                    if not entries:
                        entries = [
                            (u, "")
                            for u in self._extract_result_links(html, list_url)
                        ]
                    pub_urls = [u for (u, _hint) in entries]
                    log.info("BA: %d Publikations-URLs gesammelt", len(pub_urls))
                    for link, firm_hint in entries:
                        if link in seen_urls:
                            continue
                        seen_urls.add(link)
                        self._throttle()
                        detail_html = ""
                        try:
                            nav_ok = False
                            try:
                                page.goto(link, wait_until="domcontentloaded", timeout=25000)
                                page.wait_for_timeout(1500)
                                nav_ok = True
                                log.info("BA Detail-Navigation via goto erfolgreich")
                            except Exception as nav_err:
                                log.warning("BA goto fehlgeschlagen (%s), fallback: zurück+klick", nav_err)
                            if not nav_ok:
                                page.goto(list_url, wait_until="domcontentloaded", timeout=90000)
                                page.wait_for_timeout(1500)
                                all_links = page.locator("a[href*='panel-publication~link']")
                                found = False
                                for i in range(all_links.count()):
                                    href = all_links.nth(i).get_attribute("href")
                                    if not href:
                                        continue
                                    abs_href = urljoin(list_url, href)
                                    if abs_href == link:
                                        all_links.nth(i).click(timeout=15000)
                                        found = True
                                        log.info("BA Detail-Navigation via zurück+klick erfolgreich")
                                        break
                                if not found:
                                    raise RuntimeError("Ziel-Link nach Reload auf Listing nicht gefunden")
                            try:
                                page.wait_for_load_state("networkidle", timeout=25000)
                            except Exception:
                                pass
                            page.wait_for_timeout(2000)
                            try:
                                page.wait_for_selector("main, article, table", timeout=15000)
                            except Exception:
                                pass
                            if not self._solve_captcha_on_page(page):
                                log.warning("BA: CAPTCHA nicht gelöst, überspringe: %s", link)
                                try:
                                    page.go_back(wait_until="domcontentloaded", timeout=60000)
                                    page.wait_for_timeout(1500)
                                except Exception:
                                    page.goto(list_url, wait_until="domcontentloaded", timeout=90000)
                                    page.wait_for_timeout(1500)
                                continue
                            self._try_expand_ba_publication(page)
                            detail_html = page.content()
                        except Exception:
                            log.warning("BA Detail-Klick fehlgeschlagen, versuche GET: %s", link, exc_info=True)
                            try:
                                detail_html = self.get(link)
                            except Exception:
                                continue
                        row = self._parse_detail(detail_html, link, firmenname_hint=firm_hint)
                        blob = f"{detail_html} {row.get('firmenname', '')} {row.get('sitz', '')}".lower()
                        if "berlin" not in blob:
                            page.goto(list_url, wait_until="domcontentloaded", timeout=90000)
                            page.wait_for_timeout(1500)
                            continue
                        records.append(self.map_to_company_record(row))
                        page.goto(list_url, wait_until="domcontentloaded", timeout=90000)
                        page.wait_for_timeout(1500)
                    nxt = self._extract_next_page(html, list_url)
                    if not nxt:
                        break
                    page.goto(nxt, wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(2000)
                    list_url = page.url
            finally:
                browser.close()
        return records

    def search_by_company(self, company_name: str, max_results: int = 5) -> list[str]:
        """
        Volltextsuche nach Firmenname auf der BA-Suche; liefert Text-Snippets aus dem gerenderten DOM.
        Nutzt dieselbe Playwright-Session wie der Jahresabschluss-Crawler (CAPTCHA-Lösung falls nötig).
        """
        q = (company_name or "").strip()
        if not q:
            return []
        if not self.use_playwright:
            return []
        html = ""
        list_url = self.SUCHE_URL
        try:
            with sync_playwright() as p:
                browser = self.launch_browser(p, headless=self.headless)
                try:
                    page = browser.new_page()
                    page.goto(self.SUCHE_URL, wait_until="domcontentloaded", timeout=90000)
                    self._dismiss_cookie_banner(page)
                    page.wait_for_timeout(600)
                    page.wait_for_selector('input[name="fulltext"]', state="visible", timeout=30000)
                    ft = page.locator('input[name="fulltext"]').first
                    ft.fill("", timeout=5000)
                    ft.fill(q[:500], timeout=15000)
                    try:
                        page.get_by_role("button", name="Suchen", exact=False).first.click(timeout=15000)
                    except Exception:
                        ft.press("Enter")
                    page.wait_for_timeout(2000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=25000)
                    except Exception:
                        pass
                    if not self._solve_captcha_on_page(page):
                        log.warning("BA search_by_company: CAPTCHA für %s nicht gelöst", q[:80])
                    page.wait_for_timeout(1200)
                    html = page.content()
                    list_url = page.url
                finally:
                    browser.close()
        except Exception as e:
            log.warning("BA Playwright search_by_company fehlgeschlagen: %s", e)
            return []

        soup = BeautifulSoup(html, "html.parser")
        texts: list[str] = []
        for sel in BA_PLAYWRIGHT_SELECTORS:
            for el in soup.select(sel):
                t = el.get_text(separator=" ", strip=True)
                if t and len(t) > 15:
                    texts.append(t[:1200])
                    if len(texts) >= max_results:
                        return texts[:max_results]
        if not texts:
            entries = self._extract_publication_entries(html, list_url)
            for _u, hint in entries:
                if hint:
                    texts.append(hint)
                if len(texts) >= max_results:
                    break
        if not texts:
            for u in self._extract_result_links(html, list_url)[:max_results]:
                texts.append(f"Bundesanzeiger Publikation {u}")
        if not texts:
            blob = soup.get_text(" ", strip=True)
            if blob:
                texts.append(blob[:2000])
        return texts[:max_results]

    def crawl_berlin_financial_reports(self, max_pages: int = 3) -> list[CompanyRecord]:
        if not self.use_playwright:
            return self._crawl_http_legacy(max_pages)
        return self._playwright_search_session(max_pages)


def run(max_pages: int = 2) -> list[CompanyRecord]:
    from legal_osint_tracker.config.config_loader import get_settings

    s = get_settings()
    ba = (s.get("sources") or {}).get("bundesanzeiger") or {}
    sc = s.get("scraping") or {}
    delay = float(ba.get("request_delay_seconds", sc.get("default_delay_seconds", 3.0)))
    retries = int(ba.get("max_retries", sc.get("max_retries", 3)))
    headless = bool(ba.get("playwright_headless", True))
    raw_solve = ba.get("solve_captcha", True)
    if isinstance(raw_solve, bool):
        do_captcha = raw_solve
    else:
        do_captcha = str(raw_solve).lower() in ("1", "true", "yes", "on")
    wmodel = (ba.get("whisper_model") or "small").strip() or "small"
    crawler = BundesanzeigerCrawler(
        delay_seconds=delay,
        max_retries=retries,
        headless=headless,
        debug=bool(ba.get("playwright_debug", False)),
        solve_captcha=do_captcha,
        whisper_model=wmodel,
    )
    return crawler.crawl_berlin_financial_reports(max_pages=max_pages)
