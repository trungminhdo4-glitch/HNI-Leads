"""
Klickt einen BA-Publikationslink und untersucht was passiert:
- Aendert sich die URL?
- Erscheint ein Modal/Overlay?
- Wird ein Container befuellt?
"""
import asyncio
import sys

from playwright.async_api import async_playwright

sys.path.insert(0, ".")

# Wie legal_osint_tracker.crawlers.bundesanzeiger: /suche (nicht /suchen2 — dort
# ist name=fulltext oft versteckt, Suche liefert „Keine Angabe“ ohne Treffer).
BA_SEARCH_URL = "https://www.bundesanzeiger.de/pub/de/suche"


async def jahresabschluss_radio_id(page) -> str | None:
    pairs = await page.evaluate(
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
    for rid, txt in pairs or []:
        if "jahresabschl" in (txt or "").lower():
            return rid
    return None


async def try_expand_ba_publication(page) -> None:
    """Wie BundesanzeigerCrawler._try_expand_ba_publication (async)."""
    for txt in (
        "Volltext anzeigen",
        "Dokument anzeigen",
        "Zum Dokument",
        "Jahresabschluss anzeigen",
        "Vollansicht",
        "PDF anzeigen",
    ):
        try:
            g = page.get_by_text(txt, exact=False)
            if await g.count() == 0:
                continue
            await g.first.click(timeout=10000)
            await page.wait_for_timeout(2500)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=20000)
            except Exception:
                pass
            return
        except Exception:
            continue


