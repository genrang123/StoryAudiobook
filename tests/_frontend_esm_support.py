"""Dev-only Node/esbuild helper for testing real React/ESM modules in frontend/."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from _web_e2e_support import REPO_ROOT, find_node_binary

FRONTEND_DIR = REPO_ROOT / "frontend"
FRONTEND_SRC_DIR = FRONTEND_DIR / "src"

_ESBUILD_RUNNER_JS = r"""
const esbuild = require("esbuild");
const fs = require("node:fs");
const { createRequire } = require("node:module");
const path = require("node:path");

const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const { repoRoot, loader, source, args } = payload;

(async () => {
  const result = await esbuild.build({
    stdin: {
      contents: source,
      resolveDir: repoRoot,
      sourcefile: loader === "jsx" ? "__test_esm_entry__.jsx" : "__test_esm_entry__.js",
      loader,
    },
    bundle: true,
    write: false,
    format: "cjs",
    platform: "node",
    target: ["node22"],
    jsx: "automatic",
    external: ["react", "react-dom", "react-dom/*"],
    define: {
      "process.env.NODE_ENV": '"test"',
    },
  });

  const code = result.outputFiles[0].text;
  const mod = { exports: {} };
  const localRequire = createRequire(path.join(repoRoot, "package.json"));
  const fn = new Function("require", "module", "exports", "__TEST_ARGS__", code);
  const ret = fn(localRequire, mod, mod.exports, args);
  if (ret && typeof ret.then === "function") {
    await ret;
  }
  if (mod.exports && typeof mod.exports.default === "function") {
    await mod.exports.default(args);
  }
})().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""

_ESBUILD_SYNTAX_CHECK_JS = r"""
const esbuild = require("esbuild");
const fs = require("node:fs");
const path = require("node:path");

const files = JSON.parse(fs.readFileSync(0, "utf8"));
(async () => {
  for (const filePath of files) {
    const ext = path.extname(filePath).toLowerCase();
    const src = fs.readFileSync(filePath, "utf8");
    if (ext === ".json") {
      JSON.parse(src);
      continue;
    }
    const loader = ext === ".jsx" ? "jsx" : "js";
    await esbuild.transform(src, {
      loader,
      sourcefile: filePath,
      jsx: "automatic",
      target: "es2022",
    });
  }
  console.log("FRONTEND_SYNTAX_OK", files.length);
})().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""


def require_node_binary() -> str:
    node_bin, _ = find_node_binary()
    if node_bin is None:
        pytest.skip("node binary not installed")
    return node_bin


def check_frontend_files_syntax(
    paths: list[Path], *, timeout: int = 20
) -> subprocess.CompletedProcess[str]:
    """Validate JS/JSX/JSON syntax of frontend source files via esbuild/JSON.parse."""
    node_bin = require_node_binary()
    for path in paths:
        assert path.is_file(), f"Missing frontend source file: {path}"
    proc = subprocess.run(
        [node_bin, "-e", _ESBUILD_SYNTAX_CHECK_JS],
        input=json.dumps([str(p) for p in paths], ensure_ascii=False),
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    assert proc.returncode == 0 and "FRONTEND_SYNTAX_OK" in proc.stdout, (
        f"Frontend syntax check failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc


def run_frontend_esm(
    source: str,
    *args: str,
    loader: str = "jsx",
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    """Bundle and execute an ES-module snippet against real frontend/ modules via esbuild."""
    node_bin = require_node_binary()
    payload = {
        "repoRoot": str(REPO_ROOT),
        "loader": loader,
        "source": source,
        "args": list(args),
    }
    proc = subprocess.run(
        [node_bin, "-e", _ESBUILD_RUNNER_JS],
        input=json.dumps(payload, ensure_ascii=False),
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Frontend ESM harness failed (exit {proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc
