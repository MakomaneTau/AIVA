import pytest

from app.database import connection
from app.services.memory.memory_service import MemoryService


@pytest.fixture
def memories(tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "memory.db"))
    connection.initialize_database()
    return MemoryService()


def test_retrieval_ranks_unique_whole_word_matches(memories):
    preference = "I prefer C++ for the desktop project."
    project_id = memories.save_memory(preference)["id"]
    duplicate_id = memories.save_memory(preference.upper())["id"]
    category_id = memories.save_memory("Keep builds offline.", "desktop-project")["id"]
    memories.save_memory("I prefer C# for the website.")
    memories.save_memory("My desktopography videos are archived.")

    matches = memories.retrieve_relevant_memories("What do you know about Ｃ＋＋ and my desktop project?", limit=2)

    assert [match["id"] for match in matches] == [duplicate_id, category_id]
    assert memories.retrieve_relevant_memories("Could you tell me about it?") == []
    assert memories.retrieve_relevant_memories("What about the desktop project?", limit=0) == []
    assert any(memory["id"] == project_id for memory in memories.get_memories())


def test_follow_ups_inherit_only_the_recent_user_topic(memories):
    travel = memories.save_memory("My budget for Kyoto is R800 a day.")
    unrelated = memories.save_memory("My Cape Town budget is R950 a day.")
    context = [
        {"role": "user", "content": "Can we plan the Cape Town itinerary?"},
        {"role": "user", "content": "Let's talk about Kyoto."},
        {"role": "assistant", "content": "We could also visit Cape Town later."},
        {"role": "user", "content": "Tell me more."},
        {"role": "tool", "content": "Results for Cape Town"},
    ]

    follow_up = memories.retrieve_relevant_memories("What about the budget for it?", context=context)
    new_topic = memories.retrieve_relevant_memories("Can you tell me about Cape Town?", context=context)

    assert [match["id"] for match in follow_up] == [travel["id"]]
    assert [match["id"] for match in new_topic] == [unrelated["id"]]
    assert memories.retrieve_relevant_memories("Could you continue?", context=context) == [follow_up[0]]
    assert memories.retrieve_relevant_memories("Can you tell me about astronomy?", context=context) == []
    assert memories.retrieve_relevant_memories("What about the budget for it?") == []


def test_retrieval_reads_updates_and_deletions_immediately(memories):
    saved = memories.save_memory("I use Obsidian for meeting notes.")
    assert memories.retrieve_relevant_memories("Obsidian")[0]["id"] == saved["id"]

    memories.update_memory(saved["id"], "I use Joplin for meeting notes.")
    assert memories.retrieve_relevant_memories("Obsidian") == []
    assert memories.retrieve_relevant_memories("Joplin")[0]["id"] == saved["id"]

    memories.delete_memory(saved["id"])
    assert memories.retrieve_relevant_memories("Joplin") == []
