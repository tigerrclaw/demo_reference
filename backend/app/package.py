from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def write_package(
    outbox_dir: Path,
    task: str,
    answer: str,
    events: list[dict],
    stats: dict,
    ticket: dict | None,
    refused: dict | None,
) -> dict[str, Any]:
    outbox_dir.mkdir(parents=True, exist_ok=True)

    if ticket:
        ticket_payload = {"created": True, **ticket}
    elif refused:
        ticket_payload = {"created": False, "refusal": refused}
    else:
        ticket_payload = {"created": False, "refusal": {"reason": "заявка не создавалась"}}

    (outbox_dir / "ticket.json").write_text(
        json.dumps(ticket_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    sources = []
    for ev in events:
        if ev.get("kind") == "observation" and isinstance(ev.get("result"), dict):
            for s in ev["result"].get("sources") or []:
                sources.append(s.get("doc_id"))
    sources = sorted({s for s in sources if s})

    tools = stats.get("tools") or []
    lines = [
        "# Сменный лист",
        "",
        f"**Задача:** {task}",
        "",
        "## Краткий итог",
        "",
        answer or "—",
        "",
        "## Что проверили",
        "",
        f"- Инструменты по порядку: {', '.join(tools) if tools else '—'}",
        f"- Подтверждений записи: {stats.get('confirmations', 0)}",
        f"- Источники из поиска: {', '.join(sources) if sources else '—'}",
        "",
        "## Заявка",
        "",
    ]
    if ticket_payload.get("created"):
        lines.append(f"- Создана: `{ticket_payload.get('ticket_id')}` ({ticket_payload.get('equipment_id')})")
    else:
        lines.append(f"- Не создана: {ticket_payload.get('refusal', {}).get('reason', '—')}")

    note = "\n".join(lines)
    (outbox_dir / "shift_note.md").write_text(note, encoding="utf-8")

    trace = {"task": task, "stats": stats, "events": events}
    (outbox_dir / "trace.json").write_text(
        json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return {
        "dir": str(outbox_dir),
        "files": {
            "ticket.json": ticket_payload,
            "shift_note.md": note,
            "trace.json": {"stats": stats, "events_count": len(events)},
        },
    }
