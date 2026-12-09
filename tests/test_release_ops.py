"""Focused behavioral tests for RC-04/RC-04b (CLI startup, packaging, upgrade) and RC-06 (pypdf floor)."""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from email.parser import Parser
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import venv
import zipfile

from packaging.requirements import Requirement
from packaging.version import Version
import pytest
from setuptools import Distribution
from setuptools.config.pyprojecttoml import apply_configuration

from story_audiobook.web import __main__ as web_cli
from story_audiobook.web.config import WEB_SETTINGS_FILENAME

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _build_candidate_wheel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    egg_dir = tmp_path / "egg"
    egg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(_REPO_ROOT)

    dist = Distribution({"script_name": "pyproject.toml"})
    apply_configuration(dist, "pyproject.toml")
    dist.get_command_obj("build").build_base = str(tmp_path / "build")  # type: ignore[attr-defined]
    dist.get_command_obj("egg_info").egg_base = str(egg_dir)  # type: ignore[attr-defined]
    bdist_wheel = dist.get_command_obj("bdist_wheel")
    bdist_wheel.bdist_dir = str(tmp_path / "bdist")  # type: ignore[attr-defined]
    bdist_wheel.dist_dir = str(tmp_path / "dist")  # type: ignore[attr-defined]
    dist.run_command("bdist_wheel")

    wheels = list((tmp_path / "dist").glob("*.whl"))
    assert len(wheels) == 1
    return wheels[0]


def _find_dist_info_prefix(names: set[str]) -> str:
    prefixes = {name.split("/", 1)[0] for name in names if ".dist-info/" in name}
    assert len(prefixes) == 1
    return next(iter(prefixes))


def _build_synthetic_wheel(
    dest_dir: Path,
    dist_name: str,
    version: str,
    *,
    requires_dist: Sequence[str] = (),
    gui_scripts: Mapping[str, str] = {},
    files: Mapping[str, str] = {},
) -> Path:
    norm = dist_name.replace("-", "_")
    dist_info = f"{norm}-{version}.dist-info"
    wheel_path = dest_dir / f"{norm}-{version}-py3-none-any.whl"

    metadata_lines = [
        "Metadata-Version: 2.1",
        f"Name: {dist_name}",
        f"Version: {version}",
        *(f"Requires-Dist: {req}" for req in requires_dist),
        "",
    ]
    wheel_lines = [
        "Wheel-Version: 1.0",
        "Generator: test-helper",
        "Root-Is-Purelib: true",
        "Tag: py3-none-any",
        "",
    ]

    entries: dict[str, bytes] = {
        f"{dist_info}/METADATA": "\n".join(metadata_lines).encode("utf-8"),
        f"{dist_info}/WHEEL": "\n".join(wheel_lines).encode("utf-8"),
    }
    if gui_scripts:
        ep_lines = ["[gui_scripts]", *(f"{k} = {v}" for k, v in gui_scripts.items()), ""]
        entries[f"{dist_info}/entry_points.txt"] = "\n".join(ep_lines).encode("utf-8")
    for rel_path, content in files.items():
        entries[rel_path] = content.encode("utf-8")

    record_lines: list[str] = []
    with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, payload in entries.items():
            zf.writestr(arcname, payload)
            digest = base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).rstrip(b"=").decode("ascii")
            record_lines.append(f"{arcname},sha256={digest},{len(payload)}")
        record_name = f"{dist_info}/RECORD"
        record_lines.append(f"{record_name},,")
        zf.writestr(record_name, ("\n".join(record_lines) + "\n").encode("utf-8"))
    return wheel_path


def _pe_subsystem(exe_path: Path) -> int:
    data = exe_path.read_bytes()
    assert data[:2] == b"MZ"
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe_offset : pe_offset + 4] == b"PE\x00\x00"
    opt_offset = pe_offset + 24
    magic = struct.unpack_from("<H", data, opt_offset)[0]
    assert magic in (0x10B, 0x20B)
    return int(struct.unpack_from("<H", data, opt_offset + 68)[0])


