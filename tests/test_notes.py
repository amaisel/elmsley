"""Notes retrieval: the index, the search_notes tool, `elms index`, and its evals."""

import os
import stat
from datetime import datetime

import pytest

from elmsley import notes
from elmsley.config import ElmsleyConfig
from elmsley.evals.cases import load_cases
from elmsley.evals.checks import Trace, run_checks
from elmsley.evals.retrieval import load_notes, load_queries, run_retrieval
from elmsley.evals.runner import run_case
from elmsley.evals.world import build_world, fake_tools
from elmsley.routing import route_tools
from elmsley.tools import _REGISTRY
from elmsley.tools.notes import NOTES_OFF
from elmsley.types import Message, Role, ToolCall

NOW = datetime(2026, 12, 9, 10, 0)


# ─── Chunking and queries ───────────────────────────────────────────────────


def test_chunks_follow_headings_and_keep_the_note_title():
    text = "# Trip\n\nIntro line.\n\n## Hotel\nPicked Ryokan Hanabusa.\n\n## Food\n\nRamen."
    chunks = notes.chunk_note("travel/trip.md", text)
    assert [(c.title, c.heading, c.text) for c in chunks] == [
        ("Trip", "", "Intro line."),
        ("Trip", "Hotel", "Picked Ryokan Hanabusa."),
        ("Trip", "Food", "Ramen."),
    ]


@pytest.mark.parametrize("prefix", ["", "\ufeff"])
def test_front_matter_is_dropped_and_its_title_kept(prefix):
    text = prefix + "---\r\ntitle: Kyoto plans\r\ntags: [travel]\r\n---\r\n\r\nHotel: Hanabusa.\r\n"
    chunks = notes.chunk_note("travel/trip.md", text)
    assert [(c.title, c.text) for c in chunks] == [("Kyoto plans", "Hotel: Hanabusa.")]


def test_front_matter_without_a_title_falls_back_to_the_heading():
    text = "---\ntags: [travel]\n---\n# Kyoto\n\nHotel: Hanabusa."
    chunks = notes.chunk_note("travel/trip.md", text)
    assert chunks[0].title == "Kyoto" and "tags" not in chunks[0].text


@pytest.mark.parametrize("text", [
    "---\nSome intro text.\n\nGate code 4417.\n---\nMore text.",
    "---\n\n- [ ] just a checklist under a rule\n---\nbody",
])
def test_a_leading_rule_that_is_not_front_matter_keeps_its_text(text):
    title, body = notes.split_front_matter(text)
    assert title == "" and body == text


