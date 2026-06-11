from __future__ import annotations

import importlib.util
import warnings
from pathlib import Path


def _load_script(name: str, mod_key: str) -> None:
    root = Path(__file__).resolve().parent.parent
    path = root / name
    spec = importlib.util.spec_from_file_location(mod_key, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always", DeprecationWarning)
        spec.loader.exec_module(mod)
    assert any(issubclass(x.category, DeprecationWarning) for x in w), f"expected DeprecationWarning loading {name}"


def test_run_hni_discovery_emits_deprecation() -> None:
    _load_script("run_hni_discovery.py", "_dep_test_run_hni_discovery")


def test_run_discovery_v2_emits_deprecation() -> None:
    _load_script("run_discovery_v2.py", "_dep_test_run_discovery_v2")
