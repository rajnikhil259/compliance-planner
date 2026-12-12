"""Check citations. Code proves each quote is on the page; a model then judges
whether the quote actually supports the claim."""
import json
import logging
import re
from pathlib import Path

from rapidfuzz import fuzz

PAGES = Path("data/index/pages.jsonl")
MIN_SCORE = 92  # tolerates small OCR differences
MIN_WORDS = 3
NEGATIONS = {"not", "no", "never", "nor", "without", "cannot", "wouldn", "shouldn",
             "isn", "don", "doesn", "won"}
SECTIONS = {"plan": ("step", "why"), "not_allowed": ("what", "alternative")}
log = logging.getLogger("verify")


def load_pages(path: Path = PAGES) -> dict:
    with path.open(encoding="utf-8") as f:
        records = [json.loads(line) for line in f]
    return {(r["document"], r["page"]): r["text"] for r in records}


def normalise(text: str) -> str:
    """Lower-case words only, so line breaks and punctuation do not matter."""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def negations(text: str) -> list[str]:
    return sorted(w for w in text.split() if w in NEGATIONS)


def on_page(quote: str, page_text: str) -> bool:
    q, page = normalise(quote), normalise(page_text)
    if len(q.split()) < MIN_WORDS:
        return False
    if f" {q} " in f" {page} ":
        return True
    match = fuzz.partial_ratio_alignment(q, page)
    if not match or match.score < MIN_SCORE or len(q) > len(page):
        return False
    window = page[match.dest_start:match.dest_end]
    # A near match must never add or drop a "not": that reverses the rule.
    return negations(q) == negations(window)


def locate(citation: dict, pages: dict) -> list[dict]:
    """Return verified citations, or an empty list if the quote cannot be found.
    A quote stitched with "..." is split, and every part must be found."""
    parts = [p.strip() for p in re.split(r"\.\.\.|\u2026", citation["quote"]) if p.strip()]
    document = citation["document"]
    found = []
    for part in parts:
        candidates = [citation["page"]] + [p for d, p in pages if d == document]
        page = next((p for p in candidates if on_page(part, pages.get((document, p), ""))), False)
        if page is False:  # None is a real page value for Word files
            return []
        found.append({"document": document, "page": page, "quote": part})
    return found


def check_quotes(answer: dict, pages: dict) -> dict:
    for section, fields in SECTIONS.items():
        kept = []
        for item in answer[section]:
            citations = [good for c in item["citations"] for good in locate(c, pages)]
            if citations:
                kept.append(item | {"citations": citations})
            else:
                reject(answer, item[fields[0]], "The quoted text was not found in the document.")
        answer[section] = kept
    return answer


def reject(answer: dict, claim: str, reason: str) -> None:
    log.warning("Rejected claim: %s | %s", claim, reason)
    answer["open_questions"].append({"question": f"Could not verify: {claim}",
                                     "why_unclear": reason})


def context(citation: dict, pages: dict, width: int = 200) -> str:
    """The text around a quote, so the judge can see who the rule applies to."""
    text = " ".join(pages[(citation["document"], citation["page"])].split())
    match = fuzz.partial_ratio_alignment(citation["quote"].lower(), text.lower())
    return text[max(0, match.dest_start - width):match.dest_end + width]


def judge_input(answer: dict, pages: dict) -> str:
    blocks = []
    for section, (first, second) in SECTIONS.items():
        for number, item in enumerate(answer[section]):
            label = "STEP" if section == "plan" else "FORBIDDEN"
            evidence = "\n".join(f'- quote: "{c["quote"]}"\n  context: {context(c, pages)}'
                                 for c in item["citations"])
            blocks.append(f"id: {section}-{number}\n{label}: {item[first]}\n"
                          f"detail: {item[second]}\n{evidence}")
    return "\n\n".join(blocks)


def apply_verdicts(answer: dict, verdicts: list[dict]) -> dict:
    by_id = {str(v.get("id")): v for v in verdicts}
    for section, fields in SECTIONS.items():
        kept = []
        for number, item in enumerate(answer[section]):
            verdict = by_id.get(f"{section}-{number}")
            if verdict and verdict.get("supported") is True:
                kept.append(item)
            else:  # a missing verdict counts as unsupported
                reason = (verdict or {}).get("reason") or "No verdict from the checker."
                reject(answer, item[fields[0]], str(reason))
        answer[section] = kept
    return answer
