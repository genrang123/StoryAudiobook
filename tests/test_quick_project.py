from __future__ import annotations

import hashlib
from pathlib import Path
import zipfile

import pytest

from story_audiobook.projects import quick_project
from story_audiobook.projects.importers import DraftChapter, load_epub
from story_audiobook.projects.quick_project import open_epub
from story_audiobook.projects.store import Project


def build_epub(
    path: Path, languages: list[str], chapters: list[tuple[str, str]], *, nonlinear: tuple[int, ...] = ()
) -> Path:
    manifest_items = ['<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>']
    spine_items: list[str] = []
    nav_points: list[str] = []
    entries: list[tuple[str, bytes]] = [
        ("mimetype", b"application/epub+zip"),
        (
            "META-INF/container.xml",
            (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                "<rootfiles>"
                '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                "</rootfiles>"
                "</container>"
            ).encode("utf-8"),
        ),
    ]
    for idx, (title, body) in enumerate(chapters, 1):
        href = f"ch{idx}.xhtml"
        manifest_items.append(
            f'<item id="c{idx}" href="{href}" media-type="application/xhtml+xml"/>'
        )
        linear = ' linear="no"' if idx in nonlinear else ''
        spine_items.append(f'<itemref idref="c{idx}"{linear}/>')
        nav_points.append(
            f'<navPoint id="n{idx}" playOrder="{idx}">'
            f"<navLabel><text>{title}</text></navLabel>"
            f'<content src="{href}"/>'
            "</navPoint>"
        )
        xhtml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml">'
            f"<head><title>{title}</title></head>"
            f"<body><h1>{title}</h1><p>{body}</p></body>"
            "</html>"
        ).encode("utf-8")
        entries.append((f"OEBPS/{href}", xhtml))

    lang_xml = "".join(f"<dc:language>{lang}</dc:language>" for lang in languages)
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package version="2.0" unique-identifier="BookId" xmlns="http://www.idpf.org/2007/opf">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>Sample Book</dc:title>"
        f"{lang_xml}"
        "</metadata>"
        f"<manifest>{''.join(manifest_items)}</manifest>"
        f'<spine toc="ncx">{"".join(spine_items)}</spine>'
        "</package>"
    ).encode("utf-8")
    ncx = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<ncx version="2005-1" xmlns="http://www.daisy.org/z3986/2005/ncx/">'
        f"<navMap>{''.join(nav_points)}</navMap>"
        "</ncx>"
    ).encode("utf-8")
    entries.append(("OEBPS/content.opf", opf))
    entries.append(("OEBPS/toc.ncx", ncx))

    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return path


def test_open_epub_content_addressed_resume_and_no_clobber(tmp_path: Path) -> None:
    library = tmp_path / "library"
    original = build_epub(
        tmp_path / "book.epub",
        ["en_US"],
        [("Chapter 1", "First body paragraph."), ("Chapter 2", "Second body paragraph.")],
    )
    before_bytes = original.read_bytes()
    before_mtime = original.stat().st_mtime_ns

    with open_epub(original, library) as project:
        first_root = project.root
        assert first_root.parent == library.resolve()
        assert project.setting("target_language") == "vi"
        assert project.setting("source_language") == "en-us"
        expected_chapters, _ = load_epub(original)
        assert [(c.title, c.text, c.included) for c in project.chapters()] == [
            (c.title, c.text, c.included) for c in expected_chapters
        ]
        assert (project.root / "source" / "original.epub").read_bytes() == before_bytes
        project.set_setting("target_language", "fr")

    assert original.read_bytes() == before_bytes
    assert original.stat().st_mtime_ns == before_mtime

    renamed = tmp_path / "different_name.epub"
    renamed.write_bytes(before_bytes)
    with open_epub(renamed, library) as resumed:
        assert resumed.root == first_root
        assert resumed.setting("target_language") == "fr"
        assert len(resumed.chapters()) == 2

    other_dir = tmp_path / "other"
    other_dir.mkdir()
    same_name_other_book = build_epub(
        other_dir / "book.epub",
        ["ja"],
        [("Prologue", "Different book content.")],
    )
    with open_epub(same_name_other_book, library) as other_project:
        assert other_project.root != first_root
        assert other_project.setting("source_language") == "ja"
        assert other_project.setting("target_language") == "vi"


def test_open_epub_source_language_guards(tmp_path: Path) -> None:
    cases = [
        ("und.epub", ["und"], ""),
        ("word.epub", ["English"], ""),
        ("multi.epub", ["en", "zh"], ""),
        ("empty.epub", [], ""),
        ("zh.epub", ["zh-Hans"], "zh-hans"),
    ]
    library = tmp_path / "library"
    for filename, langs, expected in cases:
        epub = build_epub(tmp_path / filename, langs, [("Ch 1", "Hello world.")])
        with open_epub(epub, library) as project:
            assert project.setting("target_language") == "vi"
            assert project.setting("source_language") == expected


