from legal_osint_tracker.models.company_key import company_register_key


def test_register_nr_trimmed():
    assert company_register_key("  HRB 1  ", "X", "Berlin") == "HRB 1"


def test_syn_fallback_stable():
    a = company_register_key(None, "Acme GmbH", "Berlin")
    b = company_register_key("", "Acme GmbH", "Berlin")
    assert a == b
    assert a.startswith("SYN-")


def test_syn_differs_by_sitz():
    assert company_register_key(None, "Acme GmbH", "Berlin") != company_register_key(
        None, "Acme GmbH", "Hamburg"
    )
