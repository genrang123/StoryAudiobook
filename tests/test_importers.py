from __future__ import annotations

import codecs
from pathlib import Path
import zipfile

import pytest

from story_audiobook.importers import DraftChapter, load_story, split_txt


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
