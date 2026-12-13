"""Opt-in local notes search: a SQLite FTS5 index over a folder of text notes.

Nothing is indexed until the user runs ``elms index --notes-dir DIR``. The index
is one SQLite file in Elms's config folder, readable only by the user. Indexing
and search use the standard library alone and never touch the network.

Retrieval is lexical (BM25 with Porter stemming). It finds notes that share
words with the question, and misses paraphrases with no word in common; the
retrieval benchmark (``elms eval retrieval``) measures how often. Embeddings are
the planned next step, scored against the same benchmark.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from elmsley import config

SUFFIXES = frozenset({".md", ".markdown", ".txt"})
MAX_FILE_BYTES = 1_000_000
CHUNK_CHARS = 1_200
DEFAULT_K = 5
# Text shown to the model per hit; the full chunk stays in the index.
SNIPPET_CHARS = 1_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
    path UNINDEXED, title UNINDEXED, heading UNINDEXED, terms, body,
    tokenize = 'porter unicode61'
);
"""

# Words that say "look in my notes" rather than what to look for. Dropping them
# keeps a question like "what did I write in my notes about X" from ranking
# every note that mentions notes.
_STOPWORDS = frozenset("""
a about after all also am an and any anything are as at be been but by can
could did do does doing for from had has have how i i'd i'm if in into is it
its just me my myself note notes noted of on or our please remind said say
says saved so some tell than that the their them then there these they this
those to up us was we were what when where which who why will with wrote
write written down jotted would you your
""".split())

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_WORD = re.compile(r"\w+")
# YAML front matter, as Obsidian and most static-site tools write it.
_FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?\n)?(?:---|\.\.\.)[ \t]*(?:\n|\Z)", re.DOTALL)
_FM_TITLE = re.compile(r"^title:[ \t]*(.+?)[ \t]*$", re.MULTILINE)
# A front matter line: `key: value`, an indented or `- ` continuation, a
# comment, or blank. A note that merely opens with a `---` rule fails this.
_FM_LINE = re.compile(r"[A-Za-z_][\w .-]*:(?:[ \t].*)?|[ \t-].*|#.*|")


def db_path() -> Path:
    return config.CONFIG_DIR / "notes.db"


def index_available() -> bool:
    """True once the user has built an index; search_notes is offered only then."""
    return db_path().exists()


def clamp_k(value: object, default: int = DEFAULT_K) -> int:
    """A result count the model asked for, kept between 1 and 10."""
    try:
        return max(1, min(int(value or default), 10))  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Chunk:
    path: str
    title: str
    heading: str
    text: str


@dataclass(frozen=True)
class Hit:
    path: str
    title: str
    heading: str
    text: str
    score: float


@dataclass
class IndexStats:
    root: str
    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    skipped: int = 0
    files: int = 0
    chunks: int = 0


# ─── Chunking ───────────────────────────────────────────────────────────────


