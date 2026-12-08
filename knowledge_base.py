"""
A tiny local "internal docs" search index over the markdown files in docs/.

Each doc is split into sections on `## ` headings and scored with plain
TF-IDF, which is enough to give the agent realistic retrieval behavior:
relevant hits, near-misses, and queries that match nothing. Having a fixed,
known corpus also makes answers checkable later (did the agent ground its
answer in the doc it retrieved?).
"""

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

DOCS_DIR = Path(__file__).parent / "docs"

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for",
    "from", "how", "i", "if", "in", "is", "it", "many", "me", "much", "my", "of",
    "on", "or", "our", "the", "their", "there", "this", "to", "we", "what",
    "when", "where", "which", "who", "why", "with", "you", "your",
}


@dataclass
class Section:
    doc_id: str
    doc_title: str
    heading: str
    text: str
    terms: Counter


def _tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOPWORDS]


def _load_sections() -> list[Section]:
    sections = []
    for path in sorted(DOCS_DIR.glob("*.md")):
        raw = path.read_text()
        title_match = re.search(r"^# (.+)$", raw, re.MULTILINE)
        doc_title = title_match.group(1).strip() if title_match else path.stem
        for chunk in re.split(r"^## ", raw, flags=re.MULTILINE)[1:]:
            heading, _, body = chunk.partition("\n")
            body = " ".join(body.split())
            sections.append(
                Section(
                    doc_id=path.stem,
                    doc_title=doc_title,
                    heading=heading.strip(),
                    text=body,
                    terms=Counter(_tokenize(f"{heading} {heading} {body}")),
                )
            )
    return sections


_SECTIONS = _load_sections()
_DOC_FREQ = Counter(term for s in _SECTIONS for term in set(s.terms))


def _idf(term: str) -> float:
    return math.log((1 + len(_SECTIONS)) / (1 + _DOC_FREQ[term])) + 1


def search(query: str, top_k: int = 3) -> list[dict]:
    query_terms = _tokenize(query)
    scored = []
    for section in _SECTIONS:
        score = sum(
            (1 + math.log(section.terms[t])) * _idf(t)
            for t in query_terms
            if section.terms[t]
        )
        if score > 0:
            scored.append((score, section))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [
        {
            "doc_id": s.doc_id,
            "doc_title": s.doc_title,
            "section": s.heading,
            "snippet": s.text[:300],
            "score": round(score, 2),
        }
        for score, s in scored[:top_k]
    ]


def list_doc_ids() -> list[str]:
    return sorted({s.doc_id for s in _SECTIONS})


def read(doc_id: str) -> str:
    path = DOCS_DIR / f"{doc_id}.md"
    if doc_id not in list_doc_ids() or not path.exists():
        raise KeyError(
            f"no document with doc_id '{doc_id}'. Known doc_ids: {', '.join(list_doc_ids())}"
        )
    return path.read_text()
