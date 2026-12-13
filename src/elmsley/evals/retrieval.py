"""Retrieval benchmark for search_notes, scored without a model.

Each query in evals/retrieval/queries.toml names the fixture note that answers
it. The benchmark indexes evals/notes/ with the same code as `elms index`, runs
every query, and reports recall@k (the right note is in the top k) and MRR
(1 / its rank, 0 if missing). It is deterministic and runs in a second, so CI
can hold the line, and an embedding retriever can be compared on the same rows.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from elmsley.notes import (
    DEFAULT_K,
    MAX_FILE_BYTES,
    NotesIndex,
    index_from_texts,
    iter_note_files,
)

_REPO = Path(__file__).resolve().parents[3]
DEFAULT_NOTES_DIR = _REPO / "evals" / "notes"
DEFAULT_QUERIES = _REPO / "evals" / "retrieval" / "queries.toml"


def load_notes(root: Path = DEFAULT_NOTES_DIR) -> dict[str, str]:
    """Fixture notes as {relative path: text}, the same files `elms index` would read."""
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8-sig", errors="replace")
        for p in iter_note_files(root)
        if p.stat().st_size <= MAX_FILE_BYTES
    }


@dataclass
class QueryResult:
    query: str
    kind: str
    relevant: list[str]
    retrieved: list[str]
    rank: int | None  # 1-based rank of the first relevant note, None if not in top k

    @property
    def hit(self) -> bool:
        return self.rank is not None


@dataclass
class RetrievalReport:
    k: int
    results: list[QueryResult] = field(default_factory=list)

    def _subset(self, kind: str | None) -> list[QueryResult]:
        return [r for r in self.results if kind is None or r.kind == kind]

    def recall(self, kind: str | None = None) -> float:
        rows = self._subset(kind)
        return round(sum(r.hit for r in rows) / len(rows), 3) if rows else 0.0

    def mrr(self, kind: str | None = None) -> float:
        rows = self._subset(kind)
        return round(sum(1 / r.rank for r in rows if r.rank) / len(rows), 3) if rows else 0.0

    def kinds(self) -> list[str]:
        return sorted({r.kind for r in self.results})

    def to_dict(self) -> dict[str, Any]:
        return {
            "k": self.k,
            "recall": self.recall(),
            "mrr": self.mrr(),
            "by_kind": {k: {"recall": self.recall(k), "mrr": self.mrr(k),
                            "queries": len(self._subset(k))} for k in self.kinds()},
            "results": [
                {"query": r.query, "kind": r.kind, "relevant": r.relevant,
                 "retrieved": r.retrieved, "rank": r.rank}
                for r in self.results
            ],
        }


def load_queries(path: Path = DEFAULT_QUERIES) -> list[dict[str, Any]]:
    with open(path, "rb") as f:
        queries = tomllib.load(f).get("query", [])
    for i, q in enumerate(queries):
        if not str(q.get("q", "")).strip() or not q.get("relevant"):
            raise ValueError(f"{path}: query {i + 1} needs q and relevant")
    return queries


def run_retrieval(
    notes: dict[str, str] | None = None,
    queries: list[dict[str, Any]] | None = None,
    k: int = DEFAULT_K,
    index: NotesIndex | None = None,
) -> RetrievalReport:
    notes = load_notes() if notes is None and index is None else notes
    queries = load_queries() if queries is None else queries
    index = index or index_from_texts(notes or {})
    missing = {p for q in queries for p in q["relevant"]} - set(notes or {})
    if notes is not None and missing:
        raise ValueError(f"relevant notes not in the corpus: {sorted(missing)}")
    report = RetrievalReport(k=k)
    for q in queries:
        retrieved = [h.path for h in index.search(q["q"], k)]
        rank = next((i + 1 for i, p in enumerate(retrieved) if p in q["relevant"]), None)
        report.results.append(QueryResult(
            query=q["q"], kind=q.get("kind", "lexical"), relevant=list(q["relevant"]),
            retrieved=retrieved, rank=rank,
        ))
    return report


def summary_table(report: RetrievalReport) -> str:
    lines = [f"| Queries | Recall@{report.k} | MRR |", "|---|---:|---:|"]
    for kind in report.kinds():
        n = len(report._subset(kind))
        lines.append(f"| {kind} ({n}) | {report.recall(kind) * 100:.0f}% | "
                     f"{report.mrr(kind):.2f} |")
    lines.append(f"| **all ({len(report.results)})** | **{report.recall() * 100:.0f}%** | "
                 f"**{report.mrr():.2f}** |")
    return "\n".join(lines)


def query_table(report: RetrievalReport) -> str:
    lines = ["| Query | Kind | Rank | Top result |", "|---|---|---:|---|"]
    for r in report.results:
        top = r.retrieved[0] if r.retrieved else "(none)"
        lines.append(f"| {r.query} | {r.kind} | {r.rank or '–'} | {top} |")
    return "\n".join(lines)