def split_front_matter(text: str) -> tuple[str, str]:
    """(front matter title or "", body) with a leading BOM and YAML block removed.
    Front matter is metadata, so it is neither shown nor indexed as text."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    m = _FRONT_MATTER.match(text)
    if not m:
        return "", text
    lines = (m.group(1) or "").splitlines()
    starts_with_key = next((ln for ln in lines if ln.strip()), "")[:1].isalpha() or not lines
    if not starts_with_key or not all(_FM_LINE.fullmatch(ln) for ln in lines):
        return "", text  # a horizontal rule, not metadata: keep every word
    title = _FM_TITLE.search(m.group(1) or "")
    return (title.group(1).strip("\"'") if title else ""), text[m.end():]


def _title(path: str, text: str, front_title: str = "") -> str:
    if front_title:
        return front_title
    for line in text.splitlines():
        m = _HEADING.match(line)
        if m and len(m.group(1)) == 1:
            return m.group(2)
        if line.strip() and not line.startswith("#"):
            break
    return Path(path).stem.replace("-", " ").replace("_", " ")


def _split_long(paragraph: str) -> Iterator[str]:
    while len(paragraph) > CHUNK_CHARS:
        cut = paragraph.rfind(" ", 0, CHUNK_CHARS)
        cut = cut if cut > CHUNK_CHARS // 2 else CHUNK_CHARS
        yield paragraph[:cut].strip()
        paragraph = paragraph[cut:].strip()
    if paragraph:
        yield paragraph


def chunk_note(path: str, text: str) -> list[Chunk]:
    """Split a note into chunks of whole paragraphs under their nearest heading.

    A heading starts a new chunk, so each chunk stays about one topic, and the
    heading travels with it into the index and the search result.
    """
    front_title, text = split_front_matter(text)
    title = _title(path, text, front_title)
    chunks: list[Chunk] = []
    heading = ""
    parts: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal parts, size
        if parts:
            chunks.append(Chunk(path, title, heading, "\n\n".join(parts)))
        parts, size = [], 0

    paragraphs = re.split(r"\n\s*\n", text)
    for para in paragraphs:
        lines = para.strip().splitlines()
        # A heading line may sit directly on top of its first paragraph.
        while lines and (m := _HEADING.match(lines[0])):
            flush()
            heading = "" if (len(m.group(1)) == 1 and m.group(2) == title) else m.group(2)
            lines = lines[1:]
        body = "\n".join(lines).strip()
        if not body:
            continue
        for piece in _split_long(body):
            if size and size + len(piece) > CHUNK_CHARS:
                flush()
            parts.append(piece)
            size += len(piece) + 2
    flush()
    if not chunks and title:
        chunks.append(Chunk(path, title, "", ""))
    return chunks


def _terms(chunk: Chunk) -> str:
    """Words from the file name, title and heading, indexed with extra weight."""
    name = re.sub(r"[/_.\-]+", " ", chunk.path.rsplit(".", 1)[0])
    return " ".join(part for part in (name, chunk.title, chunk.heading) if part)


# ─── Query ──────────────────────────────────────────────────────────────────


def fts_query(query: str) -> str | None:
    """Turn a natural-language question into an FTS5 query.

    Each remaining word is quoted, so FTS5 syntax in the question (quotes,
    NEAR, column filters, a stray '*') is matched as text, never parsed. Words
    are OR-ed and BM25 ranks notes that match more of them first.
    """
    words: list[str] = []
    for w in _WORD.findall(query.casefold()):
        if w in _STOPWORDS or (len(w) < 2 and not w.isdigit()) or w in words:
            continue
        words.append(w)
    return " OR ".join(f'"{w}"' for w in words[:32]) or None


# ─── Index ──────────────────────────────────────────────────────────────────


class NotesIndex:
    """A notes index on one SQLite connection: on disk or in memory (evals)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    @classmethod
    def in_memory(cls) -> NotesIndex:
        conn = sqlite3.connect(":memory:")
        _create_schema(conn)
        return cls(conn)

    @classmethod
    def open_writable(cls, path: Path) -> NotesIndex:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Create the file owner-only before SQLite opens it; notes are private.
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        os.chmod(path, 0o600)
        conn = sqlite3.connect(path)
        _create_schema(conn)
        return cls(conn)

    @classmethod
    def open_readonly(cls, path: Path) -> NotesIndex:
        return cls(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True))

    def close(self) -> None:
        self.conn.close()

    # Metadata

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # Documents

    def add_document(self, path: str, text: str, mtime_ns: int = 0, size: int = 0) -> int:
        """Index one note, replacing any earlier version. Returns its chunk count."""
        self.remove_document(path)
        chunks = chunk_note(path, text)
        self.conn.executemany(
            "INSERT INTO chunks (path, title, heading, terms, body) VALUES (?, ?, ?, ?, ?)",
            [(c.path, c.title, c.heading, _terms(c), c.text) for c in chunks],
        )
        self.conn.execute(
            "INSERT INTO files (path, mtime_ns, size) VALUES (?, ?, ?)", (path, mtime_ns, size))
        return len(chunks)

    def remove_document(self, path: str) -> None:
        self.conn.execute("DELETE FROM chunks WHERE path = ?", (path,))
        self.conn.execute("DELETE FROM files WHERE path = ?", (path,))

    def clear(self) -> None:
        self.conn.execute("DELETE FROM chunks")
        self.conn.execute("DELETE FROM files")

    def file_signatures(self) -> dict[str, tuple[int, int]]:
        return {p: (m, s) for p, m, s in self.conn.execute(
            "SELECT path, mtime_ns, size FROM files")}

    def counts(self) -> tuple[int, int]:
        files = self.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        chunks = self.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return files, chunks

    # Search

    def search(
        self, query: str, k: int = DEFAULT_K, check: Callable[[Hit], Hit | None] | None = None,
    ) -> list[Hit]:
        """Best chunk from each of the k most relevant notes, best first.
        `check` can replace or drop a hit, for example one whose note changed or
        was deleted since the last index."""
        match = fts_query(query)
        if match is None or k < 1:
            return []
        # Weights by column: path, title, heading (display only), terms, body.
        rows = self.conn.execute(
            "SELECT path, title, heading, body, bm25(chunks, 0, 0, 0, 2.0, 1.0) AS score "
            "FROM chunks WHERE chunks MATCH ? ORDER BY score LIMIT ?",
            (match, k * 8),
        ).fetchall()
        hits: list[Hit] = []
        seen: set[str] = set()
        for path, title, heading, body, score in rows:
            if path in seen:
                continue
            seen.add(path)
            hit: Hit | None = Hit(path, title, heading, body, round(-score, 3))
            if check is not None:
                hit = check(hit)
            if hit is None:
                continue
            hits.append(hit)
            if len(hits) == k:
                break
        return hits


