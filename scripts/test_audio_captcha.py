import sys
from pathlib import Path

sys.path.insert(0, ".")
from legal_osint_tracker.crawlers.captcha_solver import solve_audio_captcha

wav = Path("scripts/captcha_audio.wav")
if not wav.exists():
    print("Keine captcha_audio.wav -- fuehre erst diagnose_captcha_structure.py aus")
    sys.exit(1)

result = solve_audio_captcha(wav.read_bytes())
print(f"Audio-Ergebnis: {result}")
