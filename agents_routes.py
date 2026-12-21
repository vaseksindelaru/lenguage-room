"""Rutas de la "reunión" del The Command Roost.

GET  /api/agents/sections            → registro de secciones
GET  /api/agents/report?section=     → informe de una sección
POST /api/agents/meeting {sections?} → todos los informes + resumen
POST /api/agents/decide {section, decision, before, after, reason}
                                    → diario de decisiones (aprobadas)
GET  /api/agents/decisions?section=  → últimas decisiones
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

from aiohttp import web

import section_agents

logger = logging.getLogger("agents_routes")

JOURNAL = Path.home() / ".english-bot" / "krk9_decisions.jsonl"
CHALLENGES = Path.home() / ".english-bot" / "krk9_challenges.json"


def _append_decision(entry: dict) -> None:
    JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    with JOURNAL.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _read_decisions(section: str = "", limit: int = 30) -> list[dict]:
    if not JOURNAL.exists():
        return []
    out = []
    try:
        for line in JOURNAL.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if not section or d.get("section") == section:
                out.append(d)
    except Exception:
        return []
    return out[-limit:][::-1]


def _read_challenges() -> list[dict]:
    if not CHALLENGES.exists():
        return []
    try:
        data = json.loads(CHALLENGES.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write_challenges(items: list[dict]) -> None:
    CHALLENGES.parent.mkdir(parents=True, exist_ok=True)
    tmp = CHALLENGES.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CHALLENGES)


async def challenges_get_handler(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "challenges": _read_challenges()})


async def challenges_post_handler(request: web.Request) -> web.Response:
    """POST /api/agents/challenges {title, due, description?}

    El reto queda en KRK-9 siempre; si Calendar permite escribir, también se
    apunta como evento de día completo en Google.
    """
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    title = (body.get("title") or "").strip()
    due = (body.get("due") or "").strip()
    if not title or not due:
        return web.json_response({"ok": False, "error": "title y due son obligatorios"}, status=400)
    entry = {
        "id": "ch_" + uuid.uuid4().hex[:8],
        "title": title, "due": due,
        "description": (body.get("description") or "")[:2000],
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "calendar_event_id": None, "calendar_error": None,
    }
    # Espejo al calendario (best effort: no rompe el reto si falla).
    try:
        import gcalendar
        ev = gcalendar.create_event(
            title=f"Reto: {title}", start=due, end=due, all_day=True,
            description=entry["description"] or "Reto apuntado desde el The Command Roost de KRK-9.",
        )
        entry["calendar_event_id"] = ev.get("id")
    except Exception as e:  # noqa: BLE001
        entry["calendar_error"] = str(e)
    items = _read_challenges()
    items.append(entry)
    _write_challenges(items)
    return web.json_response({"ok": True, "challenge": entry})


async def challenges_delete_handler(request: web.Request) -> web.Response:
    cid = request.match_info.get("cid", "")
    items = [c for c in _read_challenges() if c.get("id") != cid]
    _write_challenges(items)
    return web.json_response({"ok": True, "challenges": items})


async def sections_handler(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "sections": section_agents.sections()})


async def report_handler(request: web.Request) -> web.Response:
    section = request.query.get("section", "")
    return web.json_response({"ok": True, "report": section_agents.run_agent(section)})


async def meeting_handler(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        body = {}
    wanted = body.get("sections") if isinstance(body.get("sections"), list) else None
    return web.json_response({"ok": True, "meeting": section_agents.meeting(wanted)})


async def decide_handler(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)
    section = (body.get("section") or "").strip()
    decision = (body.get("decision") or "").strip()
    if not section or not decision:
        return web.json_response({"ok": False, "error": "section y decision son obligatorios"}, status=400)
    entry = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "section": section,
        "decision": decision,
        "before": body.get("before"),
        "after": body.get("after"),
        "reason": body.get("reason") or "",
        "approved_by": body.get("approved_by") or "operador",
        "task_id": None, "calendar_event_id": None, "calendar_error": None,
    }
    # Tarea en KRK-9 (+ espejo al calendario) si la decisión tiene fecha.
    due = (body.get("due") or "").strip()
    if due:
        task = {
            "id": "ch_" + uuid.uuid4().hex[:8],
            "title": (body.get("task_title") or decision)[:200], "due": due,
            "description": (body.get("after") or decision)[:2000],
            "created": entry["at"], "calendar_event_id": None, "calendar_error": None,
        }
        try:
            import gcalendar
            ev = gcalendar.create_event(
                title=f"Tarea: {task['title']}", start=due, end=due, all_day=True,
                description=task["description"] or "Tarea aprobada en la reunión de KRK-9.",
            )
            task["calendar_event_id"] = ev.get("id")
        except Exception as e:  # noqa: BLE001
            task["calendar_error"] = str(e)
        items = _read_challenges()
        items.append(task)
        _write_challenges(items)
        entry["task_id"] = task["id"]
        entry["calendar_event_id"] = task["calendar_event_id"]
        entry["calendar_error"] = task["calendar_error"]
    _append_decision(entry)
    return web.json_response({"ok": True, "decision": entry})


async def decisions_handler(request: web.Request) -> web.Response:
    section = request.query.get("section", "")
    try:
        limit = int(request.query.get("limit", "30"))
    except ValueError:
        limit = 30
    return web.json_response({"ok": True, "decisions": _read_decisions(section, limit)})


def register_agents_routes(app: web.Application, cors=None) -> None:
    routes = [
        app.router.add_get("/api/agents/sections", sections_handler),
        app.router.add_get("/api/agents/report", report_handler),
        app.router.add_post("/api/agents/meeting", meeting_handler),
        app.router.add_post("/api/agents/decide", decide_handler),
        app.router.add_get("/api/agents/decisions", decisions_handler),
        app.router.add_get("/api/agents/challenges", challenges_get_handler),
        app.router.add_post("/api/agents/challenges", challenges_post_handler),
        app.router.add_delete("/api/agents/challenges/{cid}", challenges_delete_handler),
    ]
    if cors is not None:
        for r in routes:
            cors.add(r)