def _create_schema(conn: sqlite3.Connection) -> None:
    try:
        conn.executescript(_SCHEMA)
    except sqlite3.OperationalError as exc:
        if "fts5" in str(exc).lower():
            raise RuntimeError(
                "This Python's SQLite was built without FTS5, which notes search needs."
            ) from exc
        raise


def format_hits(hits: list[Hit]) -> str:
    """The tool's reply: one numbered block per note, file path first."""
    if not hits:
        return "No matching notes."
    blocks = []
    for i, h in enumerate(hits, 1):
        where = f"{h.title} > {h.heading}" if h.heading else h.title
        text = h.text if len(h.text) <= SNIPPET_CHARS else h.text[:SNIPPET_CHARS] + " …"
        blocks.append(f"[{i}] {h.path} ({where})\n{text}")
    return "\n\n".join(blocks)


# ─── Building the index from a folder ───────────────────────────────────────


def iter_note_files(root: Path) -> Iterator[Path]:
    """Note files under root. Hidden folders (.git, .obsidian, .trash) and
    symlinks are skipped, so nothing outside the folder the user chose is read."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if (name.startswith(".") or path.suffix.lower() not in SUFFIXES
                    or path.is_symlink()):
                continue
            yield path


def build_index(root: Path, index_path: Path | None = None, rebuild: bool = False) -> IndexStats:
    """Bring the index in line with the folder: add new and changed notes,
    drop deleted ones, and skip anything unchanged since the last run."""
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"Not a folder: {root}")
    index = NotesIndex.open_writable(index_path or db_path())
    stats = IndexStats(root=str(root))
    try:
        with index.conn:
            if rebuild or index.get_meta("root") != str(root):
                index.clear()
            index.set_meta("root", str(root))
            known = index.file_signatures()
            seen: set[str] = set()
            for path in iter_note_files(root):
                rel = path.relative_to(root).as_posix()
                st = path.stat()
                if st.st_size > MAX_FILE_BYTES:
                    stats.skipped += 1
                    continue
                seen.add(rel)
                sig = (st.st_mtime_ns, st.st_size)
                if known.get(rel) == sig:
                    stats.unchanged += 1
                    continue
                text = path.read_text(encoding="utf-8-sig", errors="replace")
                index.add_document(rel, text, *sig)
                if rel in known:
                    stats.updated += 1
                else:
                    stats.added += 1
            for rel in set(known) - seen:
                index.remove_document(rel)
                stats.removed += 1
            stats.files, stats.chunks = index.counts()
    finally:
        index.close()
    return stats


def index_from_texts(notes: dict[str, str] | Iterable[tuple[str, str]]) -> NotesIndex:
    """An in-memory index of (path, text) pairs, for evals and tests."""
    index = NotesIndex.in_memory()
    items = notes.items() if isinstance(notes, dict) else notes
    with index.conn:
        for path, text in items:
            index.add_document(path, text)
    return index


def search_index(query: str, k: int = DEFAULT_K, index_path: Path | None = None) -> list[Hit]:
    """Search the on-disk index. Raises FileNotFoundError if notes search is off."""
    path = index_path or db_path()
    if not path.exists():
        raise FileNotFoundError(path)
    index = NotesIndex.open_readonly(path)
    try:
        stored = index.get_meta("root")
        if not stored:
            return index.search(query, k)
        root = Path(stored)
        signatures = index.file_signatures()

        def check(hit: Hit) -> Hit | None:
            return _current_hit(root, hit, query, signatures.get(hit.path))

        return index.search(query, k, check=check)
    finally:
        index.close()


def _current_hit(
    root: Path, hit: Hit, query: str, indexed: tuple[int, int] | None,
) -> Hit | None:
    """The hit as the note reads now. The index is only rebuilt by `elms index`,
    so a note deleted since then is dropped, and one edited since then is searched
    again as it stands, so removed text never comes back. New words in an edited
    note are only found once `elms index` runs again."""
    target = root / hit.path
    try:
        if target.is_symlink() or not target.is_file():
            return None
        st = target.stat()
        if (st.st_mtime_ns, st.st_size) == indexed:
            return hit
        if st.st_size > MAX_FILE_BYTES:
            return None
        text = target.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    current = index_from_texts({hit.path: text})
    try:
        fresh = current.search(query, 1)
    finally:
        current.close()
    if not fresh:
        return None
    # Keep the rank the indexed version earned; only the text is refreshed.
    return replace(fresh[0], score=hit.score)


# ─── `elms index` ───────────────────────────────────────────────────────────


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="elms index",
        description="Build or refresh the local index behind Elms's search_notes tool. "
                    "Indexes .md, .markdown and .txt files; everything stays on this Mac.",
    )
    p.add_argument("--notes-dir", type=Path,
                   help="Folder of notes to index (default: notes_dir in config.toml, "
                        "then the folder indexed last time)")
    p.add_argument("--rebuild", action="store_true", help="Re-index every file from scratch")
    p.add_argument("--clear", action="store_true",
                   help="Delete the index and turn notes search off")
    p.add_argument("--search", metavar="QUERY",
                   help="Print the top matches for QUERY without running the model")
    args = p.parse_args(argv)
    path = db_path()

    if args.clear:
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(f"{path}{suffix}").unlink(missing_ok=True)
        print("Notes index deleted. search_notes is off until you run elms index again.")
        return 0

    if args.search is not None:
        try:
            hits = search_index(args.search, DEFAULT_K, path)
        except FileNotFoundError:
            print("No notes index yet. Run: elms index --notes-dir <folder>", file=sys.stderr)
            return 1
        print(format_hits(hits))
        return 0

    root: Path | None = args.notes_dir
    if root is None and config.load_config().notes_dir:
        root = Path(config.load_config().notes_dir)
    if root is None and path.exists():
        index = NotesIndex.open_readonly(path)
        try:
            stored = index.get_meta("root")
        finally:
            index.close()
        root = Path(stored) if stored else None
    if root is None:
        print("Choose a folder to index: elms index --notes-dir <folder>\n"
              "(or set notes_dir in ~/.config/elmsley/config.toml)", file=sys.stderr)
        return 1
    try:
        stats = build_index(root, path, rebuild=args.rebuild)
    except (NotADirectoryError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Indexed {stats.root}: {stats.files} notes, {stats.chunks} chunks "
          f"({stats.added} new, {stats.updated} changed, {stats.removed} removed, "
          f"{stats.unchanged} unchanged"
          + (f", {stats.skipped} over 1 MB skipped" if stats.skipped else "") + ").")
    print(f"Index: {path}")
    return 0
