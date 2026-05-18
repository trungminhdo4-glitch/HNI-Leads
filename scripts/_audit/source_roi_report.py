#!/usr/bin/env python3
"""source_roi_report.py — Tabellarische Source-ROI-Übersicht."""


def main():
    sources = [
        (
            "Handelsregister",
            "Registern",
            "Firmenname, Sitz, Register-Nr.",
            "Hoch (Basis)",
            "Niedrig (o effentlich)",
            "Bereits da",
            "Niedrig",
            "Niedrig",
            "KEEP",
        ),
        (
            "Bundesanzeiger",
            "Finanz-Meldungen",
            "Kapitalerhoehung, GF-Wechsel, Umsatz",
            "Hoch (Scoring)",
            "Niedrig",
            "Bereits da",
            "Mittel",
            "Niedrig",
            "KEEP",
        ),
        (
            "Impressum",
            "Kontakt",
            "Telefon, E-Mail",
            "Hoch (Kontakt)",
            "Niedrig",
            "Bereits da",
            "Niedrig",
            "Niedrig",
            "KEEP",
        ),
        (
            "Negativ-News RSS",
            "Risiko",
            "risk_score, Negativ-Artikel",
            "Mittel (Risiko)",
            "Niedrig (RSS oeffentlich)",
            "Bereits da",
            "Niedrig",
            "Mittel",
            "KEEP",
        ),
        (
            "Baukultur",
            "Grossprojekte",
            "Projektvolumen, Beteiligte",
            "Mittel",
            "Niedrig (static HTML)",
            "Bereits da",
            "Niedrig",
            "Niedrig",
            "KEEP",
        ),
        (
            "Lobbyregister",
            "Interessen",
            "Lobby-Interessen",
            "Niedrig (indirekt)",
            "Niedrig (API)",
            "Bereits da",
            "Niedrig",
            "Hoch",
            "KEEP",
        ),
        (
            "StartupMonitor",
            "Wachstum",
            "Funding-Runden",
            "Niedrig (nur jung)",
            "Niedrig (static)",
            "Bereits da",
            "Niedrig",
            "Hoch",
            "KEEP",
        ),
        (
            "Immobilien-Zeitung RSS",
            "Transaktionen",
            "Deal-Volumen, Asset-Klasse, Bieter",
            "Hoch (direkter IMMO-Bezug)",
            "Niedrig (RSS oeffentlich)",
            "PILOT (Phase 9)",
            "Niedrig",
            "Niedrig",
            "PILOT",
        ),
        (
            "GENIOS (Preview)",
            "Unternehmensprofil",
            "Mitarbeiterzahl, Umsatzklasse",
            "Mittel (Filter nach Groesse)",
            "Mittel (ToS pruefen)",
            "Niedrig",
            "Niedrig",
            "Mittel",
            "REJECT (ToS unklar)",
        ),
        (
            "LinkedIn/XING",
            "Personenprofile",
            "Jobwechsel, Position",
            "Mittel (wenn legal)",
            "Sehr hoch (ToS-Verstoss)",
            "Hoch",
            "Mittel",
            "Mittel",
            "REJECT (ToS)",
        ),
        (
            "SpiderFoot",
            "Viele",
            "Viele (Noise)",
            "Sehr niedrig (kein IMMO-Signal)",
            "Unklar",
            "Hoch",
            "Hoch",
            "Sehr hoch",
            "REJECT",
        ),
        (
            "Recon-ng",
            "Security",
            "Keine IMMO",
            "Keiner",
            "Unklar",
            "Hoch",
            "Hoch",
            "Sehr hoch",
            "REJECT",
        ),
    ]

    print(f"{'SOURCE ROI MATRIX':-^100}")
    print(
        f"{'Quelle':<25} {'Signal':<20} {'Nutzen':<12} {'Legal':<12} {'Aufwand':<10} {'Entscheidung':<12}"
    )
    print("-" * 100)
    for s in sources:
        print(f"{s[0]:<25} {s[1][:19]:<20} {s[3]:<12} {s[4]:<12} {s[5]:<10} {s[8]:<12}")
    print("-" * 100)
    print()
    print("PILOT = In Entwicklung (Phase 9)")
    print("KEEP  = Bereits integriert, laufend")
    print("REJECT = Legal/ToS/ROI zu riskant")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