def test_open_epub_keeps_nonlinear_chapters_and_omits_ruby_annotations(tmp_path: Path) -> None:
    epub = build_epub(
        tmp_path / "ordered.epub",
        ["ja"],
        [
            ("Chapter 1", "Opening scene"),
            ("Notes", "Extra context"),
            ("Chapter 2", "Before <ruby>漢<rp>(</rp><rt><em>かん</em></rt><rp>)</rp></ruby> after."),
        ],
        nonlinear=(2,),
    )

    with open_epub(epub, tmp_path / "library") as project:
        assert [(c.title, c.text, c.included) for c in project.chapters()] == [
            ("Chapter 1", "Chapter 1\n\nOpening scene", True),
            ("Notes", "Notes\n\nExtra context", False),
            ("Chapter 2", "Chapter 2\n\nBefore 漢 after.", True),
        ]


def test_open_epub_rejects_invalid_and_partial_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = tmp_path / "library"
    missing = tmp_path / "missing.epub"
    with pytest.raises(ValueError):
        open_epub(missing, library)

    txt = tmp_path / "story.txt"
    txt.write_text("Chapter 1\nHello", encoding="utf-8")
    with pytest.raises(ValueError):
        open_epub(txt, library)

    corrupt = tmp_path / "corrupt.epub"
    corrupt.write_bytes(b"not a zip archive")
    with pytest.raises(ValueError):
        open_epub(corrupt, library)
    assert not library.exists() or not any(library.iterdir())

    valid = build_epub(tmp_path / "valid.epub", ["en"], [("Ch 1", "Real story text.")])
    digest = hashlib.sha256(valid.read_bytes()).hexdigest()
    target_dir = library / digest[:24]

    # Empty pre-existing directory must not be mistaken for ready or deleted.
    target_dir.mkdir(parents=True)
    sentinel = target_dir / "keep.txt"
    sentinel.write_text("user file", encoding="utf-8")
    with pytest.raises(ValueError):
        open_epub(valid, library)
    assert sentinel.read_text(encoding="utf-8") == "user file"
    sentinel.unlink()

    # Project DB without imported chapters must not be mistaken for ready.
    with Project(target_dir, create=True):
        pass
    with pytest.raises(ValueError):
        open_epub(valid, library)

    # Project DB with chapters but missing source/original.epub must not be mistaken for ready.
    with Project(target_dir, create=False) as partial:
        partial.edit_chapters([DraftChapter("Ch 1", "Real story text.", True)])
    with pytest.raises(ValueError):
        open_epub(valid, library)

    # Project with mismatched source copy must not be mistaken for ready.
    source_dir = target_dir / "source"
    source_dir.mkdir()
    (source_dir / "original.epub").write_bytes(b"wrong bytes")
    with pytest.raises(ValueError):
        open_epub(valid, library)

    # Project marked as mid-import must not be mistaken for ready even with valid source copy.
    (source_dir / "original.epub").write_bytes(valid.read_bytes())
    with Project(target_dir, create=False) as interrupted:
        interrupted.set_setting("quick_import_state", "importing")
    with pytest.raises(ValueError):
        open_epub(valid, library)

    # Failure during staging leaves no partial target directory and cleans up staging.
    clean_library = tmp_path / "clean_library"
    real_import = Project.import_book

    def fail_once(self: Project, path: Path, chapters: list[DraftChapter]) -> None:
        raise RuntimeError("simulated crash during import")

    monkeypatch.setattr(Project, "import_book", fail_once)
    with pytest.raises(RuntimeError, match="simulated crash"):
        open_epub(valid, clean_library)
    assert list(clean_library.iterdir()) == []

    monkeypatch.setattr(Project, "import_book", real_import)
    with open_epub(valid, clean_library) as recovered:
        assert len(recovered.chapters()) == 1


def test_open_epub_does_not_publish_mismatched_staged_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    epub = build_epub(tmp_path / "book.epub", ["en"], [("Chapter 1", "Original chapter.")])
    replacement = build_epub(tmp_path / "other.epub", ["en"], [("Chapter 1", "Changed chapter.")])
    library = tmp_path / "library"

    def copy_replacement(_src: object, dst: object, length: int = 0) -> None:
        dst.write(replacement.read_bytes())

    monkeypatch.setattr(quick_project.shutil, "copyfileobj", copy_replacement)
    with pytest.raises(ValueError, match="changed during import"):
        open_epub(epub, library)
    assert list(library.iterdir()) == []


def test_restart_keeps_edits_and_reopen_resumes_latest(tmp_path: Path) -> None:
    epub = build_epub(tmp_path / "book.epub", ["en"], [("Ch 1", "Original words.")])
    library = tmp_path / "library"
    with open_epub(epub, library) as old:
        old.edit_chapters([DraftChapter("Edited title", "Edited words.", True)])
        export = old.root / "ban-dich.vi.txt"
        export.write_text("Edited translation", encoding="utf-8")
        with open_epub(old.root / "source" / "original.epub", library, restart=True) as fresh:
            assert fresh.root != old.root and fresh.chapters()[0].title == "Ch 1"
            assert not (fresh.root / export.name).exists()
        assert old.chapters()[0].title == "Edited title"
        assert export.read_text(encoding="utf-8") == "Edited translation"
    with open_epub(epub, library) as resumed:
        assert resumed.root == fresh.root
    with open_epub(epub, library, restart=True) as newer:
        assert newer.root not in {old.root, fresh.root}
