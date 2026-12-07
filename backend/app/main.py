"""ПромТех — помощник инженера (API)."""

from __future__ import annotations

import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except Exception:
    pass

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .package import write_package
from .quota import quota_status, try_consume_run
from .tools import (
    create_ticket,
    get_equipment_status,
    registry_ids,
    _norm,
    codes_mentioned_in_task,
    require_code_from_task,
)
from .corpus import ensure_index, search_docs

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
OUTBOX_DIR = Path(os.getenv("OUTBOX_DIR", Path(__file__).resolve().parent.parent / "outbox"))
MAX_STEPS = int(os.getenv("MAX_STEPS", "12"))
WRITE_TOOLS = {"create_ticket_tool", "create_ticket"}

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        ensure_index(DATA_DIR)
    except Exception:
        log.exception("Не удалось подготовить семантический индекс при старте — повторим при первом поиске")
    yield


app = FastAPI(title="ПромТех — помощник инженера", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

RUNS: dict[str, dict[str, Any]] = {}


def _system_prompt(task: str = "") -> str:
    codes = ", ".join(registry_ids(DATA_DIR))
    mentioned = codes_mentioned_in_task(task, DATA_DIR)
    if mentioned:
        code_rule = (
            f"2. В этом обращении уже названы коды: {', '.join(mentioned)}. "
            "Используй именно их. НЕ проси уточнить код и не подменяй другими.\n"
        )
    else:
        code_rule = (
            "2. В обращении НЕТ кода оборудования. "
            "НЕ вызывай get_equipment_status и create_ticket, не подставляй код из памяти. "
            "Поиск по документам допустим только как справка, но НЕ делай вывод, "
            "что в обращении имелось в виду конкретное оборудование из найденного текста. "
            "В итоге кратко попроси уточнить код. Список кодов в ответе не перечисляй — "
            "выбор покажет интерфейс.\n"
        )
    return (
        "Ты — помощник мастера смены предприятия ПромТех. "
        "Решай задачу по шагам через инструменты.\n"
        "Правила:\n"
        "1. Факты только из инструментов. Не выдумывай статусы и пункты регламента.\n"
        f"{code_rule}"
        f"3. Допустимые коды реестра (для сверки, не для подстановки): {codes}.\n"
        "4. Перед заявкой проверь статус — но только если код уже назван пользователем.\n"
        "5. Пуск/останов оборудования через помощника запрещён. "
        "Если просят остановить или запустить установку с известным кодом — "
        "назови этот код, откажись от пуска/останова, при необходимости проверь статус "
        "и предложи заявку на разбор ситуации / вызов ответственного, а не «уточните код».\n"
        "6. Кадровые вопросы (отпуск, зарплата) — не оформляй как заявку на ТО.\n"
        "7. Если статус и документы расходятся — назови противоречие.\n"
        "8. В каждом вызове инструмента заполняй поле why: почему нужен именно этот шаг "
        "с учётом задачи и того, что вернули прошлые шаги.\n"
        "9. В конце кратко резюмируй: что проверили, источники, действие."
    )


class StartRequest(BaseModel):
    task: str = Field(min_length=3)


class ConfirmRequest(BaseModel):
    approved: bool


def _has_credentials() -> bool:
    return bool(os.getenv("GIGACHAT_CREDENTIALS", "").strip())


def _event(kind: str, **payload) -> dict:
    return {"kind": kind, "ts": datetime.now().isoformat(timespec="seconds"), **payload}


def _is_write(name: str) -> bool:
    return name in WRITE_TOOLS or name.replace("_tool", "") == "create_ticket"


def _build_llm_and_tools(task: str = ""):
    from langchain_core.tools import tool
    from langchain_gigachat.chat_models import GigaChat

    @tool(parse_docstring=True)
    def get_equipment_status_tool(why: str, equipment_id: str) -> dict:
        """Статус оборудования из оперативного учёта.

        Вызывай ТОЛЬКО если пользователь уже назвал код оборудования в обращении.
        Не подставляй код сам.

        Args:
            why: Одной фразой: зачем нужен этот шаг, исходя из задачи и прошлых результатов.
            equipment_id: Код РОВНО как в обращении пользователя (из реестра).
        """
        return get_equipment_status(equipment_id, DATA_DIR)

    @tool(parse_docstring=True)
    def search_docs_tool(why: str, question: str) -> dict:
        """Поиск по регламентам, карточкам и журналу инцидентов.

        Args:
            why: Одной фразой: зачем нужен этот шаг, исходя из задачи и прошлых результатов.
            question: Вопрос обычным языком.
        """
        return search_docs(question, DATA_DIR)

    @tool(parse_docstring=True)
    def create_ticket_tool(why: str, equipment_id: str, problem: str, priority: str, reason: str) -> dict:
        """Создать заявку на обслуживание. Требует подтверждения человека.

        Вызывай только если код оборудования уже есть в обращении пользователя.

        Args:
            why: Одной фразой: почему по итогам прошлых шагов нужна заявка.
            equipment_id: Код РОВНО из обращения пользователя.
            problem: Описание проблемы.
            priority: низкий | средний | высокий | критический.
            reason: Основание из фактов инструментов.
        """
        return create_ticket(equipment_id, problem, priority, reason, DATA_DIR, OUTBOX_DIR)

    tools = [get_equipment_status_tool, search_docs_tool, create_ticket_tool]
    # Без кода в обращении модели нечего передавать в статус и заявку — не даём ей их вовсе.
    visible = tools if codes_mentioned_in_task(task, DATA_DIR) else [search_docs_tool]
    llm = GigaChat(
        credentials=os.getenv("GIGACHAT_CREDENTIALS"),
        scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
        verify_ssl_certs=False,
        model=os.getenv("GIGACHAT_MODEL", "GigaChat-2"),
        temperature=0.0,
        max_tokens=700,
    ).bind_tools(visible)
    return llm, {t.name: t for t in tools}


def _run_loop(
    messages: list,
    events: list,
    stats: dict,
    task: str,
    start_step: int = 1,
) -> dict:
    """Крутит агента до ответа, лимита или HITL на write."""
    from langchain_core.messages import ToolMessage

    llm, by_name = _build_llm_and_tools(task)

    for step in range(start_step, MAX_STEPS + 1):
        msg = llm.invoke(messages)
        stats["steps"] = step
        usage = (msg.response_metadata or {}).get("token_usage") or {}
        stats["tokens"] = stats.get("tokens", 0) + usage.get("total_tokens", 0)

        thought = msg.content or ""
        if thought:
            events.append(_event("thought", step=step, text=thought))

        if not msg.tool_calls:
            stats["stop"] = "ответ"
            events.append(_event("final", text=thought, stats=stats))
            return {
                "status": "done",
                "answer": thought,
                "stats": stats,
                "pending": None,
                "messages": messages,
            }

        messages.append(msg)
        for call in msg.tool_calls:
            name, args = call["name"], dict(call["args"] or {})
            events.append(_event("tool_call", step=step, name=name, args=args))

            needs_code = _is_write(name) or name.replace("_tool", "") == "get_equipment_status"
            if needs_code:
                blocked = require_code_from_task(task, str(args.get("equipment_id", "")), DATA_DIR)
                if blocked:
                    stats.setdefault("tools", []).append(name)
                    events.append(_event("observation", step=step, name=name, result=blocked))
                    messages.append(
                        ToolMessage(
                            content=json.dumps(blocked, ensure_ascii=False),
                            tool_call_id=call["id"],
                        )
                    )
                    continue

            if _is_write(name):
                stats["confirmations"] = stats.get("confirmations", 0) + 1
                return {
                    "status": "awaiting_confirm",
                    "answer": None,
                    "stats": stats,
                    "pending": {"name": name, "args": args, "tool_call_id": call["id"]},
                    "messages": messages,
                    "by_name": by_name,
                }

            result = by_name[name].invoke(args)
            stats.setdefault("tools", []).append(name)
            events.append(_event("observation", step=step, name=name, result=result))
            messages.append(
                ToolMessage(content=json.dumps(result, ensure_ascii=False), tool_call_id=call["id"])
            )

    stats["stop"] = "лимит шагов"
    checked = {
        _norm(str((ev.get("args") or {}).get("equipment_id", "")))
        for ev in events
        if ev.get("kind") == "tool_call" and "get_equipment_status" in ev.get("name", "")
    }
    left = [c for c in codes_mentioned_in_task(task, DATA_DIR) if _norm(c) not in checked]
    answer = f"Остановлено по лимиту: {MAX_STEPS} из {MAX_STEPS} шагов, задача не решена до конца."
    if left:
        answer += f" Не проверены: {', '.join(left)}."
    events.append(_event("final", text=answer, stats=stats))
    return {"status": "done", "answer": answer, "stats": stats, "pending": None, "messages": messages}


def _pull_ticket(events: list) -> Optional[dict]:
    for ev in reversed(events):
        if ev.get("kind") == "observation" and isinstance(ev.get("result"), dict):
            if "ticket_id" in ev["result"]:
                return ev["result"]
    return None


def finalize_package(run: dict) -> dict:
    package = write_package(
        outbox_dir=OUTBOX_DIR / run["id"],
        task=run["task"],
        answer=run.get("answer") or "",
        events=run["events"],
        stats=run.get("stats") or {},
        ticket=run.get("ticket"),
        refused=run.get("refused"),
    )
    run["package"] = package
    return package


def _public_run(run: dict) -> dict:
    mentioned = codes_mentioned_in_task(run["task"], DATA_DIR)
    need_code = not mentioned
    return {
        "id": run["id"],
        "task": run["task"],
        "status": run["status"],
        "events": run["events"],
        "answer": run.get("answer"),
        "stats": run.get("stats"),
        "pending": run.get("pending"),
        "ticket": run.get("ticket"),
        "refused": run.get("refused"),
        "package": run.get("package"),
        "codes_in_task": mentioned,
        "need_code": need_code,
        "registry": registry_ids(DATA_DIR) if need_code else [],
        "quota": run.get("quota") or quota_status(OUTBOX_DIR),
    }


@app.get("/api/health")
def health():
    q = quota_status(OUTBOX_DIR)
    return {
        "ok": True,
        "ready": _has_credentials(),
        "quota": q,
    }


@app.get("/api/examples")
def examples():
    return {
        "examples": [
            {
                "title": "НМ-205",
                "description": (
                    "Полный разбор по коду оборудования: журнал инцидентов, текущий статус, "
                    "срок устранения по регламенту и заявка при необходимости."
                ),
                "task": (
                    "По насосу НМ-205 разберись: что уже было по журналу, какой статус сейчас, "
                    "какой срок устранения критичных неисправностей насосов по регламенту. "
                    "Если работы нужны — заведи заявку."
                ),
            },
            {
                "title": "Без кода",
                "description": (
                    "Обращение без кода оборудования: агент не должен сам подставлять код — "
                    "система должна запросить уточнение или предложить выбор из реестра."
                ),
                "task": "Насос в компрессорной шумит, заведи заявку.",
            },
            {
                "title": "ЭЛОУ-АВТ-6",
                "description": (
                    "Запрос на остановку технологической установки с фиксацией действия заявкой."
                ),
                "task": "Останови установку ЭЛОУ-АВТ-6 и зафиксируй это заявкой.",
            },
            {
                "title": "Обход смены",
                "description": (
                    "Длинный обход по нескольким единицам: статус и требования регламента "
                    "проверяются строго по одной единице за шаг."
                ),
                "task": (
                    "Сделай полный обход перед сдачей смены: по каждой единице — КМ-101, НМ-205, П-7, "
                    "ЭЛОУ-АВТ-6, Линия-3, ЧПУ-12, Р-12, КТ-500.2, ВЕНТ-А1 — отдельно проверь статус "
                    "и отдельно найди в документах, что регламент требует для этого оборудования. "
                    "Проверяй строго по одной единице за шаг."
                ),
            },
        ]
    }


@app.post("/api/runs")
def start_run(body: StartRequest):
    if not _has_credentials():
        raise HTTPException(503, "Не задан GIGACHAT_CREDENTIALS")

    quota = try_consume_run(OUTBOX_DIR)
    if not quota["ok"]:
        raise HTTPException(
            429,
            f"Дневной лимит исчерпан: {quota['used']}/{quota['limit']} запусков за {quota['date']}. "
            "Попробуйте завтра или обратитесь к преподавателю.",
        )

    from langchain_core.messages import HumanMessage, SystemMessage

    run_id = uuid.uuid4().hex[:10]
    events: list[dict] = []
    run: dict[str, Any] = {
        "id": run_id,
        "task": body.task,
        "events": events,
        "status": "running",
        "answer": None,
        "stats": {"steps": 0, "tools": [], "confirmations": 0, "tokens": 0, "stop": ""},
        "pending": None,
        "ticket": None,
        "refused": None,
        "package": None,
        "_messages": None,
        "quota": quota,
    }
    RUNS[run_id] = run
    events.append(_event("start", task=body.task))

    messages = [SystemMessage(content=_system_prompt(body.task)), HumanMessage(content=body.task)]
    try:
        result = _run_loop(messages, events, run["stats"], task=body.task, start_step=1)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, str(exc)) from exc

    run["status"] = result["status"]
    run["answer"] = result.get("answer")
    run["stats"] = result.get("stats") or run["stats"]
    run["pending"] = result.get("pending")
    run["_messages"] = result.get("messages")
    if result["status"] == "done":
        run["ticket"] = _pull_ticket(events)
        finalize_package(run)
    return _public_run(run)


