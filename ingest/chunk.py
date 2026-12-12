"""Split page records into clause-sized chunks. A chunk never crosses a page,
so its page number is always exact."""
import json
import re
from pathlib import Path

PAGES = Path("data/index/pages.jsonl")
CHUNKS = Path("data/index/chunks.jsonl")
TARGET_WORDS = 180
MAX_WORDS = 260

# Lines that start a new clause: "1.", "8.2.1", "B.", "(a)", "iv)", "10)"
CLAUSE_START = re.compile(r"^(\d+(\.\d+)+\.?|\d{1,2}[.)]|[A-Z]\.|\(?[a-z]{1,4}\))\s")
HEADING = re.compile(r"^([A-J]\.\s+[A-Z].{5,80}|(CHAPTER|Chapter|Section|SECTION)\s+\w+.{0,80})$")
# RA Regulation footnotes quote the OLD wording; never treat it as current.
OLD_WORDING = re.compile(r"Prior to (its|the) (substitution|omission).*", re.DOTALL)
# The NSE letterhead repeats on every page and only adds noise.
LETTERHEAD = re.compile(r"^National Stock Exchange of India Limited$", re.MULTILINE)


def split_long(block: str) -> list[str]:
    words = block.split()
    return [" ".join(words[i:i + MAX_WORDS]) for i in range(0, len(words), MAX_WORDS)]


def split_page(text: str) -> list[str]:
    blocks, current = [], []
    for line in text.splitlines():
        if CLAUSE_START.match(line) and current:
            blocks.append("\n".join(current))
            current = []
        current.append(line)
    if current:
        blocks.append("\n".join(current))

    # Merge neighbouring small clauses so each chunk has enough context.
    chunks, buffer = [], ""
    for block in blocks:
        if buffer and len(buffer.split()) + len(block.split()) > TARGET_WORDS:
            chunks.append(buffer)
            buffer = ""
        buffer = f"{buffer}\n{block}".strip()
    if buffer:
        chunks.append(buffer)

    result = []
    for chunk in chunks:
        result += [chunk] if len(chunk.split()) <= MAX_WORDS else split_long(chunk)
    return result


def build_chunks(pages: list[dict]) -> list[dict]:
    chunks, heading, previous_document = [], "", None
    for page in pages:
        document = page["document"]
        if document != previous_document:
            heading, previous_document = "", document
        text = LETTERHEAD.sub("", OLD_WORDING.sub("", page["text"])).strip()
        for index, piece in enumerate(split_page(text)):
            found = [line for line in piece.splitlines() if HEADING.match(line)]
            chunks.append({
                "id": f"{document[:2]}-p{page['page'] or 0}-{index}",
                "document": document,
                "page": page["page"],
                "heading": found[0] if found else heading,
                "text": piece,
            })
            if found:
                heading = found[-1]
    return chunks


def main():
    with PAGES.open(encoding="utf-8") as f:
        pages = [json.loads(line) for line in f]
    chunks = build_chunks(pages)
    with CHUNKS.open("w", encoding="utf-8") as out:
        for chunk in chunks:
            out.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    print(f"Wrote {len(chunks)} chunks to {CHUNKS}")


if __name__ == "__main__":
    main()
