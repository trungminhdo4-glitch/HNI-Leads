# Datenverarbeitung (HNI-Leads)

## Geschäftliche Kontaktdaten (Telefon, E-Mail)

Telefonnummern und E-Mail-Adressen aus Impressen und öffentlichen Unternehmensseiten werden als **geschäftliche Kontaktdaten** behandelt (Erreichbarkeit des Unternehmens, nicht primär als personenbezogene Kernidentifikation). Rechtsgrundlage in der Regel **berechtigtes Interesse** (Art. 6 Abs. 1 lit. f DSGVO) für Markt- und Anreicherungszwecke aus öffentlich zugänglichen Quellen, vorbehaltlich projektspezifischer Auftragsdatenverarbeitung und Weisungen.

## Namen von Ansprechpartnern (Impressum)

Vor der Speicherung in **SQLite** oder **Kùzu** wird der Freitext **Ansprechpartner** durch einen **SHA-256-Hash** ersetzt (`ansprechpartner_hash`); der Klartext wird nicht persistiert. Verarbeitung erfolgt über `hash_personal_field` / `impressum_for_persistence` in `legal_osint_tracker/sources/impressum_scraper.py`.

## Do-Not-Contact / Widerspruch (Art. 21 DSGVO)

Widersprüche werden in `data/suppression_list.json` erfasst (gitignored, nur lokal; Format siehe Docstring in `legal_osint_tracker/suppression.py`). Jeder Export-Pfad (`batch_upsert_hni_to_sheet`, Legacy-Export, OLF-Export, Kuzu-Lead-Sync `_sync_kuzu_leads_into_worksheet` inkl. GF-Namen, Personen-Leads-Export `export_person_leads`) filtert gegen diese Liste, **bevor** Sheet-I/O stattfindet. Bereits früher exportierte Sheet-Zeilen werden nicht automatisch entfernt — Entfernung ist eine Owner-Aktion. Jedes gesetzte Feld eines Eintrags (Name, Firma, Register-Nr., E-Mail, Telefon) blockt eigenständig; Telefonnummern werden auf die nationale Rufnummer normalisiert (+49 ≙ 0). Fail-Policy: fehlende Datei = leere Liste; unlesbare Datei = Abbruch des Exports (fail-closed). Logs enthalten nur Zähler, nie die unterdrückten Identitäten.
