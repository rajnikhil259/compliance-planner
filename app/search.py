"""Keyword (BM25) search over chunks, using only rules in force on a given date."""
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

import yaml
from rank_bm25 import BM25Okapi

CHUNKS = Path("data/index/chunks.jsonl")
SUPERSESSION = Path("data/supersession.yaml")
STOPWORDS = set("a an and are as at be by can do for from how if in is it its may must "
                "not of on or shall should that the their this to what which will with".split())
# Small nudges so that, at similar relevance, the firmer source ranks higher.
TYPE_WEIGHT = {"faq": 0.9}
STATUS_WEIGHT = {"uncertain": 0.75}


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    # crude plural stemming: "algos" -> "algo", "keys" -> "key"
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
            for w in words if w not in STOPWORDS]


def as_of_date() -> date:
    value = os.getenv("AS_OF_DATE")
    return date.fromisoformat(value) if value else date.today()


def in_force(meta: dict, documents: dict, as_of: date) -> bool:
    if meta["date"] > as_of:
        return False
    newer = meta.get("replaced_by")
    return not (newer and documents[newer]["date"] <= as_of)


class SearchIndex:
    def __init__(self, chunks_path=CHUNKS, supersession_path=SUPERSESSION, as_of=None):
        documents = yaml.safe_load(supersession_path.read_text(encoding="utf-8"))["documents"]
        as_of = as_of or as_of_date()
        with chunks_path.open(encoding="utf-8") as f:
            everything = [json.loads(line) for line in f]
        self.chunks = []
        for chunk in everything:
            meta = documents[chunk["document"][:2]]
            if in_force(meta, documents, as_of):
                self.chunks.append(chunk | {
                    "date": meta["date"].isoformat(),
                    "issuer": meta["issuer"],
                    "type": meta["type"],
                    "status": meta["status"],
                    "note": meta.get("note", ""),
                })
        self.bm25 = BM25Okapi([tokenize(f"{c['heading']} {c['text']}") for c in self.chunks])

    def rank(self, query: str, limit: int = 30) -> list[int]:
        scores = self.bm25.get_scores(tokenize(query))
        weighted = [s * TYPE_WEIGHT.get(c["type"], 1) * STATUS_WEIGHT.get(c["status"], 1)
                    for s, c in zip(scores, self.chunks)]
        best = sorted(range(len(weighted)), key=weighted.__getitem__, reverse=True)[:limit]
        return [i for i in best if weighted[i] > 0]

    def search(self, queries: list[str], top_k: int = 12, per_document: int = 4) -> list[dict]:
        """Merge the rankings of several queries (reciprocal rank fusion)."""
        fused: dict[int, float] = {}
        for query in queries:
            for position, i in enumerate(self.rank(query)):
                fused[i] = fused.get(i, 0) + 1 / (60 + position)
        results, used = [], {}
        for i in sorted(fused, key=fused.get, reverse=True):
            chunk = self.chunks[i]
            # cap per document so the long circulars cannot crowd out short ones
            if used.get(chunk["document"], 0) < per_document:
                used[chunk["document"]] = used.get(chunk["document"], 0) + 1
                results.append(chunk)
            if len(results) == top_k:
                break
        return results


if __name__ == "__main__":
    for hit in SearchIndex().search(sys.argv[1:], top_k=6):
        preview = " ".join(hit["text"].split())[:160]
        print(f"\n[{hit['id']}] {hit['document']} page {hit['page']}\n  {preview}")
