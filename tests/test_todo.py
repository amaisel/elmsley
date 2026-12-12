"""The to-do list is real: a JSON file in Elms's config folder.

It was a stub returning "[STUB] Todo added", while the README listed it
under real tools and the evals scored it against a working fake. Its
replies match the eval fixture's, so the evals exercise what ships.
"""

import json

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
