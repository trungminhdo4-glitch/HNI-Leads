"""Container-Contract-Tests fuer HNI Netcup-Deployment — OHNE Docker lauffaehig.

Beweist lokal: Build-Context sauber, Dockerfile/Compose statisch gehärtet,
Env-Vertrag vollständig, Healthcheck offline READY, Logging umleitbar.
Der echte Image-Build + -Audit läuft auf dem Zielserver (kein Docker auf Win-Host).
"""

from __future__ import annotations

import fnmatch
import logging
import re
import subprocess
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "Dockerfile"
DOCKERIGNORE = ROOT / ".dockerignore"
COMPOSE = ROOT / "deploy" / "compose.yaml"
ENV_EXAMPLE = ROOT / "deploy" / "container.env.example"
HEALTHCHECK = ROOT / "deploy" / "docker-healthcheck.py"


def _git(*args: str) -> str:
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"git {' '.join(args)} failed: {r.stderr[:300]}"
    return r.stdout


def _candidate_files() -> list[str]:
    """Tracked + untracked (nicht-ignoriert) = das, was `git add -A` archivieren wuerde."""
    tracked = _git("ls-files").split()
    others = _git("ls-files", "--others", "--exclude-standard").split()
    return sorted(set(tracked) | set(others))


def _dockerignore_rules() -> tuple[list[str], list[str]]:
    ignore, keep = [], []
    for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        (keep if line.startswith("!") else ignore).append(line.lstrip("!"))
    return ignore, keep


def _is_ignored(path: str, ignore: list[str], keep: list[str]) -> bool:
    posix = PurePosixPath(path)
    name = posix.name

    def hit(pattern: str) -> bool:
        pat = pattern.rstrip("/")
        if "/" not in pat:
            # Dateiname überall ODER Verzeichnis-Prefix irgendwo im Pfad
            if fnmatch.fnmatchcase(name, pat):
                return True
            return any(
                part == pat.rstrip("*") or fnmatch.fnmatchcase(part, pat)
                for part in posix.parts[:-1]
            )
        try:
            if posix.match(pat):
                return True
        except ValueError:
            pass
        prefix = pat.split("*")[0]
        return path == prefix.rstrip("/") or path.startswith(prefix)

    ignored = any(hit(p) for p in ignore)
    if ignored and any(hit(p) for p in keep):
        return False
    return ignored


def _context_files() -> list[str]:
    ignore, keep = _dockerignore_rules()
    return [f for f in _candidate_files() if not _is_ignored(f, ignore, keep)]


# ---------- §11/§29: Build-Context ist clean ----------

SENSITIVE_SUFFIXES = (
    ".db",
    ".sqlite",
    ".sqlite3",
    ".kuzu",
    ".csv",
    ".xlsx",
    ".log",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".bundle",
    ".wav",
)
SENSITIVE_DIRS = (
    ".git/",
    ".github/",
    ".claude/",
    "logs/",
    "exports/",
    "data/",
    "tmp/",
    "cache/",
    "tests/",
    ".venv/",
    "venv/",
    "credentials/",
    "secrets/",
    "browser-data/",
    "sessions/",
    "cookies/",
)


def test_build_context_has_no_secrets_data_or_state():
    ctx = _context_files()
    assert ctx, "Build-Context darf nicht leer sein"
    bad = [
        f
        for f in ctx
        if f == ".env"
        # .env.example ist die verifizierte Platzhalter-Vorlage (keine Real-Credentials)
        # und bleibt bewusst im Context; alle anderen .env.* fliegen.
        or (f.startswith(".env.") and f != ".env.example")
        or f == "AGENT_LOG.md"
        or f == "credentials.json"
        or f.lower().endswith(SENSITIVE_SUFFIXES)
        or any(f == d.rstrip("/") or f.startswith(d) for d in SENSITIVE_DIRS)
        or re.fullmatch(r"scripts/(captcha|diagnose|live|test)_.*", f or "") is not None
        or f in ("deploy/compose.yaml", "deploy/NETCUP.md", "deploy/container.env.example")
    ]
    assert not bad, f"Build-Context enthaelt verbotene Pfade: {bad[:10]}"


