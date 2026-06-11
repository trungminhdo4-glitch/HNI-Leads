# Datenverarbeitung (HNI-Leads)

## Geschäftliche Kontaktdaten (Telefon, E-Mail)

Telefonnummern und E-Mail-Adressen aus Impressen und öffentlichen Unternehmensseiten werden als **geschäftliche Kontaktdaten** behandelt (Erreichbarkeit des Unternehmens, nicht primär als personenbezogene Kernidentifikation). Rechtsgrundlage in der Regel **berechtigtes Interesse** (Art. 6 Abs. 1 lit. f DSGVO) für Markt- und Anreicherungszwecke aus öffentlich zugänglichen Quellen, vorbehaltlich projektspezifischer Auftragsdatenverarbeitung und Weisungen.

## Namen von Ansprechpartnern (Impressum)

Vor der Speicherung in **SQLite** oder **Kùzu** wird der Freitext **Ansprechpartner** durch einen **SHA-256-Hash** ersetzt (`ansprechpartner_hash`); der Klartext wird nicht persistiert. Verarbeitung erfolgt über `hash_personal_field` / `impressum_for_persistence` in `legal_osint_tracker/sources/impressum_scraper.py`.
