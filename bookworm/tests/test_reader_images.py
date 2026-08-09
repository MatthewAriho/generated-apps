"""Regression: in-book images (B4) + attach-picture-to-highlight (B10).

--- B4: images broken in PAGES mode ---
Pages mode serialises a section's DOM into the main document, so relative image
paths ("../images/foo.jpg") resolve against the APP origin and 404 — the book
looked like a plain text conversion with broken images. Scroll mode was fine
because epub.js substitutes blob URLs itself.

The old code did:
    new URL(src, section.url).href  ->  archive.getBlob(thatFullUrl)
Archive.getBlob() does `url.substr(1)` — it strips a leading slash and treats
the rest as a ZIP ENTRY PATH. Handing it "http://host/OEBPS/..." chopped the
"h" and never matched any entry, and a bare `catch {}` swallowed the failure.

Fix: resolveZipPath() joins the relative href against the section path inside
the zip namespace, and the result is passed as "/" + path. Verified on the real
"Demon in White" epub: naturalWidth went 0 -> 1190.

--- B10: attached pictures ---
Annotations live in localStorage (~5MB/origin). A raw phone photo is several MB
and ~33% larger again as base64, so images are downscaled to ANN_IMAGE_MAX_PX
and JPEG-encoded before storage (verified: 1600x1200 -> 1024x768, 24KB).
saveAnnotations() returns a success flag so a quota rejection rolls back and
tells the user, instead of silently losing the highlight.
"""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src" / "components" / "ReaderEpub.ts"


def _src() -> str:
    assert SRC.is_file(), f"missing {SRC}"
    return SRC.read_text()


# ── B4 ──────────────────────────────────────────────────────────────────────

def test_zip_path_resolver_exists():
    text = _src()
    assert "function resolveZipPath" in text, (
        "resolveZipPath() missing — relative in-book image paths will resolve "
        "against the app origin and 404 in pages mode."
    )


def test_getblob_called_with_leading_slash_zip_path():
    """Archive.getBlob() strips the first char; it needs '/'+zipPath."""
    text = _src()
    assert re.search(r'getBlob\(\s*"/"\s*\+', text), (
        'archive.getBlob() must be called as getBlob("/" + zipPath). It does '
        "url.substr(1) internally, so a full http:// URL (the old bug) is "
        "mangled and never matches a zip entry."
    )
    assert not re.search(r"getBlob\(\s*new URL\(", text), (
        "getBlob() is being handed a full URL again — that was the original "
        "broken-image bug."
    )


def test_pages_mode_fixes_images_on_chapter_load():
    text = _src()
    m = re.search(r"async function loadChapter\(.*?\n\}", text, re.S)
    assert m, "loadChapter() not found"
    assert "fixChapterImages" in m.group(0), (
        "loadChapter() no longer rewrites image sources; pages mode will show "
        "broken images again."
    )


def test_blob_urls_are_revoked():
    """Every open would otherwise leak one object URL per image."""
    text = _src()
    assert "releaseBlobUrls" in text and "revokeObjectURL" in text, (
        "image blob URLs are never revoked — reopening books leaks memory."
    )


# ── B10 ─────────────────────────────────────────────────────────────────────

def test_attached_images_are_downscaled_before_storage():
    text = _src()
    assert "ANN_IMAGE_MAX_PX" in text and "compressImageFile" in text, (
        "attached highlight pictures must be downscaled/compressed; a raw "
        "photo would blow the localStorage quota and take other highlights "
        "with it."
    )
    m = re.search(r"ANN_IMAGE_MAX_PX\s*=\s*(\d+)", text)
    assert m and int(m.group(1)) <= 2048, "ANN_IMAGE_MAX_PX unreasonably large"


def test_save_reports_quota_failure_instead_of_silently_losing_data():
    text = _src()
    m = re.search(r"function saveAnnotations\(\).*?\n\}", text, re.S)
    assert m, "saveAnnotations() not found"
    body = m.group(0)
    assert "try" in body and "return false" in body, (
        "saveAnnotations() must catch the quota error and report failure; "
        "otherwise an over-quota write silently drops the highlight."
    )
    commit = re.search(r"function commitAnnotation\(.*?\n\}", text, re.S)
    assert commit and "saveAnnotations()" in commit.group(0), "commit must save"
    assert "storage full" in text.lower(), (
        "commitAnnotation should surface a quota failure to the user."
    )
