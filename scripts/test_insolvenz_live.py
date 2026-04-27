"""Live-Sniffing: Spalten von insol_proc_scr (nicht pytest).

Bei SSL-/Portal-Fehlern siehe Log; Spaltennamen der Rohsuche sind im Paket dokumentiert:
scrape_date, registry, url, href, scraped_html (optional).
"""

from __future__ import annotations

import datetime

from InsolvencyAnnouncementsGer import insol_proc_scr

date_from = (datetime.date.today() - datetime.timedelta(days=14)).strftime("%d.%m.%Y")

df = insol_proc_scr(
    reg=["HRB"],
    state="Berlin",
    date_from=date_from,
    date_to="",
    search_type="unlimited",
    scrape_html=False,
)
if df is not None and not df.empty:
    print("Spalten:", df.columns.tolist())
    print(df.head(3).to_string())
else:
    print("Kein Ergebnis oder leerer DataFrame")
