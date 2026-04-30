"""
CAPTCHA-Struktur Bundesanzeiger — nur Diagnose (keine Aenderungen an bundesanzeiger.py).

Suchablauf entspricht dem Crawler (/suche, fulltext, Jahresabschluss, Suchen),
damit die CAPTCHA-Seite zuverlaessig erreicht wird. td a-Fallback wie im User-Snippet.
"""
import asyncio
import os
import sys

from playwright.async_api import async_playwright

sys.path.insert(0, ".")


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


async def diagnose_captcha():
    headless = os.environ.get("BA_CAPTCHA_DIAG_HEADLESS", "").lower() in (
        "1",
        "true",
        "yes",
    )
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=headless)
        page = await browser.new_page()

        # 1. Suche laden (wie echter Crawler: domcontentloaded, /suche)
        await page.goto(
            "https://www.bundesanzeiger.de/pub/de/suche",
            wait_until="domcontentloaded",
            timeout=90000,
        )

        # 2. Cookie-Banner
        try:
            btn = page.locator(
                "button:has-text('Akzeptieren'), .cc-accept, #onetrust-accept-btn-handler"
            )
            if await btn.count() > 0:
                await btn.first.click()
                await page.wait_for_timeout(1000)
        except Exception:
            pass

        await page.wait_for_timeout(1200)

        # 3. Suche ausloesen (wie Crawler: Text + optional Jahresabschluss + Suchen)
        try:
            await page.wait_for_selector(
                'input[name="fulltext"]', state="visible", timeout=30000
            )
            ft = page.locator('input[name="fulltext"]').first
            await ft.fill("Berlin GmbH", timeout=15000)
            jid = await jahresabschluss_radio_id(page)
            if jid:
                await page.evaluate(
                    """id => { const el = document.getElementById(id);
                    if (el) { el.checked = true;
                    el.dispatchEvent(new Event('change', { bubbles: true })); } }""",
                    jid,
                )
                await page.wait_for_timeout(800)
                await ft.fill("Berlin GmbH", timeout=15000)
            try:
                await page.get_by_role("button", name="Suchen", exact=False).first.click(
                    timeout=15000
                )
            except Exception:
                await ft.press("Enter")
            try:
                await page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
            await page.wait_for_timeout(2500)
            try:
                await page.wait_for_selector(
                    "a[href*='panel-publication~link']", timeout=25000
                )
            except Exception:
                pass
            await page.wait_for_timeout(1500)
        except Exception as e:
            print(f"Suche fehlgeschlagen: {e}")
            await browser.close()
            return

        print(f"Suchergebnis-URL: {page.url}")

        # 4. Ersten Jahresabschluss-Link klicken (td a wie User; Fallback Wicket-Link)
        result_links = page.locator("td a")
        count = await result_links.count()
        print(f"Ergebnis-Links (td a): {count}")
        if count == 0:
            result_links = page.locator("a[href*='panel-publication~link']")
            count = await result_links.count()
            print(f"Ergebnis-Links (panel-publication): {count}")
        if count == 0:
            print("KEINE LINKS GEFUNDEN")
            await browser.close()
            return

        await result_links.first.click()
        try:
            await page.wait_for_load_state("networkidle", timeout=25000)
        except Exception:
            pass
        await page.wait_for_timeout(3000)
        print(f"Detail-URL: {page.url}")

        # 5. CAPTCHA-Bereich analysieren
        print("\n=== CAPTCHA-DOM-Analyse ===")

        captcha_selectors = [
            ".block-sicherheitsabfrage",
            "[class*='captcha']",
            "[class*='sicherheit']",
            "[id*='captcha']",
            "form:has(img)",
        ]
        for sel in captcha_selectors:
            els = page.locator(sel)
            c = await els.count()
            if c > 0:
                html = await els.first.inner_html()
                print(f"\n--- Selektor: {sel} (count={c}) ---")
                print(html[:3000])

        print("\n=== CAPTCHA-Bilder ===")
        images = page.locator("img")
        img_count = await images.count()
        for i in range(img_count):
            img = images.nth(i)
            src = await img.get_attribute("src") or ""
            alt = await img.get_attribute("alt") or ""
            cls = await img.get_attribute("class") or ""
            parent_cls = await img.evaluate(
                "el => el.parentElement?.className || ''"
            )
            width = await img.evaluate("el => el.naturalWidth || el.width || 0")
            height = await img.evaluate("el => el.naturalHeight || el.height || 0")
            is_visible = await img.is_visible()
            if is_visible and 50 < width < 500:
                print(
                    f"  IMG[{i}]: src={src[:120]} alt='{alt}' class='{cls}' parent='{parent_cls}' {width}x{height}"
                )
                try:
                    await img.screenshot(path=f"scripts/captcha_image_{i}.png")
                    print(f"    -> Screenshot gespeichert: scripts/captcha_image_{i}.png")
                except Exception:
                    pass

        print("\n=== Audio-CAPTCHA ===")
        audio_selectors = [
            "a:has-text('anhoeren'), a:has-text('anhören')",
            "button:has-text('anhoeren'), button:has-text('anhören')",
            "a[href*='audio'], a[href*='sound'], a[href*='wav'], a[href*='mp3']",
            "audio",
            "source[type*='audio']",
            "[class*='audio']",
            "[id*='audio']",
            "a:has-text('vorlesen')",
        ]
        for sel in audio_selectors:
            els = page.locator(sel)
            c = await els.count()
            if c > 0:
                for j in range(c):
                    el = els.nth(j)
                    tag = await el.evaluate("el => el.tagName")
                    href = await el.get_attribute("href") or ""
                    text = (await el.text_content() or "").strip()[:100]
                    onclick = await el.get_attribute("onclick") or ""
                    print(
                        f"  {sel} [{j}]: <{tag}> text='{text}' href='{href[:120]}' onclick='{onclick[:120]}'"
                    )

        print("\n=== CAPTCHA-Eingabefeld ===")
        inputs = page.locator(
            "input[type='text'], input:not([type='hidden']):not([type='submit'])"
        )
        input_count = await inputs.count()
        for i in range(input_count):
            inp = inputs.nth(i)
            if await inp.is_visible():
                name = await inp.get_attribute("name") or ""
                inp_id = await inp.get_attribute("id") or ""
                placeholder = await inp.get_attribute("placeholder") or ""
                parent = await inp.evaluate(
                    "el => el.parentElement?.className || ''"
                )
                print(
                    f"  INPUT[{i}]: name='{name}' id='{inp_id}' placeholder='{placeholder}' parent='{parent}'"
                )

        print("\n=== CAPTCHA-Submit ===")
        submits = page.locator(
            "input[type='submit'], button[type='submit'], button:has-text('Abschicken')"
        )
        sub_count = await submits.count()
        for i in range(sub_count):
            sub = submits.nth(i)
            if await sub.is_visible():
                val = await sub.get_attribute("value") or ""
                text = (await sub.text_content() or "").strip()
                sub_id = await sub.get_attribute("id") or ""
                print(
                    f"  SUBMIT[{i}]: value='{val}' text='{text}' id='{sub_id}'"
                )

        # HTML der CAPTCHA-Seite VOR Audio-Klick (nach anhoeren navigiert Chromium oft zu Minimal-HTML)
        html_before = await page.content()
        with open("scripts/debug_captcha_page.html", "w", encoding="utf-8") as f:
            f.write(html_before)
        print(
            f"\nCAPTCHA-Seite HTML (vor Audio): scripts/debug_captcha_page.html ({len(html_before)} bytes)"
        )
        await page.screenshot(
            path="scripts/captcha_full_page.png", full_page=False
        )
        print("Viewport-Screenshot (vor Audio): scripts/captcha_full_page.png")

        print("\n=== Versuche Audio-CAPTCHA zu triggern ===")
        audio_urls: list[str] = []

        def capture_audio(response):
            ct = response.headers.get("content-type", "")
            url = response.url
            if "audio" in ct or url.endswith((".wav", ".mp3", ".ogg")):
                audio_urls.append(url)
                print(f"  AUDIO Response: {response.url} ({ct})")

        page.on("response", capture_audio)

        audio_link = page.locator(
            "a:has-text('anhoeren'), a:has-text('anhören'), a:has-text('vorlesen'), [class*='audio'] a"
        )
        if await audio_link.count() > 0:
            print("  Klicke Audio-Link...")
            await audio_link.first.click()
            await page.wait_for_timeout(3000)

            if audio_urls:
                print(f"  Audio-URL gefunden: {audio_urls[0]}")
                try:
                    resp = await page.request.get(audio_urls[0])
                    body = await resp.body()
                    with open("scripts/captcha_audio.wav", "wb") as f:
                        f.write(body)
                    print(
                        f"  Audio gespeichert: scripts/captcha_audio.wav ({len(body)} bytes)"
                    )
                except Exception as e:
                    print(f"  Audio-Download fehlgeschlagen: {e}")
            else:
                print("  Kein Audio-Response gefangen")

                audio_els = page.locator("audio, audio source")
                ac = await audio_els.count()
                if ac > 0:
                    for ai in range(ac):
                        src = await audio_els.nth(ai).get_attribute("src") or ""
                        print(f"  <audio> src: {src}")
        else:
            print("  Kein Audio-Link gefunden")

        html_after = await page.content()
        with open("scripts/debug_captcha_after_audio.html", "w", encoding="utf-8") as f:
            f.write(html_after)
        print(
            f"DOM nach Audio-Klick: scripts/debug_captcha_after_audio.html ({len(html_after)} bytes)"
        )

        await browser.close()


if __name__ == "__main__":
    asyncio.run(diagnose_captcha())
