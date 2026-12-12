"""The to-do list is real: a JSON file in Elms's config folder.

It was a stub returning "[STUB] Todo added", while the README listed it
under real tools and the evals scored it against a working fake. Its
replies match the eval fixture's, so the evals exercise what ships.
"""

import asyncio
import json
import multiprocessing
from multiprocessing.synchronize import Barrier
from pathlib import Path

from elmsley import config
from elmsley.tools.todo import _add_todo, _complete_todo, _list_todos


async def test_add_list_complete_round_trip(tmp_config):
    assert await _list_todos() == "No todos found."

    added = await _add_todo("Renew passport", due_date="2027-01-15")
    assert added == "Todo added: Renew passport (ID: t1)"
    await _add_todo("Call the plumber")

    assert await _list_todos() == (
        "[ ] t1: Renew passport (due 2027-01-15)\n[ ] t2: Call the plumber"
    )
    assert await _complete_todo("t1") == "Completed: Renew passport"
    assert (await _list_todos()).startswith("[x] t1: Renew passport")


async def test_survives_a_restart(tmp_config):
    await _add_todo("Water the plants")
    stored = json.loads((tmp_config / "todos.json").read_text())
    assert stored["todos"][0]["title"] == "Water the plants"
    assert "Water the plants" in await _list_todos()


async def test_completing_an_unknown_id_is_an_error(tmp_config):
    assert await _complete_todo("t9") == "Error: no todo t9"


async def test_ids_are_not_reused_after_completion(tmp_config):
    await _add_todo("one")
    await _complete_todo("t1")
    assert (await _add_todo("two")).endswith("(ID: t2)")


def _add_from_second_process(directory: Path, barrier: Barrier, count: int) -> None:
    config.CONFIG_DIR = directory
    for i in range(count):
        barrier.wait(timeout=10)
        asyncio.run(_add_todo(f"new {i}"))


async def test_add_and_complete_across_processes(tmp_config: Path) -> None:
    count = 8
    for i in range(count):
        await _add_todo(f"original {i}")

    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    other = ctx.Process(target=_add_from_second_process, args=(tmp_config, barrier, count))
    other.start()
    try:
        for i in range(count):
            await asyncio.to_thread(barrier.wait, timeout=10)
            await _complete_todo(f"t{i + 1}")
        await asyncio.to_thread(other.join, timeout=10)
        assert other.exitcode == 0
    finally:
        if other.is_alive():
            other.terminate()
            other.join()

    todos = json.loads((tmp_config / "todos.json").read_text())["todos"]
    assert all(t["done"] for t in todos[:count])
    assert [t["title"] for t in todos[count:]] == [f"new {i}" for i in range(count)]
    assert [t["id"] for t in todos] == [f"t{i + 1}" for i in range(2 * count)]
