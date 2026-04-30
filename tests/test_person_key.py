from legal_osint_tracker.models.person_key import person_node_id


def test_person_deduplication_max_mueller_variants():
    assert person_node_id("Max Müller") == person_node_id("Müller, Max")
