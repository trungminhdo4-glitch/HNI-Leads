from export_to_sheets import _index_by_register, _row_to_sheet_row


def test_row_to_sheet_row_maps_score_json() -> None:
    row = {
        "firmenname": "Alpha GmbH",
        "geschaeftsfuehrer": "Max Mustermann",
        "rechtsform": "GmbH",
        "sitz": "Berlin",
        "register_nr": "HRB 123 B",
        "liquidity_score": 0.73,
        "liquidity_score_json": (
            '{"kapitalerhoehung_detected": true, "kapitalerhoehung_summe": 500000, '
            '"gesellschafterwechsel_detected": false, "anzahl_meldungen_12m": 2, '
            '"letzte_aktivitaet":"2026-04-01"}'
        ),
        "quelle_url": "https://example.test",
        "entdeckt_am": "2026-04-27T10:00:00+00:00",
        "zuletzt_aktualisiert": "2026-04-27T11:00:00+00:00",
    }
    out = _row_to_sheet_row(row)
    assert out[0] == "Alpha GmbH"
    assert out[5] == 0.73
    assert out[6] == "Ja (500000)"
    assert out[7] == "Nein"
    assert out[8] == 2


def test_index_by_register_uses_fifth_column() -> None:
    rows = [
        ["A", "", "", "", "HRB 1 B"],
        ["B", "", "", "", "HRB 2 B"],
    ]
    out = _index_by_register(rows)
    assert out["HRB 1 B"] == 2
    assert out["HRB 2 B"] == 3
