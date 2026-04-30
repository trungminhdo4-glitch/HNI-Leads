from legal_osint_tracker.crawlers.captcha_solver import (
    _normalize_whisper_output,
    solve_image_captcha,
)


def test_normalize_digits_german():
    assert _normalize_whisper_output("A B sieben K zwei") == "AB7K2"


def test_normalize_digits_english():
    assert _normalize_whisper_output("A B seven K two") == "AB7K2"


def test_normalize_plain_letters():
    assert _normalize_whisper_output("A B C D E F") == "ABCDEF"


def test_normalize_phonetic_alphabet():
    assert _normalize_whisper_output("Anton Berta sieben Kaufmann zwei") == "AB7K2"


def test_normalize_mixed():
    assert _normalize_whisper_output("a 3 b 7 k") == "A3B7K"


def test_normalize_with_punctuation():
    assert _normalize_whisper_output("A. B. 7. K. 2.") == "AB7K2"


def test_normalize_empty():
    assert _normalize_whisper_output("") == ""


def test_normalize_lowercase():
    assert _normalize_whisper_output("abcdef") == "ABCDEF"


def test_solve_image_captcha_without_tesseract_returns_none():
    out = solve_image_captcha(b"not a png")
    assert out is None