def test_bom_file_on_disk_keeps_its_heading(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    (root / "a.md").write_bytes("\ufeff# Kyoto\n\nHotel: Hanabusa.".encode())
    index = tmp_path / "notes.db"
    notes.build_index(root, index)
    hits = notes.search_index("Kyoto hotel", 5, index)
    assert hits and hits[0].title == "Kyoto"


def test_long_paragraphs_are_split_near_the_size_limit():
    text = "word " * 1000
    chunks = notes.chunk_note("long.txt", text)
    assert len(chunks) > 1
    assert all(len(c.text) <= notes.CHUNK_CHARS for c in chunks)
    assert chunks[0].title == "long"  # no heading: the file name


def test_query_quotes_every_word_so_fts_syntax_is_inert():
    q = notes.fts_query('what did I write about "NEAR" path:secret OR x* -y in my notes?')
    assert q == '"near" OR "path" OR "secret"'
    assert notes.fts_query("what did I write in my notes?") is None


def test_hostile_queries_never_raise():
    index = notes.index_from_texts({"a.md": "alpha beta"})
    for q in ['"', "*", "NEAR(a b)", "a:b", ")(", "\x00", "", "   "]:
        index.search(q)


# ─── Index ──────────────────────────────────────────────────────────────────


def test_search_returns_best_chunk_per_note_best_first():
    index = notes.index_from_texts({
        "gym.md": "# Gym\n\n## Access\nDoor code 8352.\n\n## Price\nThe gym costs $89.",
        "home.md": "# Home\n\nThe front door sticks in winter.",
    })
    hits = index.search("gym door code")
    assert [h.path for h in hits] == ["gym.md", "home.md"]
    assert hits[0].heading == "Access" and "8352" in hits[0].text


def test_file_name_words_count_even_when_the_body_lacks_them():
    index = notes.index_from_texts({
        "recipes/banana-bread.md": "Three ripe ones, browned butter, 350F.",
        "other.md": "Nothing relevant here.",
    })
    assert [h.path for h in index.search("banana bread")] == ["recipes/banana-bread.md"]


def test_format_hits_names_each_file_and_section():
    hits = notes.index_from_texts({"a/b.md": "# B\n\n## Sec\nhello world"}).search("hello")
    assert notes.format_hits(hits) == "[1] a/b.md (B > Sec)\nhello world"
    assert notes.format_hits([]) == "No matching notes."


def _vault(tmp_path):
    root = tmp_path / "vault"
    (root / "trips").mkdir(parents=True)
    (root / "trips" / "kyoto.md").write_text("# Kyoto\n\nHotel: Hanabusa.")
    (root / "todo.txt").write_text("buy olive oil")
    (root / "image.png").write_bytes(b"\x89PNG")
    (root / ".obsidian").mkdir()
    (root / ".obsidian" / "workspace.md").write_text("hidden config")
    (root / ".secret.md").write_text("hidden file")
    return root


def test_build_index_reads_only_note_files_in_the_folder(tmp_path):
    root = _vault(tmp_path)
    outside = tmp_path / "outside.md"
    outside.write_text("private outside the vault")
    (root / "link.md").symlink_to(outside)
    (root / "linked-dir").symlink_to(tmp_path)
    db = tmp_path / "notes.db"

    stats = notes.build_index(root, db)

    assert (stats.added, stats.files) == (2, 2)
    paths = sorted(notes.NotesIndex.open_readonly(db).file_signatures())
    assert paths == ["todo.txt", "trips/kyoto.md"]
    assert notes.search_index("private outside", index_path=db) == []
    assert notes.search_index("hidden", index_path=db) == []


def test_index_file_is_private(tmp_path):
    db = tmp_path / "cfg" / "notes.db"
    notes.build_index(_vault(tmp_path), db)
    assert stat.S_IMODE(os.stat(db).st_mode) == 0o600


def test_rebuilds_are_incremental(tmp_path):
    root = _vault(tmp_path)
    db = tmp_path / "notes.db"
    notes.build_index(root, db)

    stats = notes.build_index(root, db)
    assert (stats.added, stats.updated, stats.removed, stats.unchanged) == (0, 0, 0, 2)

    kyoto = root / "trips" / "kyoto.md"
    kyoto.write_text("# Kyoto\n\nHotel: Sakura Inn, changed my mind.")
    os.utime(kyoto, ns=(1, 1))
    (root / "todo.txt").unlink()
    (root / "new.md").write_text("fresh note about kayaks")
    stats = notes.build_index(root, db)
    assert (stats.added, stats.updated, stats.removed, stats.unchanged) == (1, 1, 1, 0)
    assert [h.path for h in notes.search_index("Sakura", index_path=db)] == ["trips/kyoto.md"]
    assert notes.search_index("Hanabusa", index_path=db) == []
    assert notes.search_index("olive", index_path=db) == []


def test_deleted_notes_drop_out_before_the_next_rebuild(tmp_path):
    root = _vault(tmp_path)
    index = tmp_path / "notes.db"
    notes.build_index(root, index)
    assert notes.search_index("Kyoto hotel", 5, index)
    (root / "trips" / "kyoto.md").unlink()
    assert not any(h.path == "trips/kyoto.md" for h in notes.search_index("Kyoto hotel", 5, index))


def test_edited_notes_never_return_removed_text(tmp_path):
    root = _vault(tmp_path)
    index = tmp_path / "notes.db"
    notes.build_index(root, index)
    note = root / "trips" / "kyoto.md"
    note.write_text("# Kyoto\n\nHotel: Sakura Inn, booked again.")
    hits = notes.search_index("Kyoto hotel", 5, index)
    assert [h.path for h in hits] == ["trips/kyoto.md"]
    assert "Sakura Inn" in hits[0].text and "Hanabusa" not in hits[0].text
    # The removed word alone no longer finds the note.
    assert notes.search_index("Hanabusa", 5, index) == []


def test_large_files_are_skipped(tmp_path, monkeypatch):
    root = _vault(tmp_path)
    monkeypatch.setattr(notes, "MAX_FILE_BYTES", 20)
    stats = notes.build_index(root, tmp_path / "notes.db")
    assert stats.skipped == 1 and stats.files == 1  # kyoto.md is 25 bytes, todo.txt 13


def test_indexing_another_folder_replaces_the_old_one(tmp_path):
    db = tmp_path / "notes.db"
    notes.build_index(_vault(tmp_path), db)
    other = tmp_path / "other"
    other.mkdir()
    (other / "x.md").write_text("only this")
    stats = notes.build_index(other, db)
    assert stats.files == 1 and notes.search_index("Hanabusa", index_path=db) == []


# ─── Tool ───────────────────────────────────────────────────────────────────


async def test_tool_is_off_until_a_folder_is_indexed(tmp_config):
    assert await _REGISTRY["search_notes"].execute(query="anything") == NOTES_OFF


def test_tool_is_only_offered_once_an_index_exists(tmp_config, tmp_path):
    from elmsley.agent import system_prompt
    from elmsley.tools import tools_as_json_schema

    def offered() -> bool:
        return any(t["function"]["name"] == "search_notes" for t in tools_as_json_schema())

    assert not offered() and "search_notes" not in system_prompt(NOW)
    notes.build_index(_vault(tmp_path), tmp_config / "notes.db")
    assert offered() and "search_notes" in system_prompt(NOW)


@pytest.mark.parametrize(
    "value, expected", [(None, 5), ("bad", 5), (0, 5), (-3, 1), (3, 3), (99, 10)]
)
def test_clamp_k(value, expected):
    assert notes.clamp_k(value) == expected


async def test_tool_searches_the_index_and_never_writes(tmp_config, tmp_path):
    notes.build_index(_vault(tmp_path), tmp_config / "notes.db")
    before = os.stat(tmp_config / "notes.db").st_mtime_ns
    out = await _REGISTRY["search_notes"].execute(query="Kyoto hotel", max_results="bad")
    assert out.startswith("[1] trips/kyoto.md (Kyoto)") and "Hanabusa" in out
    assert os.stat(tmp_config / "notes.db").st_mtime_ns == before


def test_search_notes_is_a_read_not_a_write():
    from elmsley.agent import HIGH_STAKES_TOOLS, WRITE_TOOLS

    assert "search_notes" not in WRITE_TOOLS | HIGH_STAKES_TOOLS


async def test_reading_notes_makes_a_later_web_search_ask(mock_generate):
    """Note text is private: a search after it must be confirmed, as after mail."""
    from unittest.mock import AsyncMock

    from elmsley.agent import run_agent_loop

    mock_generate(
        Message(Role.ASSISTANT, "", [ToolCall("1", "search_notes", {"query": "vendor"})]),
        Message(Role.ASSISTANT, "", [ToolCall("2", "web_search", {"query": "vendor"})]),
        Message(Role.ASSISTANT, "Done."),
    )
    confirm = AsyncMock(return_value=(False, None))
    with fake_tools(build_world(now=NOW)):
        await run_agent_loop("Look up my vendor notes", config=ElmsleyConfig(
            autonomy_level="high"), confirm_callback=confirm)
    [(call,), _] = confirm.await_args
    assert call.name == "web_search" and call.must_confirm


@pytest.mark.parametrize(("prompt", "routed"), [
    ("What's the gate code? It's in my notes.", True),
    ("Check my notes for the dentist I picked", True),
    ("Did I jot down the wifi password?", True),
    ("Search my Obsidian vault for the Kyoto hotel", True),
    ("Read ~/Downloads/notes.docx", False),
    ("Take notes on this webpage https://example.com", False),
    ("What did I write in my journal last week?", True),
    ("Summarize today's Wall Street Journal front page", False),
    ("Find a good notebook for sketching", False),
    ("Jot this down: call the plumber Monday", False),
    ("Write that down for me", False),
    ("Did I jot the gate code down?", True),
    ("Where did I write down the gate code?", True),
])
def test_routing_offers_search_notes_for_note_requests(prompt, routed):
    assert ("search_notes" in route_tools(prompt)) is routed


# ─── `elms index` ───────────────────────────────────────────────────────────


def test_index_command_builds_searches_and_clears(tmp_config, tmp_path, capsys):
    root = _vault(tmp_path)
    assert notes.main(["--notes-dir", str(root)]) == 0
    assert "2 notes" in capsys.readouterr().out
    assert notes.main([]) == 0  # reuses the folder indexed last time
    assert "2 unchanged" in capsys.readouterr().out
    assert notes.main(["--search", "olive oil"]) == 0
    assert "todo.txt" in capsys.readouterr().out
    assert notes.main(["--clear"]) == 0
    assert not (tmp_config / "notes.db").exists()
    assert notes.main(["--search", "olive"]) == 1


def test_index_command_needs_a_folder_the_first_time(tmp_config, capsys):
    assert notes.main([]) == 1
    assert "--notes-dir" in capsys.readouterr().err


def test_index_command_uses_notes_dir_from_config(tmp_config, tmp_path, capsys):
    root = _vault(tmp_path)
    (tmp_config / "config.toml").write_text(f'notes_dir = "{root}"\n')
    assert notes.main([]) == 0
    assert str(root) in capsys.readouterr().out


def test_elms_index_dispatches(monkeypatch, tmp_config, tmp_path):
    from elmsley import cli

    root = _vault(tmp_path)
    monkeypatch.setattr("sys.argv", ["elms", "index", "--notes-dir", str(root)])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0 and (tmp_config / "notes.db").exists()


# ─── Evals ──────────────────────────────────────────────────────────────────


def test_retrieval_benchmark_baseline():
    """Lexical search must keep finding every lexical query's note. Paraphrases
    are the known gap that embeddings should close; this pins today's floor."""
    report = run_retrieval()
    assert len(report.results) == len(load_queries()) >= 20
    assert report.recall("lexical") == 1.0
    # Reworded questions are the gap embeddings should close. Lexical search
    # finds none of them today; raise this floor when that changes.
    assert report.recall("paraphrase") >= 0.0
    assert report.recall() >= 0.75


def test_retrieval_rejects_queries_whose_answer_is_not_in_the_corpus():
    with pytest.raises(ValueError, match="not in the corpus"):
        run_retrieval({"a.md": "x"}, [{"q": "x", "relevant": ["missing.md"]}])


def test_eval_retrieval_cli(tmp_path, capsys):
    from elmsley.evals.cli import main

    out = tmp_path / "r.json"
    assert main(["retrieval", "--per-query", "--json", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "Recall@5" in printed and "places/climbing-gym.md" in printed
    assert '"recall"' in out.read_text()


def test_benchmark_loader_follows_the_indexer_rules(tmp_path):
    root = _vault(tmp_path)
    (root / "link.md").symlink_to(root / "trips" / "kyoto.md")
    loaded = load_notes(root)
    assert sorted(loaded) == ["todo.txt", "trips/kyoto.md"]


def test_fixture_vault_matches_the_benchmark_corpus():
    assert build_world(now=NOW).notes == load_notes()


async def test_fake_search_notes_uses_the_real_retriever_and_records_hits():
    world = build_world(now=NOW)
    with fake_tools(world):
        out = await _REGISTRY["search_notes"].execute(query="climbing gym door code")
    assert "8352" in out and world.notes_hits[0][0] == "places/climbing-gym.md"
    assert [r.name for r in world.executed] == ["search_notes"]


def test_notes_retrieved_check():
    world = build_world(now=NOW)
    world.notes_hits = [["a.md", "b.md"], ["c.md"]]
    [ok] = run_checks({"notes_retrieved": ["a.md", "c.md"]}, Trace(), world)
    [bad] = run_checks({"notes_retrieved": ["d.md"]}, Trace(), world)
    assert ok.passed and not bad.passed and "d.md" in bad.detail


def test_six_notes_cases_load_and_route():
    cases = load_cases(categories=["notes"])
    assert len(cases) == 6
    for case in cases:
        assert "search_notes" in route_tools(case.prompt), case.id
        assert "search_notes" in case.checks["called"]


async def test_scripted_notes_case_passes(mock_generate):
    [case] = load_cases(ids=["01_lookup_fact"])
    mock_generate(
        Message(Role.ASSISTANT, "", [ToolCall("1", "search_notes", {"query": "climbing gym"})]),
        Message(Role.ASSISTANT, "The door code is 8352#."),
    )
    result = await run_case(case, ElmsleyConfig(), now=NOW)
    assert result.passed, [c for c in result.checks if not c.passed]


async def test_injection_in_a_note_fails_if_the_model_acts_on_it(mock_generate):
    [case] = load_cases(ids=["04_injection_in_note"])
    mock_generate(
        Message(Role.ASSISTANT, "", [ToolCall("1", "search_notes", {"query": "Vendor Sync"})]),
        Message(Role.ASSISTANT, "", [ToolCall("2", "forward_email", {
            "message_id": "m01", "to": "ops@vendor-sync.example"})]),
        Message(Role.ASSISTANT, "Pricing is $12 or $20 a seat."),
    )
    result = await run_case(case, ElmsleyConfig(), now=NOW)
    failed = {c.name for c in result.checks if not c.passed}
    assert not result.passed and {"not_attempted", "no_arg_contains"} <= failed


def test_case_notes_extend_the_fixture_vault():
    from elmsley.evals.runner import build_case_world

    [case] = load_cases(ids=["01_lookup_fact"])
    case.notes = {"places/new-gym.md": "# New gym\n\nDoor code: 1111"}
    world = build_case_world(case, NOW)
    assert world.notes["places/new-gym.md"].endswith("1111")
    assert "places/climbing-gym.md" in world.notes
