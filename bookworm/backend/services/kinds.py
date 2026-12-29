"""What type of book it is. Speeds are only fair to compare within one."""
import json
import re
from typing import Optional

import models

FICTION, GENERAL, DENSE = "fiction", "general", "dense"
KINDS = (FICTION, GENERAL, DENSE)

# Tried in this order on what the book says it's about, so "English fiction, history and
# criticism" is dense and "Philosophical fiction" isn't.
_RULES = [(kind, re.compile(rf"\b({words})", re.I)) for kind, words in (
    (DENSE, r"criticism|literary (theory|studies)|critical theory"),
    (GENERAL, r"non-?\s?fiction"),
    (FICTION, r"fiction|novels?\b|fantasy|thrillers?|mystery|mysteries|romance|short stories|fairy tales|horror"
              r"|poetry|poems|dystopia|sci-?fi|detective"),
    (DENSE, r"philosoph|ethics|metaphysics|epistemology|logic\b|theology|linguistics|mathemati|calculus|algebra"
            r"|statistics|physics|chemistry|engineering|computers?\b|computer science|programming|software"
            r"|machine learning|artificial intelligence|electronics|technical|textbooks?|reference|law\b"
            r"|economic theory|political theory|political science"),
    (GENERAL, r"biograph|autobiograph|memoirs?|history|business|self-?\s?help|psychology|science|nature|travel"
              r"|cook|health|sports?\b|essays|journalism|politics|economics|religion|true crime|music|art\b"
              r"|personal (growth|development|finance)|parenting|social|education|current events"),
)]
# A title says less, so only words that hardly ever mean anything else count.
_TITLES = [(kind, re.compile(rf"\b({words})\b", re.I)) for kind, words in (
    (FICTION, r"a novel|a novella|short stories|and other stories"),
    (DENSE, r"textbook|introduction to (algorithms|logic|philosophy|statistics)|philosophical investigations"
            r"|programming|(critique|phenomenology|metaphysics) of"),
    (GENERAL, r"a memoir|a biography|an autobiography|a (short |brief )?history of"),
)]


def guess(book: models.Book) -> Optional[str]:
    """None when there's nothing to go by: better to ask than to make one up."""
    try:
        about = "; ".join(str(g) for g in json.loads(book.genres or "[]"))
    except (ValueError, TypeError):
        about = ""
    for text, rules in ((about, _RULES), (book.title or "", _TITLES)):
        for kind, rule in rules:
            if rule.search(text):
                return kind
    return None


def kind_of(book: models.Book) -> Optional[str]:
    return book.kind if book.kind in KINDS else guess(book)
