from legal_osint_tracker.models.entities import ImpressumData
from legal_osint_tracker.sources.impressum_scraper import hash_personal_field, impressum_for_persistence


def test_hash_personal_field_stable() -> None:
    h = hash_personal_field("  Max Mustermann  ")
    assert h and len(h) == 64
    assert hash_personal_field("Max Mustermann") == h


def test_impressum_for_persistence_clears_plaintext() -> None:
    imp = ImpressumData(
        firmenname="X GmbH",
        ansprechpartner="Erika Muster",
        scrape_erfolgreich=True,
    )
    out = impressum_for_persistence(imp)
    assert out.ansprechpartner is None
    assert out.ansprechpartner_hash == hash_personal_field("Erika Muster")
