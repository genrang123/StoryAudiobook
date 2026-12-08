from __future__ import annotations

import codecs
import io
from pathlib import Path
import zipfile

import pytest
from pypdf import PdfReader, PdfWriter

from story_audiobook.projects.importers import DraftChapter, load_story, split_txt


def _write_epub(path: Path, entries: list[tuple[str, bytes]]) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)


def test_txt_decoding_and_chapter_splitting(tmp_path: Path) -> None:
    utf16_path = tmp_path / "bilingual.txt"
    sample = (
        "Book Subtitle\n"
        "Author Name\n\n"
        "Chapter 1: Dawn\n"
        "Chapter 1 was his favorite sentence.\n"
        "First line with non-BMP \U00020000.\n\n"
        "Chương 2: Khởi đầu\n"
        "Chương trình hôm nay vẫn tiếp tục.\n\n"
        "第三章 初见\n"
        "第一次见面的时候。\n"
    )
    utf16_path.write_bytes(codecs.BOM_UTF16_LE + sample.encode("utf-16-le"))

    chapters = load_story(utf16_path)
    assert chapters == [
        DraftChapter(title="Front Matter", text="Book Subtitle\nAuthor Name", included=True),
        DraftChapter(
            title="Chapter 1: Dawn",
            text="Chapter 1: Dawn\nChapter 1 was his favorite sentence.\nFirst line with non-BMP \U00020000.",
            included=True,
        ),
        DraftChapter(
            title="Chương 2: Khởi đầu",
            text="Chương 2: Khởi đầu\nChương trình hôm nay vẫn tiếp tục.",
            included=True,
        ),
        DraftChapter(
            title="第三章 初见",
            text="第三章 初见\n第一次见面的时候。",
            included=True,
        ),
    ]

    plain = split_txt("Just a quiet paragraph.\nAnother line without headings.")
    assert plain == [
        DraftChapter(
            title="Full Text",
            text="Just a quiet paragraph.\nAnother line without headings.",
            included=True,
        )
    ]

    legacy_path = tmp_path / "legacy.txt"
    legacy_path.write_bytes("Prologue\nCaf\xe9".encode("cp1252"))
    assert load_story(legacy_path, encoding="cp1252") == [
        DraftChapter(title="Prologue", text="Prologue\nCafé", included=True)
    ]

    bad_utf8 = tmp_path / "broken.txt"
    bad_utf8.write_bytes(b"valid prefix \xff\xfe\xfd")
    with pytest.raises(ValueError):
        load_story(bad_utf8)


