from app.pipeline.verify import apply_verdicts, check_quotes, locate, on_page

PAGE = ("Trading members shall not permit open APIs. Such orders tagged as algos by the\n"
        "client wouldn't require registration with the Exchange.")


def cite(quote, page=1):
    return {"document": "d.pdf", "page": page, "quote": quote}


def test_quote_matches_despite_line_breaks():
    assert on_page("algos by the client wouldn't require registration", PAGE)


def test_dropping_a_negation_is_rejected():
    assert not on_page("Trading members shall permit open APIs", PAGE)
    assert not on_page("algos by the client would require registration", PAGE)


def test_wrong_page_is_corrected():
    pages = {("d.pdf", 1): "something else entirely here", ("d.pdf", 2): PAGE}
    assert locate(cite("shall not permit open APIs"), pages)[0]["page"] == 2


def test_stitched_quote_is_split_and_every_part_checked():
    pages = {("d.pdf", 1): PAGE}
    assert len(locate(cite("shall not permit open ... registration with the Exchange"), pages)) == 2
    assert locate(cite("shall not permit open ... and pay a large penalty"), pages) == []


def test_invented_quote_becomes_an_open_question():
    answer = {"plan": [{"step": "Pay a fee", "why": "", "citations": [cite("pay a fee of ten")]}],
              "not_allowed": [], "open_questions": []}
    result = check_quotes(answer, {("d.pdf", 1): PAGE})
    assert result["plan"] == [] and "Pay a fee" in result["open_questions"][0]["question"]


def test_unsupported_or_missing_verdict_removes_the_claim():
    item = {"step": "s", "why": "w", "citations": [cite("q")]}
    answer = {"plan": [item, item, item], "not_allowed": [], "open_questions": []}
    result = apply_verdicts(answer, [{"id": "plan-0", "supported": True},
                                     {"id": "plan-1", "supported": False, "reason": "no"}])
    assert len(result["plan"]) == 1 and len(result["open_questions"]) == 2
