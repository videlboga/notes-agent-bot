"""Smoke-test script for Notes Agent Bot (VID-295 QA)."""
import asyncio
import sys

sys.path.insert(0, "/opt/notes_agent_bot")

from persistence import create_note
from agent_client import AgentClient


async def main():
    client = AgentClient("http://bot-v2-core-api:8000")
    telegram_id = 999999002  # synthetic QA user

    # 1. Test chat /start-like greeting
    r = await client.chat(telegram_id=telegram_id, text="Привет! Как тебя зовут?", username="qa_smoke")
    print("[chat] text:", r.get("text", "")[:120])
    assert r.get("text"), "chat response is empty"

    # 2. Test note persistence (text)
    note = create_note(
        telegram_id=telegram_id,
        text="QA smoke note: meeting about budget at 15:00",
        source="notes_agent_bot",
        username="qa_smoke",
    )
    print("[persist] note id:", note.id, "user_id:", note.user_id)
    assert note.id and note.user_id, "note not persisted"

    # 3. Test question to agent
    r = await client.chat(telegram_id=telegram_id, text="Найди заметки про budget")
    print("[question] text:", r.get("text", "")[:120])

    # 4. Test note with link
    note2 = create_note(
        telegram_id=telegram_id,
        text="https://example.com/qa-test-link QA test link",
        source="notes_agent_bot",
        username="qa_smoke",
    )
    print("[link] note id:", note2.id)
    assert note2.id, "link note not persisted"

    print("\nSMOKE TEST PASSED")


if __name__ == "__main__":
    asyncio.run(main())
