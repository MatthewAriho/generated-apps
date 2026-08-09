"""Guard: no undefined names anywhere in the backend.

This exists because of a real outage I caused. Refactoring the library scan into
a shared helper renamed `current_user.id` -> `owner_id`, but the replacement was
applied across the whole file instead of just the new function. Four endpoints —
list_books, get_book, update_book, update_shelf — were left referencing an
`owner_id` that didn't exist in their scope.

Python only raises NameError when the line executes, so nothing failed at import
or at startup. The app booted fine and every one of those endpoints 500'd at
runtime. The visible symptom was "Your library is empty" while the scan
simultaneously reported "2 already in your library" — the list endpoint was
erroring, not returning an empty list.

Unit tests didn't catch it because they don't execute those handlers. A static
undefined-name check does, and it covers the whole backend rather than the one
file that happened to break.
"""
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"

pytest.importorskip("pyflakes", reason="pyflakes provides the undefined-name check")


def test_no_undefined_names_in_backend():
    proc = subprocess.run(
        [sys.executable, "-m", "pyflakes", str(BACKEND)],
        capture_output=True, text=True,
    )
    offenders = [
        line for line in (proc.stdout + proc.stderr).splitlines()
        if "undefined name" in line
    ]
    assert not offenders, (
        "undefined name(s) found — these raise NameError only when the line runs, "
        "so the app starts normally and the endpoint 500s in production:\n  "
        + "\n  ".join(offenders)
    )


def test_scan_helper_owns_its_parameter():
    """The specific regression: only scan_library_folder may use owner_id."""
    import ast

    src = (BACKEND / "routers" / "books.py").read_text()
    tree = ast.parse(src)
    leaked = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        seg = ast.get_source_segment(src, node) or ""
        if "owner_id" not in seg:
            continue
        if "owner_id" not in {a.arg for a in node.args.args}:
            leaked.append(node.name)
    assert not leaked, (
        f"these functions reference owner_id without taking it as a parameter: "
        f"{leaked}. They will raise NameError at request time."
    )


def test_junk_embedded_titles_are_rejected():
    """PDF/epub metadata titles are often converter watermarks.

    A real import produced the library entry:
        'Converted to "PDF" by ->MKM<-\\n'
    for Children of Dune, because the PDF's embedded title was the converting
    tool's watermark. The filename is the better source when the embedded value
    is junk, empty, or mostly symbols.
    """
    import ast as _ast
    src = (BACKEND / "routers" / "books.py").read_text()
    assert "_clean_title" in src, "title sanitiser missing"
    start = src.index("_JUNK_TITLE_PATTERNS")
    end = src.index("def book_to_response(")
    ns = {"Optional": __import__("typing").Optional}
    exec(src[start:end], ns)  # noqa: S102 — evaluating our own helper under test
    clean = ns["_clean_title"]

    assert clean('Converted to "PDF" by ->MKM<-\n', "Children of Dune") == "Children of Dune"
    assert clean("->MKM<-", "fallback") == "fallback"
    assert clean("Microsoft Word - doc.docx", "fallback") == "fallback"
    assert clean("", "fallback") == "fallback"
    # Legitimate titles must survive, including whitespace tidying.
    assert clean("  Dune Messiah \n", "fallback") == "Dune Messiah"
    assert clean("The Name of the Wind", "fallback") == "The Name of the Wind"


def test_both_import_paths_use_the_sanitiser():
    src = (BACKEND / "routers" / "books.py").read_text()
    assert src.count("_clean_title(") >= 3, (
        "upload and scan must both sanitise titles (plus the helper definition)"
    )
