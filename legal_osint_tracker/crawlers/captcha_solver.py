"""
Automatisierter CAPTCHA-Solver für den Bundesanzeiger.
Primär: Audio-CAPTCHA via Whisper (Speech-to-Text).
Fallback: Bild-CAPTCHA via Tesseract OCR.
"""

import logging
import os
import re
import tempfile
from collections import Counter
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)


def _whisper_root() -> Path:
    """Root for Whisper / Hugging Face caches (env WHISPER_CACHE_ROOT or ~/.cache/whisper)."""
    raw = (os.environ.get("WHISPER_CACHE_ROOT") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.home() / ".cache" / "whisper").expanduser().resolve()


def _hf_hub_cache_dir() -> Path:
    """HF hub cache directory (env HF_HUB_CACHE or under whisper root)."""
    raw = (os.environ.get("HF_HUB_CACHE") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return _whisper_root() / "huggingface" / "hub"


def _faster_whisper_download_root() -> Path:
    return _whisper_root() / "faster_whisper"


def _openai_whisper_download_root() -> Path:
    return _whisper_root() / "openai_whisper_models"


def _whisper_cache_setup() -> Path:
    """Ensures cache dirs exist; sets HF_HUB_CACHE if unset. Returns faster-whisper download_root."""
    whisper_root = _whisper_root()
    whisper_root.mkdir(parents=True, exist_ok=True)
    hub = _hf_hub_cache_dir()
    hub.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("HF_HUB_CACHE"):
        os.environ["HF_HUB_CACHE"] = str(hub)
    fw = _faster_whisper_download_root()
    fw.mkdir(parents=True, exist_ok=True)
    oa = _openai_whisper_download_root()
    oa.mkdir(parents=True, exist_ok=True)
    return fw


# —— Audio-Solver (Whisper) ——————————————————————————————————

_WORD_TO_DIGIT: dict[str, str] = {
    "null": "0",
    "eins": "1",
    "zwei": "2",
    "drei": "3",
    "vier": "4",
    "fünf": "5",
    "sechs": "6",
    "sieben": "7",
    "acht": "8",
    "neun": "9",
    "zero": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
}

_PHONETIC_MAP: dict[str, str] = {
    "anton": "A",
    "berta": "B",
    "cäsar": "C",
    "caesar": "C",
    "dora": "D",
    "emil": "E",
    "friedrich": "F",
    "gustav": "G",
    "heinrich": "H",
    "ida": "I",
    "julius": "J",
    "kaufmann": "K",
    "ludwig": "L",
    "martha": "M",
    "nordpol": "N",
    "otto": "O",
    "paula": "P",
    "quelle": "Q",
    "richard": "R",
    "samuel": "S",
    "siegfried": "S",
    "theodor": "T",
    "ulrich": "U",
    "viktor": "V",
    "wilhelm": "W",
    "xanthippe": "X",
    "ypsilon": "Y",
    "zacharias": "Z",
    "zeppelin": "Z",
}


def _normalize_whisper_output(raw: str) -> str:
    text = (raw or "").strip().lower()

    for word, letter in sorted(_PHONETIC_MAP.items(), key=lambda x: -len(x[0])):
        text = text.replace(word, letter)

    for word, digit in _WORD_TO_DIGIT.items():
        text = re.sub(rf"\b{re.escape(word)}\b", digit, text)

    solution = re.sub(r"[^a-z0-9]", "", text, flags=re.IGNORECASE)
    return solution.upper()


def solve_audio_captcha(
    wav_bytes: bytes, model_name: str = "small", *, fp16: bool | None = None
) -> Optional[str]:
    fw_root = _whisper_cache_setup()
    results: list[str] = []

    # 1) faster-whisper (CTranslate2, kein PyTorch; empfohlen)
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        log.debug("faster-whisper nicht verfügbar")
    else:
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                f.write(wav_bytes)
                tmp_path = Path(f.name)
            model = WhisperModel(
                model_name,
                device="cpu",
                compute_type="int8",
                download_root=str(fw_root),
            )

            # Strategie 1: auto language
            segments1, info1 = model.transcribe(str(tmp_path))
            raw1 = " ".join(seg.text for seg in segments1)
            sol1 = _normalize_whisper_output(raw1)
            lang1 = getattr(info1, "language", None)
            prob1 = float(getattr(info1, "language_probability", 0.0) or 0.0)
            log.info(
                "Strategie 1 (%s/auto): raw=%r -> %s (lang=%r %.0f%%)",
                model_name,
                raw1,
                sol1,
                lang1,
                prob1 * 100.0,
            )
            if 4 <= len(sol1) <= 8:
                results.append(sol1)

            # Strategie 2: prompt bias
            segments2, _info2 = model.transcribe(
                str(tmp_path),
                initial_prompt="Die Zeichen sind: A, B, C, 1, 2, 3.",
            )
            raw2 = " ".join(seg.text for seg in segments2)
            sol2 = _normalize_whisper_output(raw2)
            log.info("Strategie 2 (%s/prompt): raw=%r -> %s", model_name, raw2, sol2)
            if 4 <= len(sol2) <= 8:
                results.append(sol2)

            # Strategie 3: language=en (BA-Audio wird oft so erkannt)
            segments3, _info3 = model.transcribe(str(tmp_path), language="en")
            raw3 = " ".join(seg.text for seg in segments3)
            sol3 = _normalize_whisper_output(raw3)
            log.info("Strategie 3 (%s/en): raw=%r -> %s", model_name, raw3, sol3)
            if 4 <= len(sol3) <= 8:
                results.append(sol3)

            # Strategie 4: base als Kontrollstimme bei small/anderen Modellen
            if model_name != "base":
                model_base = WhisperModel(
                    "base",
                    device="cpu",
                    compute_type="int8",
                    download_root=str(fw_root),
                )
                segments4, _info4 = model_base.transcribe(str(tmp_path))
                raw4 = " ".join(seg.text for seg in segments4)
                sol4 = _normalize_whisper_output(raw4)
                log.info("Strategie 4 (base/auto): raw=%r -> %s", raw4, sol4)
                if 4 <= len(sol4) <= 8:
                    results.append(sol4)
        except Exception as e:
            log.warning("faster-whisper Fehler: %s", e)
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
    if results:
        counts = Counter(results)
        best, best_count = counts.most_common(1)[0]
        log.info(
            "Audio-Voting: %s (Stimmen: %d/%d, alle: %s)",
            best,
            best_count,
            len(results),
            dict(counts),
        )
        if best_count >= 2:
            log.info("Konsens-Lösung: %s (%d von %d Strategien einig)", best, best_count, len(results))
            return best
        log.warning("Kein Konsens, nehme erste Lösung: %s", results[0])
        return results[0]

    # 2) openai-whisper (benötigt PyTorch)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(wav_bytes)
        tmp_path_oa = Path(f.name)
    try:
        import torch
        import whisper
    except ImportError:
        log.warning(
            "Weder faster-whisper noch openai-whisper: pip install faster-whisper"
            "  oder: pip install openai-whisper"
        )
        tmp_path_oa.unlink(missing_ok=True)
        return None
    try:
        if fp16 is None:
            fp16 = bool(torch.cuda.is_available())
        oa_root = str(_openai_whisper_download_root())
        oa_model = whisper.load_model(model_name, download_root=oa_root)
        oa_results: list[str] = []
        for idx, kwargs in enumerate(
            (
                {},
                {"initial_prompt": "Die Zeichen sind: A, B, C, 1, 2, 3."},
                {"language": "en"},
            ),
            start=1,
        ):
            result = oa_model.transcribe(
                str(tmp_path_oa),
                fp16=fp16,
                **kwargs,
            )
            raw_text = (result or {}).get("text", "")
            solution = _normalize_whisper_output(raw_text)
            log.info("Whisper (openai) Strategie %d raw=%r -> %s", idx, raw_text, solution)
            if 4 <= len(solution) <= 8:
                oa_results.append(solution)
        if oa_results:
            counts = Counter(oa_results)
            best, best_count = counts.most_common(1)[0]
            log.info(
                "Audio-Voting (openai): %s (Stimmen: %d/%d, alle: %s)",
                best,
                best_count,
                len(oa_results),
                dict(counts),
            )
            if best_count >= 2:
                return best
            return oa_results[0]
        return None
    except Exception as e:
        log.error("openai-whisper Fehler: %s", e)
        return None
    finally:
        tmp_path_oa.unlink(missing_ok=True)


# —— Bild-Solver (Tesseract OCR) ————————————————————————


def solve_image_captcha(image_bytes: bytes) -> Optional[str]:
    try:
        import cv2
        import numpy as np
        import pytesseract
    except ImportError:
        log.warning("pytesseract/opencv/numpy nicht installiert")
        return None

    try:
        tess_win = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
        if tess_win.is_file():
            pytesseract.pytesseract.tesseract_cmd = str(tess_win)
        arr = np.frombuffer(image_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            log.error("Konnte CAPTCHA-Bild nicht dekodieren")
            return None

        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        scale = 3
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        _, binary = cv2.threshold(gray, 180, 255, cv2.THRESH_BINARY)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
        binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)

        config = (
            "--psm 7 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        )
        raw = pytesseract.image_to_string(binary, config=config).strip()
        log.info("Tesseract raw: %r", raw)

        solution = re.sub(r"[^A-Z0-9]", "", raw.upper())

        if len(solution) < 4 or len(solution) > 8:
            log.warning("Unplausible OCR-Lösung: %r (Länge %d)", solution, len(solution))
            return None

        return solution
    except Exception as e:
        log.error("OCR-Fehler: %s", e)
        return None