def test_web_cli_startup_banner_omits_retired_modes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    closed = False

    class _FakeServer:
        url = "http://127.0.0.1:43210"

        def serve_forever(self, *, poll_interval: float = 0.5) -> None:
            raise KeyboardInterrupt

        def server_close(self) -> None:
            nonlocal closed
            closed = True

    def _fake_create_server(
        *,
        library_dir: Path,
        port: int = 8765,
        max_upload_bytes: int | None = None,
    ) -> _FakeServer:
        assert library_dir == lib_dir.resolve()
        assert port == 0
        assert max_upload_bytes == 100 * 1024 * 1024
        return _FakeServer()

    monkeypatch.setattr(web_cli, "create_server", _fake_create_server)

    rc = web_cli.main(["--library", str(lib_dir), "--port", "0"])
    captured = capsys.readouterr()

    assert rc == 0
    assert closed is True
    assert "StoryAudiobook — Studio web cục bộ" in captured.out
    assert "http://127.0.0.1:43210" in captured.out
    assert str(lib_dir.resolve()) in captured.out
    for retired in ("Nhanh", "Chuyên nghiệp", "Quick", "Pro"):
        assert retired not in captured.out
    assert captured.err == ""


@pytest.mark.parametrize(
    ("case_name", "raw_bytes"),
    [
        ("invalid_json", b"{not valid json"),
        ("non_dict_root", b"[1, 2, 3]"),
        ("missing_settings", b'{"version": 1}'),
        ("invalid_utf8", b"\xff\xfe\x00"),
    ],
)
def test_web_cli_malformed_settings_diagnostic_preserves_original_file(
    tmp_path: Path,
    case_name: str,
    raw_bytes: bytes,
) -> None:
    lib_dir = tmp_path / case_name
    lib_dir.mkdir()
    settings_path = lib_dir / WEB_SETTINGS_FILENAME
    settings_path.write_bytes(raw_bytes)

    env = os.environ.copy()
    env["PYTHONPATH"] = str(_REPO_ROOT / "src")
    env["PYTHONIOENCODING"] = "utf-8"

    proc = subprocess.run(
        [sys.executable, "-m", "story_audiobook", "--library", str(lib_dir), "--port", "0"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=15,
        check=False,
    )

    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr
    assert "Traceback" not in proc.stdout
    assert str(settings_path.resolve()) in proc.stderr
    assert "Không thể đọc tệp cấu hình web" in proc.stderr
    assert "Tệp gốc vẫn được giữ nguyên" in proc.stderr
    assert settings_path.read_bytes() == raw_bytes


def test_web_cli_distinguishes_settings_oserror_from_port_bind_oserror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    settings_path = (lib_dir / WEB_SETTINGS_FILENAME).resolve()

    def _raise_settings_perm(*_args: object, **_kwargs: object) -> object:
        raise PermissionError(13, "Access is denied", str(settings_path))

    monkeypatch.setattr(web_cli, "create_server", _raise_settings_perm)
    rc_settings = web_cli.main(["--library", str(lib_dir), "--port", "8765"])
    err_settings = capsys.readouterr().err
    assert rc_settings == 1
    assert "Không thể đọc tệp cấu hình web" in err_settings
    assert str(settings_path) in err_settings

    def _raise_port_in_use(*_args: object, **_kwargs: object) -> object:
        raise OSError("Address already in use")

    monkeypatch.setattr(web_cli, "create_server", _raise_port_in_use)
    rc_port = web_cli.main(["--library", str(lib_dir), "--port", "8765"])
    err_port = capsys.readouterr().err
    assert rc_port == 1
    assert "Không mở được máy chủ web cục bộ trên 127.0.0.1:8765" in err_port


def test_wheel_metadata_pypdf_floor_entrypoints_notices_and_assets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wheel_path = _build_candidate_wheel(tmp_path, monkeypatch)

    with zipfile.ZipFile(wheel_path) as zf:
        names = set(zf.namelist())
        dist_info = _find_dist_info_prefix(names)
        metadata_text = zf.read(f"{dist_info}/METADATA").decode("utf-8")
        entry_points_text = zf.read(f"{dist_info}/entry_points.txt").decode("utf-8")
        msg = Parser().parsestr(metadata_text)

        assert msg["Name"] == "story-audiobook"
        assert msg["Version"] == "0.1.1"
        assert msg["Requires-Python"] == ">=3.11"
        assert msg["Summary"]
        assert msg["License"] is None
        assert msg["License-Expression"] is None

        runtime_reqs = [
            Requirement(raw)
            for raw in msg.get_all("Requires-Dist", [])
            if "; extra ==" not in raw
        ]
        pypdf_reqs = [req for req in runtime_reqs if req.name.lower() == "pypdf"]
        assert len(pypdf_reqs) == 1
        spec = pypdf_reqs[0].specifier
        assert Version("6.0.0") not in spec
        assert Version("6.21.3") not in spec
        assert Version("6.21.4") in spec
        assert Version("6.99.0") in spec
        assert Version("7.0.0") not in spec

        assert "[console_scripts]" in entry_points_text
        assert "story-audiobook = story_audiobook.app:main" in entry_points_text
        assert "[gui_scripts]" not in entry_points_text

        license_files = msg.get_all("License-File", [])
        assert "THIRD_PARTY_NOTICES.md" in license_files
        packaged_notice = f"{dist_info}/licenses/THIRD_PARTY_NOTICES.md"
        assert packaged_notice in names
        assert zf.read(packaged_notice) == (_REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_bytes()

        assets_dir = _REPO_ROOT / "src" / "story_audiobook" / "web" / "assets"
        expected_assets = {
            "story_audiobook/web/assets/" + p.relative_to(assets_dir).as_posix()
            for p in assets_dir.rglob("*")
            if p.is_file()
        }
        assert expected_assets <= names


def test_ordinary_pip_upgrade_replaces_old_gui_wheel_and_stale_pypdf(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate_wheel = _build_candidate_wheel(tmp_path / "candidate", monkeypatch)
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()

    old_pypdf = _build_synthetic_wheel(
        wheelhouse,
        "pypdf",
        "6.0.0",
        files={"pypdf/__init__.py": "__version__ = '6.0.0'\n"},
    )
    old_app = _build_synthetic_wheel(
        wheelhouse,
        "story-audiobook",
        "0.1.0",
        requires_dist=["pypdf>=6,<7"],
        gui_scripts={"story-audiobook": "story_audiobook.app:main"},
        files={
            "story_audiobook/__init__.py": "",
            "story_audiobook/app.py": "def main():\n    return 0\n",
        },
    )
    _build_synthetic_wheel(
        wheelhouse,
        "pypdf",
        "6.21.4",
        files={
            "pypdf/__init__.py": "__version__ = '6.21.4'\n\nclass PdfReader:\n    pass\n",
            "pypdf/errors.py": "class PyPdfError(Exception):\n    pass\n",
        },
    )

    venv_dir = tmp_path / "venv"
    venv.create(venv_dir, with_pip=True)
    scripts_dir = venv_dir / ("Scripts" if sys.platform == "win32" else "bin")
    venv_python = scripts_dir / ("python.exe" if sys.platform == "win32" else "python")
    launcher = scripts_dir / ("story-audiobook.exe" if sys.platform == "win32" else "story-audiobook")

    def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=90,
            check=False,
        )
        assert proc.returncode == 0, f"Command failed: {cmd}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        return proc

    # 1) Install old 0.1.0 desktop-style GUI wheel + stale pypdf 6.0.0.
    _run([str(venv_python), "-m", "pip", "install", "--no-index", str(old_pypdf), str(old_app)])
    before_meta = _run(
        [
            str(venv_python),
            "-c",
            (
                "import importlib.metadata as m; "
                "d = m.distribution('story-audiobook'); "
                "print(d.version); "
                "print(m.version('pypdf')); "
                "print((d.read_text('entry_points.txt') or '').strip())"
            ),
        ]
    ).stdout
    assert "0.1.0" in before_meta
    assert "6.0.0" in before_meta
    assert "[gui_scripts]" in before_meta
    if sys.platform == "win32":
        assert _pe_subsystem(launcher) == 2  # IMAGE_SUBSYSTEM_WINDOWS_GUI

    # 2) Run ordinary `pip install --upgrade` with candidate 0.1.1 wheel.
    _run(
        [
            str(venv_python),
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--no-index",
            "--find-links",
            str(wheelhouse),
            str(candidate_wheel),
        ]
    )
    _run([str(venv_python), "-m", "pip", "check"])

    after_meta = _run(
        [
            str(venv_python),
            "-c",
            (
                "import importlib.metadata as m; "
                "d = m.distribution('story-audiobook'); "
                "print(d.version); "
                "print(m.version('pypdf')); "
                "print((d.read_text('entry_points.txt') or '').strip())"
            ),
        ]
    ).stdout
    assert "0.1.1" in after_meta
    assert "6.21.4" in after_meta
    assert "[console_scripts]" in after_meta
    assert "[gui_scripts]" not in after_meta
    if sys.platform == "win32":
        assert _pe_subsystem(launcher) == 3  # IMAGE_SUBSYSTEM_WINDOWS_CUI

    help_out = _run([str(launcher), "--help"]).stdout
    assert "StoryAudiobook" in help_out
    assert "--library" in help_out