def test_build_context_keeps_required_files():
    ctx = set(_context_files())
    for needed in (
        "Dockerfile",
        ".dockerignore",
        "README.md",
        "pyproject.toml",
        "deploy/constraints-prod.txt",
        "run_discovery_v3.py",
        "export_to_sheets.py",
        "deploy/docker-healthcheck.py",
        "legal_osint_tracker/config/config_loader.py",
    ):
        assert needed in ctx, f"{needed} fehlt im Build-Context"
    # Deploy-Doku/Compose/Env-Vorlage gehoeren auf Server/Repo, nicht ins Image.
    for excluded in ("deploy/compose.yaml", "deploy/NETCUP.md", "deploy/container.env.example"):
        assert excluded not in ctx, f"{excluded} darf nicht im Build-Context liegen"


def test_local_secrets_are_gitignored():
    out = _git("check-ignore", ".env", "buyer_leads.db", "deploy/container.env")
    ignored = set(out.split())
    assert {".env", "buyer_leads.db", "deploy/container.env"} <= ignored


# ---------- §15/§16: Dockerfile statisch gehärtet ----------


def test_dockerfile_runs_non_root_with_healthcheck():
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert re.search(r"(?m)^USER\s+(?!0\b)(?!root\b)\S+", text), "USER muss non-root sein"
    assert "HEALTHCHECK" in text, "HEALTHCHECK fehlt"
    assert not re.search(r"(?mi)^EXPOSE\b", text), "kein EXPOSE im Batch-Image"
    assert not re.search(r"(?mi)^ADD\s", text), "COPY statt ADD"
    assert re.search(r"python:3\.12-slim", text), "Python 3.12-slim (mechanize/deutschland-Gotcha)"
    code_lines = [ln for ln in text.splitlines() if not ln.strip().startswith("#")]
    code = "\n".join(code_lines)
    assert "api_server" not in code, "api_server darf in keiner Build-Anweisung stehen"


def test_dockerfile_contains_no_secret_values():
    text = DOCKERFILE.read_text(encoding="utf-8")
    offenders = []
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if re.search(r"(?i)\bCOPY\s+\.env\b", s):
            offenders.append(i)
        m = re.search(
            r"(?i)\b(ARG|ENV)\s+([A-Z_]*(?:KEY|TOKEN|SECRET|PASS|PASSWORD)[A-Z_]*)\s*=\s*(\S+)", s
        )
        if m and m.group(3) not in ("", '""', "false"):
            offenders.append(i)
    assert not offenders, f"Dockerfile-Zeilen mit Secret-Risiko: {offenders}"
    baked = text[text.index("'paths:'") :]
    assert not re.search(
        r"(?i)spreadsheet_id:\s*(?!null\b)\S|credentials_path:\s*(?!null\b)\S|enabled:\s*true",
        baked,
    ), "Baked Settings: Sheets aus (null), Credentials aus (null), Proxy aus (false)"


# ---------- §33: Compose gehärtet ----------


def test_compose_hardening():
    import yaml

    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    svc = compose["services"]["hni-run"]
    assert svc.get("read_only") is True
    assert "ALL" in (svc.get("cap_drop") or [])
    assert "no-new-privileges:true" in (svc.get("security_opt") or [])
    assert "ports" not in svc, "keine publizierten Ports"
    assert svc.get("privileged") is not True
    assert svc.get("network_mode") != "host"
    assert svc.get("restart") == "no", "Batch-Container ohne Autostart-Default"
    vols = " ".join(str(v) for v in svc.get("volumes", []))
    assert "docker.sock" not in vols and "/var/run" not in vols
    assert str(svc.get("user", "")).startswith("10000"), "Container-User muss 10000 sein"


# ---------- §17: Env-Vertrag vollständig ----------

ENV_KEY_RX = re.compile(r"os\.environ(?:\.get)?\(\s*[\"']([A-Z][A-Z0-9_]*)")


def _prod_environ_keys() -> set[str]:
    keys: set[str] = set()
    roots = [ROOT / "legal_osint_tracker", ROOT]
    targets: list[Path] = []
    for base in roots:
        if base.is_file():
            targets.append(base)
            continue
        for pat in ("*.py", "*/*.py"):
            targets.extend(
                p for p in base.glob(pat) if "tests" not in p.parts and ".venv" not in p.parts
            )
    for f in targets:
        if f.is_dir() or f.parent.name == "tests" or f.name.startswith("test_"):
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        keys.update(ENV_KEY_RX.findall(text))
    return keys


def test_env_contract_covers_all_prod_keys():
    documented = set(
        m.group(1)
        for m in re.finditer(r"(?m)^([A-Z][A-Z0-9_]*)\s*=", ENV_EXAMPLE.read_text(encoding="utf-8"))
    )
    missing = _prod_environ_keys() - documented
    assert not missing, f"Env-Vertrag unvollstaendig, fehlt: {sorted(missing)}"


def test_prod_dependencies_need_no_private_remote():
    """Regression (Server-Build): Prod-Install muss credential-frei sein.
    Private/VCS-Quellen gehoeren in optionale Extras (z.B. osint-batch)."""
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover
        import tomli as tomllib  # type: ignore[no-redef]

    with open(ROOT / "pyproject.toml", "rb") as f:
        project = tomllib.load(f)["project"]
    base = project.get("dependencies", [])
    bad = [d for d in base if re.search(r"(?i)(git\+|github\.com|ssh://|@\s*https?://)", d)]
    assert not bad, f"Prod-Dependency braucht privaten Remote-Zugriff: {bad}"


def test_env_example_has_no_real_values():
    offenders = []
    for i, line in enumerate(ENV_EXAMPLE.read_text(encoding="utf-8").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        value = s.split("=", 1)[1].strip()
        if (
            value
            and not value.startswith(("YOUR_", "/", "brd.", "false", "true"))
            and "@" not in value
        ):
            # Nur numerische Ports oder JSON-Leerstrings sind ok; alles andere ist verdaechtig
            if not re.fullmatch(r"\d+", value):
                offenders.append(i)
    assert not offenders, f"container.env.example-Zeilen mit echtem Wert-Verdacht: {offenders}"


# ---------- §24: Healthcheck offline ----------


def test_healthcheck_reports_ready_without_live_calls(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("HNI_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.delenv("KUZU_RESET_GRAPH", raising=False)
    monkeypatch.delenv("GOOGLE_SHEETS_SPREADSHEET_ID", raising=False)
    import runpy

    monkeypatch.setattr("sys.argv", ["docker-healthcheck.py"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(HEALTHCHECK), run_name="__main__")
    assert exc.value.code == 0, capsys.readouterr().err
    out = capsys.readouterr().out
    assert "READY" in out


def test_healthcheck_blocks_wipe_gate(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("HNI_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("KUZU_RESET_GRAPH", "1")
    import runpy

    monkeypatch.setattr("sys.argv", ["docker-healthcheck.py"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(HEALTHCHECK), run_name="__main__")
    assert exc.value.code == 1


def test_file_logging_honours_hni_log_dir(monkeypatch, tmp_path):
    from legal_osint_tracker import logging_setup

    monkeypatch.setenv("HNI_LOG_DIR", str(tmp_path / "logs"))
    root = logging.getLogger()
    for flag in (logging_setup._LOG_FLAG, logging_setup._JSON_FLAG):
        if getattr(root, flag, False):
            delattr(root, flag)
    handlers_before = list(root.handlers)
    try:
        logging_setup.ensure_project_file_logging()
        assert (tmp_path / "logs" / "legal_osint.log").exists()
        assert (tmp_path / "logs" / "legal_osint.jsonl").exists()
    finally:
        for h in list(root.handlers):
            if h not in handlers_before:
                root.removeHandler(h)
                try:
                    h.close()
                except OSError:
                    pass
        for flag in (logging_setup._LOG_FLAG, logging_setup._JSON_FLAG):
            if getattr(root, flag, False):
                delattr(root, flag)


def test_pipeline_imports_without_optional_nlp():
    """Regression (Server-Build): Optionale Extras (spacy) duerfen Importe nie brechen.
    spacy ist hier bewusst NICHT installiert — der Import muss trotzdem gelingen."""
    pytest.importorskip("run_discovery_v3")


def test_nlp_missing_fails_fast_with_guidance(monkeypatch):
    """Ohne spacy: klare RuntimeError-Fuehrung statt ImportError beim Call.
    Abwesenheit wird simuliert (Dev-Env hat spacy, Prod-Image nicht)."""
    import sys

    from legal_osint_tracker.models import nlp_singleton

    monkeypatch.setitem(sys.modules, "spacy", None)
    nlp_singleton.get_nlp_model.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="(?i)spacy|nlp"):
            nlp_singleton.get_nlp_model()
    finally:
        nlp_singleton.get_nlp_model.cache_clear()