def test_epub_spine_order_nav_titles_and_metadata_filtering(tmp_path: Path) -> None:
    epub_path = tmp_path / "novel.epub"
    container_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        b"<rootfiles>"
        b'<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        b"</rootfiles>"
        b"</container>"
    )
    encryption_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        b'<EncryptedData xmlns="http://www.w3.org/2001/04/xmlenc#">'
        b'<EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>'
        b"<CipherData><CipherReference URI=\"OEBPS/Fonts/book.woff2\"/></CipherData>"
        b"</EncryptedData>"
        b"</encryption>"
    )
    opf_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<package version="3.0" xmlns="http://www.idpf.org/2007/opf">'
        b"<manifest>"
        b'<item id="nav" href="Text/nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        b'<item id="cover" href="Text/cover.xhtml" media-type="application/xhtml+xml"/>'
        b'<item id="preface" href="Text/preface.xhtml" media-type="application/xhtml+xml"/>'
        b'<item id="ch1" href="Text/ch1.xhtml" media-type="application/xhtml+xml"/>'
        b'<item id="ch2" href="Text/ch2.xhtml" media-type="application/xhtml+xml"/>'
        b'<item id="copy" href="Text/copyright.xhtml" media-type="application/xhtml+xml"/>'
        b'<item id="font" href="Fonts/book.woff2" media-type="font/woff2"/>'
        b"</manifest>"
        b"<spine>"
        b'<itemref idref="cover"/>'
        b'<itemref idref="nav"/>'
        b'<itemref idref="preface"/>'
        b'<itemref idref="ch1"/>'
        b'<itemref idref="ch2"/>'
        b'<itemref idref="copy"/>'
        b"</spine>"
        b"<guide>"
        b'<reference type="cover" href="Text/cover.xhtml"/>'
        b'<reference type="preface" href="Text/preface.xhtml"/>'
        b"</guide>"
        b"</package>"
    )
    nav_xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
        "<body>"
        '<nav epub:type="toc"><ol>'
        '<li><a href="preface.xhtml">Lời tựa</a></li>'
        '<li><a href="ch1.xhtml">Chapter One</a>'
        '<ol><li><a href="ch1.xhtml#part-b">Part B</a></li></ol></li>'
        '<li><a href="ch2.xhtml">第二章</a></li>'
        "</ol></nav>"
        '<nav epub:type="landmarks"><ol>'
        '<li><a epub:type="copyright-page" href="copyright.xhtml">Copyright</a></li>'
        "</ol></nav>"
        "</body></html>"
    ).encode("utf-8")

    # Write ZIP members intentionally out of spine order.
    _write_epub(
        epub_path,
        [
            ("mimetype", b"application/epub+zip"),
            ("OEBPS/Text/ch2.xhtml", "<html><body><h2>第二章</h2><p>汉字 &amp; \U00020000</p></body></html>".encode("utf-8")),
            ("OEBPS/Text/copyright.xhtml", b"<html><body><p>All rights reserved.</p></body></html>"),
            (
                "OEBPS/Text/ch1.xhtml",
                b"<html><head><style>.x{}</style><script>bad()</script></head>"
                b"<body><h1>Heading One</h1><p>Para one.<br/>Line two.</p>"
                b'<script>alert("xss")</script><p id="part-b">Para two.</p></body></html>',
            ),
            ("OEBPS/Text/preface.xhtml", "<html><body><h1>Lời tựa</h1><p>Mở đầu truyện.</p></body></html>".encode("utf-8")),
            ("OEBPS/Text/cover.xhtml", b"<html><body><p>Cover Page</p></body></html>"),
            ("OEBPS/Text/nav.xhtml", nav_xhtml),
            ("OEBPS/Fonts/book.woff2", b"obfuscated-font-bytes"),
            ("OEBPS/content.opf", opf_xml),
            ("META-INF/encryption.xml", encryption_xml),
            ("META-INF/container.xml", container_xml),
        ],
    )

    chapters = load_story(epub_path)
    assert chapters == [
        DraftChapter(title="Lời tựa", text="Lời tựa\n\nMở đầu truyện.", included=True),
        DraftChapter(
            title="Chapter One",
            text="Heading One\n\nPara one.\nLine two.\n\nPara two.",
            included=True,
        ),
        DraftChapter(title="第二章", text="第二章\n\n汉字 & \U00020000", included=True),
    ]


def test_epub_rejects_drm_and_unsafe_paths(tmp_path: Path) -> None:
    encrypted_epub = tmp_path / "drm.epub"
    container_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        b"<rootfiles>"
        b'<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>'
        b"</rootfiles></container>"
    )
    encryption_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        b'<EncryptedData xmlns="http://www.w3.org/2001/04/xmlenc#">'
        b'<EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/>'
        b'<CipherData><CipherReference URI="ch1.xhtml"/></CipherData>'
        b"</EncryptedData></encryption>"
    )
    opf_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<package version="3.0" xmlns="http://www.idpf.org/2007/opf">'
        b'<manifest><item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/></manifest>'
        b'<spine><itemref idref="c1"/></spine></package>'
    )
    _write_epub(
        encrypted_epub,
        [
            ("META-INF/container.xml", container_xml),
            ("META-INF/encryption.xml", encryption_xml),
            ("content.opf", opf_xml),
            ("ch1.xhtml", b"ciphertext"),
        ],
    )

    with pytest.raises(ValueError, match="Encrypted"):
        load_story(encrypted_epub)

    with pytest.raises(ValueError, match="encoding"):
        load_story(encrypted_epub, encoding="utf-8")

    traversal_epub = tmp_path / "traversal.epub"
    traversal_opf = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<package version="3.0" xmlns="http://www.idpf.org/2007/opf">'
        b'<manifest><item id="c1" href="../escape.xhtml" media-type="application/xhtml+xml"/></manifest>'
        b'<spine><itemref idref="c1"/></spine></package>'
    )
    _write_epub(
        traversal_epub,
        [
            ("META-INF/container.xml", container_xml),
            ("content.opf", traversal_opf),
        ],
    )
    with pytest.raises(ValueError, match="escapes"):
        load_story(traversal_epub)


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_epub_rejects_utf16_entity_declarations(tmp_path: Path, encoding: str) -> None:
    epub_path = tmp_path / "entity.epub"
    container = (
        '<!DOCTYPE container [<!ENTITY package "content.opf">]>'
        '<container><rootfiles><rootfile full-path="&package;"/></rootfiles></container>'
    ).encode(encoding)
    _write_epub(epub_path, [("META-INF/container.xml", container)])

    with pytest.raises(ValueError, match="Unsafe XML entity declaration"):
        load_story(epub_path)

