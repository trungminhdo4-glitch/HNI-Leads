"""Tests für Geschäftsführer-Klarnamen aus HR-Volltext (ohne Vertretungs-Boilerplate)."""

from __future__ import annotations

from legal_osint_tracker.sources.handelsregister_client import (
    _extract_geschaeftsfuehrer,
    parse_structured_register_html,
)


def test_extract_typical_gf_header_with_city_and_birth() -> None:
    t = (
        "Geschäftsführer: Müller, Hans, Berlin, *01.01.1970, einzelvertretungsberechtigt mit der Befugnis …"
    )
    assert _extract_geschaeftsfuehrer(t) == "Müller, Hans"


def test_extract_bestellt_mustermann() -> None:
    t = "bestellt: Mustermann, Eva Maria, Hamburg"
    assert _extract_geschaeftsfuehrer(t) == "Mustermann, Eva Maria"


def test_extract_multiple_with_semicolon() -> None:
    t = "Geschäftsführer: Müller, Hans; Schmidt, Eva"
    out = _extract_geschaeftsfuehrer(t)
    assert out is not None
    assert "Müller, Hans" in out
    assert "Schmidt, Eva" in out


def test_extract_boilerplate_only_returns_none() -> None:
    t = (
        "bestellt, so vertritt er die Gesellschaft allein. Sind mehrere Geschäftsführer bestellt, "
        "wird die Gesellschaft gemeinschaftlich durch zwei Geschäftsführer vertreten."
    )
    assert _extract_geschaeftsfuehrer(t) is None


def test_extract_empty_returns_none() -> None:
    assert _extract_geschaeftsfuehrer("") is None
    assert _extract_geschaeftsfuehrer("   ") is None


def test_extract_si_pipe_vorname_nachname_geburtsdatum() -> None:
    t = (
        "… | 3 | Monique | Störmer | 1977-03-19 | 017 | Berlin | "
        "Ist ein Geschäftsführer bestellt, so vertritt er die Gesellschaft …"
    )
    out = _extract_geschaeftsfuehrer(t)
    assert out is not None
    assert "Störmer" in out
    assert "Monique" in out
    assert "vertritt" not in (out or "").lower()


def test_parse_structured_html_two_names() -> None:
    html = """<html><body>
    <div>Geschäftsführer: Müller, Hans; Schmidt, Eva</div>
    <p>Unternehmensgegenstand: Vermietung von Büroflächen.</p>
    <span>Stammkapital: 25.000,00 EUR</span>
    </body></html>"""
    d = parse_structured_register_html(html)
    assert d["geschaeftsfuehrer"]
    assert "Müller, Hans" in (d["geschaeftsfuehrer"] or "")
    assert "Schmidt, Eva" in (d["geschaeftsfuehrer"] or "")
    assert "vertritt er" not in (d["geschaeftsfuehrer"] or "").lower()
    assert d["stammkapital_eur"] == 25000.0