async def diagnose():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page()

        # 1. Suche laden (domcontentloaded wie im Crawler)
        await page.goto(BA_SEARCH_URL, wait_until="domcontentloaded", timeout=90000)
        print(f"Suchseite geladen: {page.url}")

        # 2. Cookie-Banner wegklicken (falls vorhanden)
        try:
            cookie_btn = page.locator(
                "button:has-text('Akzeptieren'), button:has-text('Alle akzeptieren'), .cc-accept, #onetrust-accept-btn-handler"
            )
            if await cookie_btn.count() > 0:
                await cookie_btn.first.click()
                await page.wait_for_timeout(1000)
                print("Cookie-Banner geschlossen")
        except Exception as e:
            print(f"Cookie-Banner: {e}")

        await page.wait_for_timeout(1200)

        # 3. Suchformular — wie _playwright_search_session (Kategorie Jahresabschluss + Suchen)
        try:
            await page.wait_for_selector('input[name="fulltext"]', state="visible", timeout=30000)
            search_input = page.locator('input[name="fulltext"]').first
            await search_input.fill("Berlin GmbH", timeout=15000)
            jahres_id = await jahresabschluss_radio_id(page)
            if jahres_id:
                await page.evaluate(
                    """id => { const el = document.getElementById(id);
                    if (el) { el.checked = true;
                    el.dispatchEvent(new Event('change', { bubbles: true })); } }""",
                    jahres_id,
                )
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=30000)
                except Exception:
                    pass
                await page.wait_for_timeout(800)
                try:
                    await search_input.fill("Berlin GmbH", timeout=15000)
                except Exception:
                    await page.locator('input[name="fulltext"]').first.fill("Berlin GmbH", timeout=15000)
            try:
                await page.get_by_role("button", name="Suchen", exact=False).first.click(
                    timeout=15000
                )
            except Exception:
                await search_input.press("Enter")
            try:
                await page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
            await page.wait_for_timeout(2500)
            try:
                await page.wait_for_selector("a[href*='panel-publication~link']", timeout=25000)
            except Exception as e:
                print(f"Kein Publikationslink nach Suche: {e}")
            await page.wait_for_timeout(1500)
            print(f"Nach Suche: {page.url}")
        except Exception as e:
            print(f"Suchformular: {e}")

        # 4. Ergebnis-Links finden
        publication_links = page.locator("a[id*='publication']")
        count = await publication_links.count()
        print(f"Gefundene Publikations-Links: {count}")

        if count == 0:
            # Fallback: alle Links in der Ergebnistabelle
            all_links = page.locator("table a, .search-table a, .result a, tr a")
            count = await all_links.count()
            print(f"Fallback - Links in Tabelle: {count}")
            for i in range(min(count, 5)):
                href = await all_links.nth(i).get_attribute("href")
                text = (await all_links.nth(i).text_content() or "").strip()[:60]
                print(f"  Link {i}: text='{text}' href='{href}'")

        # 5. URL VORHER merken
        url_before = page.url

        # 6. Ersten Ergebnis-Link klicken
        # Finde den richtigen Link - bei Wicket sind es oft <a> mit wicket:id
        # Wicket-Publikationslinks (wie in bundesanzeiger.py) + allgemeine Fallbacks
        result_links = page.locator(
            "a[href*='panel-publication~link'], a.result-link, a[id*='row'], td a, .result-container a"
        )
        link_count = await result_links.count()
        print(f"\nResult-Links: {link_count}")
        for i in range(min(link_count, 5)):
            href = await result_links.nth(i).get_attribute("href")
            text = (await result_links.nth(i).text_content() or "").strip()[:80]
            tag = await result_links.nth(i).evaluate("el => el.tagName + '#' + (el.id || '')")
            print(f"  [{i}] {tag}: '{text}' → {href}")

        if link_count > 0:
            print("\nKlicke Link [0]...")
            await result_links.first.click()
            try:
                await page.wait_for_load_state("networkidle", timeout=25000)
            except Exception:
                pass
            await page.wait_for_timeout(2000)
            try:
                await page.wait_for_selector("main, article, table", timeout=15000)
            except Exception:
                pass
            await try_expand_ba_publication(page)

            url_after = page.url
            print(f"URL vorher:  {url_before}")
            print(f"URL nachher: {url_after}")
            print(f"URL geändert: {url_before != url_after}")
        # 7. Pruefe ob Modal/Overlay erschienen ist
        modals = page.locator(
            ".modal, .overlay, .publication-detail, .publication_container, [class*='detail'], [class*='content-area'], [role='dialog'], .document-content, .pub-detail"
        )
        modal_count = await modals.count()
        print(f"\nModals/Overlays/Detail-Container: {modal_count}")
        for i in range(min(modal_count, 3)):
            cls = await modals.nth(i).get_attribute("class")
            vis = await modals.nth(i).is_visible()
            inner_len = len(await modals.nth(i).inner_text() or "")
            print(f"  [{i}] class='{cls}' visible={vis} text_len={inner_len}")

        # 7b. Blocker: Sicherheitsabfrage (ohne Loesung kein Volltext / keine Bilanz im DOM)
        try:
            s = page.locator(".block-sicherheitsabfrage")
            ncap = await s.count()
            if ncap > 0 and await s.first.is_visible():
                t = (await s.first.inner_text() or "").strip()[:200]
                print(f"\n[CAPTCHA] Sicherheitsabfrage sichtbar: {t!r}...")
        except Exception as e:
            print(f"\n[CAPTCHA] Pruefung: {e}")

        # 8. Suche nach Containern die Jahresabschluss-Text enthalten
        print("\n=== Suche nach Finanzdaten-Keywords im DOM ===")
        body_text = await page.locator("body").inner_text()
        keywords = [
            "Bilanzsumme",
            "Eigenkapital",
            "Umsatzerlöse",
            "Jahresabschluss",
            "Aktiva",
            "Passiva",
            "Gewinn",
            "Verlust",
            "Geschäftsführer",
            "Bilanz zum",
            "Gewinn- und Verlustrechnung",
        ]
        for kw in keywords:
            if kw.lower() in body_text.lower():
                idx = body_text.lower().index(kw.lower())
                snippet = (
                    body_text[max(0, idx - 30) : idx + len(kw) + 50]
                    .replace("\n", " ")
                    .strip()
                )
                print(f"  [YES] '{kw}' gefunden: ...{snippet}...")
            else:
                print(f"  [NO]  '{kw}' NICHT im DOM")

        # 9. Speichere den aktuellen DOM-Zustand
        html = await page.content()
        p = "scripts/debug_ba_after_click.html"
        with open(p, "w", encoding="utf-8", errors="replace") as f:
            f.write(html)
        print(f"\nDOM nach Klick gespeichert: {p} ({len(html)} bytes)")

        # 10. Alle sichtbaren Container mit > 500 Zeichen Text
        print("\n=== Große sichtbare Container (>500 Zeichen) ===")
        containers = page.locator("div, article, section, main")
        c_count = await containers.count()
        big_containers: list[dict] = []
        n_check = min(c_count, 200)
        for i in range(n_check):
            try:
                el = containers.nth(i)
                if not await el.is_visible():
                    continue
                text = (await el.inner_text() or "").strip()
                if len(text) > 500:
                    cls = (await el.get_attribute("class")) or ""
                    el_id = (await el.get_attribute("id")) or ""
                    tag = await el.evaluate("el => el.tagName")
                    big_containers.append(
                        {
                            "tag": tag,
                            "id": el_id,
                            "class": cls[:80],
                            "text_len": len(text),
                            "preview": text[:150].replace("\n", " "),
                        }
                    )
            except Exception:
                pass

        big_containers.sort(key=lambda x: x["text_len"])
        for c in big_containers[:10]:
            print(
                f"  {c['tag']}#{c['id']} .{c['class'][:40]} ({c['text_len']} chars)"
            )
            print(f"    Preview: {c['preview'][:100]}...")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(diagnose())