def _pdf_stream(data: bytes) -> bytes:
    return (
        b"<< /Length " + str(len(data)).encode("ascii") + b" >>\nstream\n" + data + b"\nendstream"
    )

def _pdf_bytes(pages: list[list[str]]) -> bytes:
    """Build a real PDF whose text layer uses a Type0 font with a ToUnicode CMap."""

    chars = sorted({ch for page in pages for line in page for ch in line} | {" "})
    cids = {ch: index + 1 for index, ch in enumerate(chars)}
    bfchars = "".join(
        f"<{cid:04X}> <{ch.encode('utf-16-be').hex().upper()}>\n" for ch, cid in cids.items()
    )
    cmap = (
        b"/CIDInit /ProcSet findresource begin\n"
        b"12 dict begin\n"
        b"begincmap\n"
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        b"/CMapName /Adobe-Identity-UCS def\n"
        b"/CMapType 2 def\n"
        b"1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        + f"{len(cids)} beginbfchar\n".encode("ascii")
        + bfchars.encode("ascii")
        + b"endbfchar\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    )

    def content(lines: list[str]) -> bytes:
        if not lines:
            return b""
        parts = [b"BT\n/F1 12 Tf\n72 740 Td\n"]
        for index, line in enumerate(lines):
            if index:
                parts.append(b"0 -20 Td\n")
            codes = "".join(f"{cids[ch]:04X}" for ch in line).encode("ascii")
            parts.append(b"<" + codes + b"> Tj\n")
        parts.append(b"ET\n")
        return b"".join(parts)

    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type0 /BaseFont /FixtureFont /Encoding /Identity-H "
        b"/DescendantFonts [4 0 R] /ToUnicode 5 0 R >>",
        4: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /FixtureFont "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        b"/DW 1000 /FontDescriptor 6 0 R >>",
        5: _pdf_stream(cmap),
        6: b"<< /Type /FontDescriptor /FontName /FixtureFont /Flags 32 "
        b"/FontBBox [0 0 1000 1000] /ItalicAngle 0 /Ascent 800 /Descent -200 "
        b"/CapHeight 700 /StemV 80 >>",
    }
    kids: list[str] = []
    for index, lines in enumerate(pages):
        page_number = 7 + index * 2
        content_number = page_number + 1
        kids.append(f"{page_number} 0 R")
        objects[page_number] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_number} 0 R >>"
        ).encode("ascii")
        objects[content_number] = _pdf_stream(content(lines))
    objects[2] = (
        f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>"
    ).encode("ascii")

    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode("ascii") + objects[number] + b"\nendobj\n"

    size = max(objects) + 1
    xref_offset = len(out)
    out += f"xref\n0 {size}\n".encode("ascii")
    out += b"0000000000 65535 f \n"
    for number in range(1, size):
        out += f"{offsets[number]:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)

def _normalized(text: str) -> str:
    return " ".join(text.split())

