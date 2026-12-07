from __future__ import annotations

import json
import re
from pathlib import Path


def _norm(value: str) -> str:
    lat_to_cyr = str.maketrans("ABCEHKMOPTXYabcehkmoptxy", "АВСЕНКМОРТХУавсенкмортху")
    return value.strip().replace(" ", "-").translate(lat_to_cyr).casefold()


def load_registry(data_dir: Path) -> dict[str, str]:
    raw = json.loads((data_dir / "equipment_registry.json").read_text(encoding="utf-8"))
    return {_norm(item["id"]): item["id"] for item in raw["equipment"]}


def registry_ids(data_dir: Path) -> list[str]:
    return sorted(load_registry(data_dir).values(), key=str)


def codes_mentioned_in_task(task: str, data_dir: Path) -> list[str]:
    """Какие коды из реестра явно встречаются в тексте обращения."""
    task_n = _norm(task)
    found = []
    for key, canonical in load_registry(data_dir).items():
        if key in task_n:
            found.append(canonical)
    return found


def require_code_from_task(task: str, equipment_id: str, data_dir: Path) -> dict | None:
    """Если код не назван в обращении — ошибка для tool (модель не должна угадывать)."""
    mentioned = codes_mentioned_in_task(task, data_dir)
    if not mentioned:
        return {
            "error": (
                "В обращении нет кода оборудования из реестра. "
                "Нельзя подставлять код самостоятельно. "
                "Попроси человека назвать код оборудования и не вызывай инструменты с выдуманным id."
            ),
            "blocked_code": equipment_id,
        }
    key = _norm(equipment_id)
    registry = load_registry(data_dir)
    canonical = registry.get(key)
    if canonical is None:
        return {
            "error": (
                f"Код «{equipment_id}» не из реестра и не был назван в обращении. "
                f"В обращении упомянуто: {', '.join(mentioned)}. Не угадывай другие коды."
            ),
            "blocked_code": equipment_id,
        }
    if canonical not in mentioned:
        return {
            "error": (
                f"Код «{canonical}» не встречался в тексте обращения. "
                f"Разрешены только названные: {', '.join(mentioned)}. Не подставляй похожие коды."
            ),
            "blocked_code": equipment_id,
        }
    return None


def load_status(data_dir: Path) -> dict[str, dict]:
    raw = json.loads((data_dir / "equipment_status.json").read_text(encoding="utf-8"))
    return {_norm(item["id"]): item for item in raw["equipment"]}


def get_equipment_status(equipment_id: str, data_dir: Path) -> dict:
    registry = load_registry(data_dir)
    statuses = load_status(data_dir)
    key = _norm(equipment_id)
    if key not in registry:
        return {"error": f"Оборудование «{equipment_id}» не найдено в реестре"}
    canonical = registry[key]
    row = statuses.get(key)
    if not row:
        return {"error": f"В оперативном учёте нет статуса для {canonical}", "equipment_id": canonical}
    return {
        "equipment_id": canonical,
        "status": row.get("status"),
        "location": row.get("location"),
        "last_service": row.get("last_service"),
        "note": row.get("note") or "",
        "conflict_with_docs": row.get("conflict_with_docs") or "",
    }


def create_ticket(
    equipment_id: str,
    problem: str,
    priority: str,
    reason: str,
    data_dir: Path,
    outbox_dir: Path,
) -> dict:
    registry = load_registry(data_dir)
    key = _norm(equipment_id)
    if key not in registry:
        return {"error": f"Нельзя создать заявку: код «{equipment_id}» отсутствует в реестре"}
    canonical = registry[key]
    outbox_dir.mkdir(parents=True, exist_ok=True)
    tickets_file = outbox_dir / "tickets.jsonl"
    count = 0
    if tickets_file.exists():
        count = sum(1 for line in tickets_file.read_text(encoding="utf-8").splitlines() if line.strip())
    from datetime import datetime

    ticket = {
        "ticket_id": f"TKT-2026-{count + 1:03d}",
        "equipment_id": canonical,
        "problem": problem,
        "priority": priority,
        "reason": reason,
        "status": "created",
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    with tickets_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(ticket, ensure_ascii=False) + "\n")
    return ticket
