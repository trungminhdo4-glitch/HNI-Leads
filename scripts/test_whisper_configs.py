import os
import sys
from pathlib import Path

sys.path.insert(0, ".")

# Modelle/Downloads auf D: (C: HF-Cache war hier mit ~0 Byte frei → Download scheitert)
os.environ.setdefault("HF_HUB_CACHE", r"D:\hf_huggingface\hub")
_DOWNLOAD_ROOT = os.environ.get("FASTER_WHISPER_DOWNLOAD_ROOT", r"D:\hf_faster_whisper")
Path(_DOWNLOAD_ROOT).mkdir(parents=True, exist_ok=True)

wav_path = "scripts/captcha_audio.wav"
if not Path(wav_path).exists():
    print("FEHLER: captcha_audio.wav nicht gefunden")
    sys.exit(1)

from faster_whisper import WhisperModel

def load_model(name: str) -> WhisperModel:
    return WhisperModel(
        name,
        device="cpu",
        compute_type="int8",
        download_root=_DOWNLOAD_ROOT,
    )


print("=" * 60)
print("Test 1: base, ohne Sprachvorgabe")
print("=" * 60)
model = load_model("base")
segments, info = model.transcribe(wav_path)
raw = " ".join(s.text for s in segments)
print(f"  Raw: {raw}")
print(
    f"  Erkannte Sprache: {info.language} ({getattr(info, 'language_probability', 0) or 0:.0%})"
)
del model

print()
print("=" * 60)
print("Test 2: base, language=de, mit initial_prompt")
print("=" * 60)
model = load_model("base")
segments, _ = model.transcribe(
    wav_path,
    language="de",
    initial_prompt="Die Zeichen sind: A, B, C, 1, 2, 3.",
)
raw = " ".join(s.text for s in segments)
print(f"  Raw: {raw}")
del model

print()
print("=" * 60)
print("Test 3: small, language=de, mit initial_prompt (genauer)")
print("=" * 60)
model = load_model("small")
segments, _ = model.transcribe(
    wav_path,
    language="de",
    initial_prompt="Einzelne Buchstaben und Ziffern: A, B, C, 7, 3.",
)
raw = " ".join(s.text for s in segments)
print(f"  Raw: {raw}")
del model

print()
print("=" * 60)
print("Test 4: small, language=de, mit initial_prompt, beam_size=10")
print("=" * 60)
model = load_model("small")
segments, _ = model.transcribe(
    wav_path,
    language="de",
    initial_prompt="Einzelne Buchstaben und Ziffern: A, B, C, 7, 3.",
    beam_size=10,
)
raw = " ".join(s.text for s in segments)
print(f"  Raw: {raw}")
del model