def test_pdf_text_layer_order_and_chapter_splitting(tmp_path: Path) -> None:
    pdf_path = tmp_path / "novel.pdf"
    pdf_path.write_bytes(
        _pdf_bytes(
            [
                ["Prologue", "The rain fell on the old town."],
                ["Chapter 1: Dawn", "Chapter 1 was his favorite sentence.", "Café naïve."],
                [
                    "Chương 2: Khởi đầu",
                    "Chương trình hôm nay vẫn tiếp tục.",
                    "第三章 初见",
                    "第一次见面的时候。",
                ],
            ]
        )
    )

    chapters = load_story(pdf_path)
    assert [chapter.title for chapter in chapters] == [
        "Prologue",
        "Chapter 1: Dawn",
        "Chương 2: Khởi đầu",
        "第三章 初见",
    ]
    assert [_normalized(chapter.text) for chapter in chapters] == [
        "Prologue The rain fell on the old town.",
        "Chapter 1: Dawn Chapter 1 was his favorite sentence. Café naïve.",
        "Chương 2: Khởi đầu Chương trình hôm nay vẫn tiếp tục.",
        "第三章 初见 第一次见面的时候。",
    ]
    assert all(chapter.included for chapter in chapters)

def test_pdf_rejects_encrypted_malformed_and_textless_files(tmp_path: Path) -> None:
    encrypted_path = tmp_path / "locked.pdf"
    writer = PdfWriter(
        clone_from=PdfReader(io.BytesIO(_pdf_bytes([["Chapter 1: Dawn", "Locked text."]])))
    )
    writer.encrypt("secret", algorithm="RC4-128")
    with encrypted_path.open("wb") as handle:
        writer.write(handle)

    with pytest.raises(ValueError, match="password-protected"):
        load_story(encrypted_path)

    malformed_path = tmp_path / "broken.pdf"
    malformed_path.write_bytes(b"%PDF-1.7\nthis is not a valid document\n%%EOF")
    with pytest.raises(ValueError, match="malformed PDF|no readable pages"):
        load_story(malformed_path)

    textless_path = tmp_path / "scan.pdf"
    textless_path.write_bytes(_pdf_bytes([[]]))
    with pytest.raises(ValueError, match="no extractable text"):
        load_story(textless_path)

    with pytest.raises(ValueError, match="encoding"):
        load_story(textless_path, encoding="utf-8")


def test_epub_enforces_total_budget_across_nav_documents_and_dedups_nav(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from story_audiobook.projects import importers

    container_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        b'<rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
        b"</container>"
    )
    nav_xhtml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
        b'<body><nav epub:type="toc"><ol><li><a href="ch1.xhtml">Ch 1</a></li></ol></nav>'
        + b"<!-- " + b"x" * 600 + b" --></body></html>"
    )
    ch1_xhtml = b'<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Hello world.</p></body></html>'

    dedup_opf = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<package version="3.0" xmlns="http://www.idpf.org/2007/opf"><manifest>'
        b'<item id="n1" href="nav1.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        b'<item id="n2" href="nav1.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        b'<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
        b"</manifest><spine><itemref idref=\"c1\"/></spine></package>"
    )
    dedup_epub = tmp_path / "dedup.epub"
    _write_epub(dedup_epub, [
        ("META-INF/container.xml", container_xml),
        ("content.opf", dedup_opf),
        ("nav1.xhtml", nav_xhtml),
        ("ch1.xhtml", ch1_xhtml),
    ])

    bomb_opf = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<package version="3.0" xmlns="http://www.idpf.org/2007/opf"><manifest>'
        b'<item id="n1" href="nav1.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        b'<item id="n2" href="nav2.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        b'<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
        b"</manifest><spine><itemref idref=\"c1\"/></spine></package>"
    )
    bomb_epub = tmp_path / "bomb.epub"
    _write_epub(bomb_epub, [
        ("META-INF/container.xml", container_xml),
        ("content.opf", bomb_opf),
        ("nav1.xhtml", nav_xhtml),
        ("nav2.xhtml", nav_xhtml),
        ("ch1.xhtml", ch1_xhtml),
    ])

    monkeypatch.setattr(importers, "_MAX_TOTAL_EPUB_BYTES", len(container_xml) + len(dedup_opf) + len(nav_xhtml) + len(ch1_xhtml) + 64)
    chapters = load_story(dedup_epub)
    assert len(chapters) == 1 and chapters[0].title == "Ch 1"

    with pytest.raises(ValueError, match="exceeds safety limit"):
        load_story(bomb_epub)
