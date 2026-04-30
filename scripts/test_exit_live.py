"""
Smoke-Test für ExitCrawler mit echten RSS-Feeds.

Usage: python scripts/test_exit_live.py
"""

from __future__ import annotations

from legal_osint_tracker.crawlers.exit_crawler import ExitCrawler


def main() -> None:
    crawler = ExitCrawler()
    events = crawler.fetch(max_items=10)
    print(f"Events gefunden: {len(events)}")
    for e in events[:3]:
        print(f"  {e.company_name} | {e.exit_type} | {e.exit_value_eur} € | Berlin: {e.city}")
        print(f"  Gründer: {e.founders}")
        print(f"  URL: {e.article_url}")


if __name__ == "__main__":
    main()