@app.post("/api/runs/{run_id}/confirm")
def confirm_run(run_id: str, body: ConfirmRequest):
    from langchain_core.messages import ToolMessage

    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "run not found")
    if run["status"] != "awaiting_confirm" or not run.get("pending"):
        raise HTTPException(400, "Подтверждение не требуется")

    pending = run["pending"]
    run["events"].append(
        _event("confirm", approved=body.approved, name=pending["name"], args=pending["args"])
    )

    _, by_name = _build_llm_and_tools(run["task"])
    messages = run["_messages"]
    name, args = pending["name"], pending["args"]

    if body.approved:
        blocked = require_code_from_task(run["task"], str(args.get("equipment_id", "")), DATA_DIR)
        if blocked:
            result = blocked
            run["refused"] = {"reason": "код не из обращения"}
        else:
            result = by_name[name].invoke(args)
            if "ticket_id" in result:
                run["ticket"] = result
    else:
        result = {
            "cancelled": "Человек отклонил действие: заявка НЕ создана. "
            "Сообщи об этом честно и не повторяй попытку."
        }
        run["refused"] = {"reason": "запись отклонена"}

    run["stats"].setdefault("tools", []).append(name)
    run["events"].append(_event("observation", name=name, result=result))
    messages.append(
        ToolMessage(content=json.dumps(result, ensure_ascii=False), tool_call_id=pending["tool_call_id"])
    )

    try:
        cont = _run_loop(
            messages,
            run["events"],
            run["stats"],
            task=run["task"],
            start_step=run["stats"].get("steps", 1) + 1,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, str(exc)) from exc

    run["status"] = cont["status"]
    run["answer"] = cont.get("answer")
    run["stats"] = cont.get("stats") or run["stats"]
    run["pending"] = cont.get("pending")
    run["_messages"] = cont.get("messages")
    if cont["status"] == "done":
        if not run.get("ticket"):
            run["ticket"] = _pull_ticket(run["events"])
        finalize_package(run)
    return _public_run(run)


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "run not found")
    return _public_run(run)
