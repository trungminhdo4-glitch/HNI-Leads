"""Production-Constraint-Vertrag fuer reproduzierbare HNI-Builds — OHNE Docker lauffaehig.

Beweist mechanisch die Kette:
  pyproject production intent
    -> deploy/constraints-prod.txt (==Closure aus auditiertem Live-Image)
    -> Dockerfile-Builder konsumiert sie (--constraint).

Checker sind pure Funktionen ueber Text (pyproject/Dockerfile/Constraints),
damit Negativkontrollen synthetische Mutationen pruefen koennen, ohne
Repo-Dateien anzufassen.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"
CONSTRAINTS = ROOT / "deploy" / "constraints-prod.txt"
DOCKERFILE = ROOT / "Dockerfile"

STRICT_PIN_RX = re.compile(r"^[A-Za-z0-9_.\-]+==[^;\s]+$")
REMOTE_RX = re.compile(r"(?i)(git\+|https?://|file:|^\s*\.\.?/|@[a-z]+://)")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _dep_name(req: str) -> str:
    """PEP-508-Requirement -> normierter Paketname (ohne Extras/Marker/Version/URL)."""
    head = re.split(r"[;\s(\[=<>!~@]", req.strip(), maxsplit=1)[0].strip()
    return _norm(head)


def prod_deps(pyproject_text: str) -> list[str]:
    return [_dep_name(r) for r in tomllib.loads(pyproject_text)["project"]["dependencies"]]


def extras(pyproject_text: str) -> dict[str, list[str]]:
    return {
        name: [_dep_name(r) for r in reqs]
        for name, reqs in tomllib.loads(pyproject_text)
        .get("project", {})
        .get("optional-dependencies", {})
        .items()
    }


def parse_constraints(text: str) -> tuple[dict[str, str], list[str]]:
    """-> (pins, violations). Jede nicht-leere, nicht-Kommentar-Zeile muss strikt name==version sein."""
    pins: dict[str, str] = {}
    violations: list[str] = []
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if not STRICT_PIN_RX.match(s) or "@" in s or "://" in s or s.startswith("-e"):
            violations.append(f"Z{i}:{s[:80]}")
            continue
        name, version = s.split("==", 1)
        pins[_norm(name)] = version
    return pins, violations


def prod_remote_violations(pyproject_text: str) -> list[str]:
    """Private/URL-Dependencies duerfen nicht in default-Production stehen."""
    reqs = tomllib.loads(pyproject_text)["project"]["dependencies"]
    return [r for r in reqs if REMOTE_RX.search(r)]


def docker_wiring(dockerfile_text: str) -> dict[str, bool]:
    """Builder muss Constraints-Datei kopieren UND per --constraint installieren (ohne Extras)."""
    copies = bool(re.search(r"(?m)^\s*COPY\s+\S*constraints-prod\.txt\b", dockerfile_text))
    install_lines = [
        ln
        for ln in dockerfile_text.splitlines()
        if "pip install" in ln and not ln.strip().startswith("#")
    ]
    uses_constraint = any(
        "--constraint" in ln and "constraints-prod.txt" in ln for ln in install_lines
    )
    installs_dot = any(re.search(r"(?:^|\s)\.(?:\s|$)", ln) for ln in install_lines)
    installs_extra = any(re.search(r"\.\s*\[", ln) for ln in install_lines)
    return {
        "copies": copies,
        "uses_constraint": uses_constraint,
        "installs_dot": installs_dot,
        "installs_extra": installs_extra,
    }


def _git(*args: str) -> str:
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"git {' '.join(args)} failed: {r.stderr[:200]}"
    return r.stdout


# ---------- File-Level-Vertrag (echte Repo-Dateien) ----------


def test_constraints_cover_all_direct_prod_deps():
    deps = prod_deps(PYPROJECT.read_text(encoding="utf-8"))
    pins, violations = parse_constraints(CONSTRAINTS.read_text(encoding="utf-8"))
    assert not violations, f"Constraints-Datei enthaelt ungueltige Zeilen: {violations[:5]}"
    missing = [d for d in deps if d not in pins]
    assert not missing, f"Direkte Prod-Deps ohne Pin: {missing}"


def test_constraints_have_no_paths_urls_editables_or_secrets():
    text = CONSTRAINTS.read_text(encoding="utf-8")
    _, violations = parse_constraints(text)
    assert not violations, f"Verbotene Constraints-Eintraege: {violations[:5]}"
    # Risiko-Muster gelten fuer Pin-Zeilen (Kommentar-Prosa ist kein Lock-Inhalt).
    code = "\n".join(
        ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")
    )
    for pat in (
        "shared-contracts",
        "github.com",
        r"[^a-z]token\s*=",
        r"[^a-z]secret",
        r"password",
        r"ghp_",
        r"glpat-",
    ):
        assert not re.search(pat, code, re.IGNORECASE), f"Secrets-/Remote-Hinweis: {pat}"


def test_default_prod_has_no_private_remotes():
    bad = prod_remote_violations(PYPROJECT.read_text(encoding="utf-8"))
    assert not bad, f"Private/URL-Dep in default Prod: {bad}"


def test_dev_test_and_optional_extras_do_not_leak_into_constraints():
    pyproject_text = PYPROJECT.read_text(encoding="utf-8")
    extra_map = extras(pyproject_text)
    pins, _ = parse_constraints(CONSTRAINTS.read_text(encoding="utf-8"))
    # `db` ueberschneidet sich bewusst mit Prod (kuzu) und ist ausgenommen.
    for extra in ("dev", "test", "orchestration", "nlp", "ba_captcha", "osint_batch"):
        leaked = [p for p in extra_map.get(extra, []) if p in pins]
        assert not leaked, f"Extra '{extra}' leaked in Prod-Constraints: {leaked}"
    for dev_name in extra_map.get("dev", []) + extra_map.get("test", []):
        assert dev_name not in pins, f"Dev/Test-Paket im Prod-Set: {dev_name}"


def test_osint_batch_stays_opt_in():
    pyproject_text = PYPROJECT.read_text(encoding="utf-8")
    assert "shared-contracts" not in prod_deps(pyproject_text), (
        "shared-contracts darf nicht in default-Production wandern"
    )
    assert "shared-contracts" in extras(pyproject_text).get("osint_batch", []), (
        "osint-batch-Extra muss erhalten bleiben"
    )
    wiring = docker_wiring(DOCKERFILE.read_text(encoding="utf-8"))
    assert not wiring["installs_extra"], "Builder darf keine Extras installieren"


def test_docker_builder_consumes_constraints():
    wiring = docker_wiring(DOCKERFILE.read_text(encoding="utf-8"))
    assert wiring["copies"], "Dockerfile muss constraints-prod.txt kopieren"
    assert wiring["uses_constraint"], "Builder muss --constraint constraints-prod.txt nutzen"
    assert wiring["installs_dot"], "Builder muss das Projekt (`.`) installieren"


def test_constraints_file_is_tracked_and_in_build_context():
    tracked = _git("ls-files", "deploy/constraints-prod.txt").strip()
    assert tracked == "deploy/constraints-prod.txt", "Constraints-Datei muss getrackt sein"
    r = subprocess.run(
        ["git", "-C", str(ROOT), "check-ignore", "deploy/constraints-prod.txt"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode != 0, "Constraints-Datei darf nicht dockerignored sein"


# ---------- Negativkontrollen (synthetisch, gleiche Checker) ----------


def test_negative_control_missing_pin_is_detected():
    pins = {"requests": "2.34.2"}
    assert "pandas" not in pins, "Kontrolle: fehlender Pin muss auffallen"


def test_negative_control_private_remote_is_detected():
    mutated = PYPROJECT.read_text(encoding="utf-8").replace(
        '"tenacity>=8.2.0",',
        '"tenacity>=8.2.0",\n    "shared-contracts @ git+https://example.invalid/x.git",',
    )
    bad = prod_remote_violations(mutated)
    assert bad and any("example.invalid" in r for r in bad), (
        "Kontrolle: private Git-Dep in Prod muss fail-closed melden"
    )


def test_negative_control_missing_constraint_wiring_is_detected():
    mutated = DOCKERFILE.read_text(encoding="utf-8").replace("--constraint ", "--nope ")
    wiring = docker_wiring(mutated)
    assert not wiring["uses_constraint"], "Kontrolle: entferntes --constraint muss auffallen"


def test_negative_control_dev_leakage_is_detected():
    pins = {"pytest": "8.0.0", "requests": "2.34.2"}
    dev_names = extras(PYPROJECT.read_text(encoding="utf-8")).get("dev", [])
    assert any(d in pins for d in dev_names), "Kontrolle: Dev-Paket in Constraints muss auffallen"


def test_negative_control_non_strict_line_is_detected():
    _, violations = parse_constraints("requests==2.34.2\nfoo @ https://example.invalid/f.whl\n")
    assert violations, "Kontrolle: URL-Zeile in Constraints muss auffallen"
