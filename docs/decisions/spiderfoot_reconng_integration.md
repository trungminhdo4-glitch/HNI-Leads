# Entscheidung: SpiderFoot & Recon-ng Integration
Datum: 2026-05-18 | Phase 10 | Status: **FINAL — REJECT for both**

## Kurzfazit
SpiderFoot und Recon-ng sind leistungsfaehige OSINT-Frameworks — aber fuer **deutsche Immobilien-HNI-Recherche** ungeeignet. Beide liefern keine Felder, die unsere Pipeline nicht bereits aus Handelsregister, Bundesanzeiger, Impressum und RSS-Quellen extrahiert. Eine Integration wuerde nur Komplexitaet erhoehen, ohne ROI.

---

## SpiderFoot Modul-ROI-Analyse

SpiderFoot hat >200 Module. Nur 7 haben ueberhaupt theoretischen Bezug zu Firmenrecherche:

| Modul | Datenfelder | Nutzen für HNI | Legal/ToS | Was wir schon haben | Entscheidung |
|---|---|---|---|---|---|
| `sfp_whois` | Domain-Inhaber, Registrierungsdatum | Niedrig — Domain-Inhaber ≠ Geschaeftsfuehrer | Mittel (WHOIS-Abfragen) | Handelsregister GF, Impressum | **REJECT** |
| `sfp_googlesearch` | Presse-Artikel, Firmen-Erwaehnungen | Niedrig — reine Google-Suche, Noise | Niedrig | Negativ-News RSS (5 Quellen, gezielt) | **REJECT** |
| `sfp_bingsearch` | Wie googlesearch, Bing | Niedrig | Niedrig | Negativ-News RSS | **REJECT** |
| `sfp_dns` | DNS-Eintraege, Subdomains | Sehr niedrig — kein Lead-Signal | Niedrig | Nicht relevant fuer HNI | **REJECT** |
| `sfp_shodan` | Offene Ports, Technologie-Stack | Null — rein technisch | Mittel (API-Key) | Nicht relevant | **REJECT** |
| `sfp_pgp` | PGP-Keys, E-Mail-Adressen | Sehr niedrig — <0.1% der Firmen | Niedrig | Impressum-E-Mail | **REJECT** |
| `sfp_otx` | Threat Intelligence | Null — Cybersecurity | Niedrig (API) | Nicht relevant | **REJECT** |

**Fazit SpiderFoot**: 0 von 7 Modulen liefern neue Felder fuer deutsche Immobilien-HNIs. Alle Daten sind entweder irrelevant (DNS, Shodan), redundant (Google Search vs. Negativ-News RSS) oder minderwertig (WHOIS vs. Handelsregister GF).

### Konkretes Beispiel
- `sfp_whois` findet: "Domain registry@example.com, registered 2019"
- Unsere Pipeline findet: "Geschaeftsfuehrer: Hans Mueller, HRB 12345 B" (Handelsregister, amtlich)
- WHOIS ist kein Ersatz fuer Handelsregister — Domain-Inhaber kann Webmaster sein, nicht GF.

---

## Recon-ng Workflow-ROI-Analyse

Recon-ng ist ein CLI-Framework mit Fokus auf internationale Tech-/Startup-Daten. Keine deutschen Register:

| Modul / Workflow | Datenfelder | Nutzen für HNI | Legal/ToS | Was wir schon haben | Entscheidung |
|---|---|---|---|---|---|
| `recon/companies-contacts/crunchbase` | Startup-Daten (US/Global) | Sehr niedrig — kein DE-Fokus, meist Tech | Mittel (API-ToS) | StartupMonitor Crawler (DE-spezifisch) | **REJECT** |
| `recon/domains-hosts/bing_domain_web` | Bing-Suchergebnisse zu Domain | Niedrig — redundante Web-Suche | Niedrig | Negativ-News RSS (gezielter) | **REJECT** |
| `recon/companies-domains/censys` | Zertifikate, technische Infrastruktur | Null — kein Lead-Signal | Mittel (API) | Nicht relevant | **REJECT** |

**Fazit Recon-ng**: Kein Modul liefert deutsche Handelsregister-, Bundesanzeiger- oder Immobilien-Daten. Fokus liegt auf US/Global-Tech. 0 ROI fuer unser Projekt.

---

## Entscheidung

| Tool | Entscheidung | Begruendung |
|---|---|---|
| **SpiderFoot** | **REJECT** | 0/7 Modulen liefern neue Lead-Felder. WHOIS < Handelsregister. Google Search < Negativ-News RSS. |
| **Recon-ng** | **REJECT** | Kein einziges Modul fuer deutsche Register/Immobilien. Internationaler Tech-Fokus. |

### Warum nicht mal als SANDBOX?
- Sandbox bedeutet: Code + Tests + Audit + Wartung. Das kostet Entwicklungszeit.
- ROI-Schwelle: <0.5 neue Felder pro Firma = REJECT.
- Beide Tools liegen bei **0.0 neuen Feldern pro Firma** (alle Daten sind redundant).
- Eine Sandbox ohne Mehrwert ist **tote Codezeile** — die verrottet und wird nie genutzt.

---

## Was stattdessen gebaut werden sollte (Phase 10)

Statt SpiderFoot/Recon-ng **empfehle ich**:

1. **Immobilien-Transaktions-Crawler** — PropertyEU/Thomas Daily RSS (wenn stabiler Endpunkt gefunden wird)
2. **risk_score Pipeline-Test** — End-to-End mit `--include-negative-news` ausfuehren, um Beweisluecke zu schliessen
3. **GF-Netzwerk-Erweiterung** — Graph-Fallback auf SQLite um Mehr-Hop-Traversal erweitern
4. **Impressum-Backfill-Batch** — run_impressum_backfill.py ueber Nacht laufen lassen fuer Telefon-Quote

---

## Akzeptanzkriterien

- [x] SpiderFoot Modul-ROI-Tabelle erstellt (7 Module analysiert)
- [x] Recon-ng Workflow-ROI-Tabelle erstellt (3 Module analysiert)
- [x] Entscheidungsdokument geschrieben
- [x] Keine Integration erfolgt (REJECT fuer beide)
- [x] Keine neuen Abhaengigkeiten installiert
- [x] Klare Begruendung fuer REJECT dokumentiert

## Stop/Go

**GO** — Ohne SpiderFoot/Recon-ng. Basis stabil. Phase 10 sollte existierende Quellen optimieren, nicht toten Code importieren.
