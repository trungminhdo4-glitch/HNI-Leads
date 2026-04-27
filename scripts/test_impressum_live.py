"""Live-Test ImpressumScraper (Netzwerk)."""

from legal_osint_tracker.sources.impressum_scraper import ImpressumScraper


def main() -> None:
    scraper = ImpressumScraper()

    test_cases = [
        ("Vonovia SE", "https://www.vonovia.de"),
        ("Zalando SE", "https://www.zalando.de"),
        ("Unbekannte Firma XYZ GmbH", None),
    ]

    for name, website in test_cases:
        result = scraper.find_and_scrape(name, website)
        print(f"\n{name}:")
        print(f"  scrape_erfolgreich: {result.scrape_erfolgreich}")
        print(f"  telefon:            {result.telefon}")
        print(f"  email:              {result.email}")
        print(f"  ansprechpartner:    {result.ansprechpartner}")
        print(f"  impressum_url:      {result.impressum_url}")
        print(f"  fehler:             {result.fehler}")


if __name__ == "__main__":
    main()
