from pathlib import Path

import pdfplumber
import pytest
import pytesseract

from ingest.extract import extract_page, find_tesseract

DOCS = Path("documents")


def page_text(pattern: str, number: int) -> str:
    pytesseract.pytesseract.tesseract_cmd = find_tesseract()
    with pdfplumber.open(next(DOCS.glob(pattern))) as pdf:
        return " ".join(extract_page(pdf.pages[number - 1])[0].split())


@pytest.mark.parametrize("number, phrase", [
    (3, "require registration with the Exchange"),
    (3, "wouldn"),
    (4, "through third parties"),
    (6, "cloud servers"),
])
def test_text_hidden_in_images_is_recovered(number, phrase):
    assert phrase in page_text("03_*.pdf", number)


def test_struck_through_text_is_removed():
    text = page_text("16_*.pdf", 40)
    assert "In order to ensure continuity of services" in text
    assert "Software vendors who provide software to market participants" not in text
