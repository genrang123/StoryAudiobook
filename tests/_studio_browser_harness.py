"""Shared Python helper to run Studio frontend unit/integration tests in real Chromium via CDP."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
from typing import Any

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    WEB_ASSETS_DIR,
    require_browser_prereqs,
    run_node_cdp_script,
)

BROWSER_UNIT_SCRIPT = E2E_SCRIPTS_DIR / "studio_browser_unit_harness.mjs"
DEFAULT_FIXTURE_ENTRY = E2E_SCRIPTS_DIR / "studio_browser_unit_fixture.jsx"


def run_studio_browser_unit(
    *,
    session_label: str,
    cases: list[dict[str, Any]],
    tmp_path: Path | None = None,
    reduced_motion: bool = False,
    viewport: dict[str, Any] | None = None,
    timeout: int = 60,
) -> str:
    """Execute one or more Studio browser unit cases in a single headless Chromium CDP session.

    Each case runs against a fresh local loopback `/harness` document serving real
    production React modules compiled into an in-memory dev-only fixture ES module
    (`/__fixture/studio-fixture.mjs`) alongside `/assets/*` from `WEB_ASSETS_DIR`.
    """
    node_bin, chrome_bin = require_browser_prereqs()
    payload: dict[str, Any] = {
        "chromeBin": chrome_bin,
        "assetsDir": str(WEB_ASSETS_DIR),
        "sessionLabel": session_label,
        "reducedMotion": reduced_motion,
        "cases": cases,
    }
    if viewport is not None:
        payload["viewport"] = viewport

    if tmp_path is not None:
        cfg_path = tmp_path / f"{session_label}.json"
        cfg_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        proc = run_node_cdp_script(node_bin, BROWSER_UNIT_SCRIPT, [str(cfg_path)], timeout=timeout)
    else:
        with tempfile.TemporaryDirectory(prefix="story-studio-unit-") as td:
            cfg_path = Path(td) / f"{session_label}.json"
            cfg_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            proc = run_node_cdp_script(node_bin, BROWSER_UNIT_SCRIPT, [str(cfg_path)], timeout=timeout)

    assert proc.returncode == 0 and "STUDIO_BROWSER_UNIT_OK" in proc.stdout, (
        f"Studio browser unit harness failed ({session_label}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc.stdout
