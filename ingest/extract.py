"""Turn the source documents into one clean text record per page.

Two problems in these files make plain extraction unsafe:
1. Some NSE lines are stored as small images, so the text layer skips them.
2. SEBI document 16 keeps deleted wording on the page, struck through.
"""
import json
import os
import re
import shutil
from pathlib import Path

import pdfplumber
import pytesseract
from docx import Document

DOCS_DIR = Path("documents")
OUTPUT = Path("data/index/pages.jsonl")
DPI = 300
NOISE = re.compile(r"^(page \d+ of \d+|non-confidential|continuation sheet)$", re.IGNORECASE)
WINDOWS_TESSERACT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


def find_tesseract() -> str:
    for path in (os.getenv("TESSERACT_CMD"), shutil.which("tesseract"), WINDOWS_TESSERACT):
        if path and Path(path).exists():
            return path
    raise SystemExit("Tesseract not found. Install it or set TESSERACT_CMD.")


def remove_struck_text(page):
    """Drop characters that have a thin line through their middle."""
    lines = [r for r in page.rects + page.lines
             if r["bottom"] - r["top"] <= 1.5 and r["x1"] - r["x0"] > 3]

    def keep(obj):
        if obj["object_type"] != "char":
            return True
        middle_x = (obj["x0"] + obj["x1"]) / 2
        height = obj["bottom"] - obj["top"]
        low, high = obj["top"] + 0.3 * height, obj["top"] + 0.72 * height
        return not any(r["x0"] - 1 <= middle_x <= r["x1"] + 1 and low < r["top"] < high
                       for r in lines)

    return page.filter(keep)


def image_bands(page) -> list[list[float]]:
    """Vertical strips of the page where text may be hidden inside images."""
    bands = []
    for img in sorted(page.images, key=lambda i: i["top"]):
        height = img["bottom"] - img["top"]
        is_header_logo = img["top"] < 60 and height >= 25
        if is_header_logo or not 5 <= height <= 60:
            continue
        top, bottom = max(img["top"] - 1, 0), min(img["bottom"] + 1, page.height)
        if bands and top <= bands[-1][1]:
            bands[-1][1] = max(bands[-1][1], bottom)
        else:
            bands.append([top, bottom])
    return bands


def extract_page(page) -> tuple[str, bool]:
    """Return (text, used_ocr). Lines that overlap an image are re-read with OCR."""
    lines = remove_struck_text(page).extract_text_lines()
    bands = image_bands(page)

    # Grow each band so it covers whole text lines, never half a line.
    for band in bands:
        for line in lines:
            middle = (line["top"] + line["bottom"]) / 2
            if band[0] <= middle <= band[1]:
                band[0] = min(band[0], line["top"])
                band[1] = max(band[1], line["bottom"])

    pieces = []  # (vertical position, text)
    for line in lines:
        middle = (line["top"] + line["bottom"]) / 2
        if not any(top <= middle <= bottom for top, bottom in bands):
            is_page_number = line["text"].isdigit() and line["top"] > 0.9 * page.height
            if not is_page_number:
                pieces.append((line["top"], line["text"]))

    if bands:
        rendered = page.to_image(resolution=DPI).original
        scale = DPI / 72
        for top, bottom in bands:
            crop = rendered.crop((0, int(top * scale), rendered.width, int(bottom * scale) + 1))
            text = pytesseract.image_to_string(crop, config="--psm 6").strip()
            if text:
                pieces.append((top, text))

    ordered = "\n".join(text for _, text in sorted(pieces, key=lambda p: p[0]))
    # strip(" |") removes table borders that OCR reads as pipe characters
    clean = [" ".join(row.split()).strip(" |") for row in ordered.splitlines()]
    return "\n".join(row for row in clean if row and not NOISE.match(row)), bool(bands)


def extract_pdf(path: Path):
    with pdfplumber.open(path) as pdf:
        for number, page in enumerate(pdf.pages, start=1):
            text, used_ocr = extract_page(page)
            yield {"document": path.name, "page": number, "text": text,
                   "method": "text+ocr" if used_ocr else "text"}
            page.close()  # free memory on long documents


def extract_docx(path: Path):
    """Word files have no fixed pages, so page is null. Tables are kept in order."""
    rows = []
    for block in Document(str(path)).iter_inner_content():
        if hasattr(block, "rows"):  # a table
            rows += [" | ".join(cell.text.strip() for cell in r.cells) for r in block.rows]
        else:
            rows.append(block.text.strip())
    yield {"document": path.name, "page": None,
           "text": "\n".join(r for r in rows if r), "method": "docx"}


def main():
    pytesseract.pytesseract.tesseract_cmd = find_tesseract()
    files = sorted(p for p in DOCS_DIR.iterdir() if p.suffix.lower() in {".pdf", ".docx"})
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with OUTPUT.open("w", encoding="utf-8") as out:
        for path in files:
            extractor = extract_pdf if path.suffix.lower() == ".pdf" else extract_docx
            records = list(extractor(path))
            for record in records:
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
            total += len(records)
            ocr = sum(r["method"] == "text+ocr" for r in records)
            print(f"{path.name}: {len(records)} pages, {ocr} with OCR", flush=True)
    print(f"Wrote {total} records to {OUTPUT}")


if __name__ == "__main__":
    main()
