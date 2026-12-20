"""Rutas de la "reunión" del Puente de mando.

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
from datetime import datetime, timezone
from pathlib import Path

from aiohttp import web

import section_agents

logger = logging.getLogger("agents_routes")

JOURNAL = Path.home() / ".english-bot" / "krk9_decisions.jsonl"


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
    }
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
    ]
    if cors is not None:
        for r in routes:
            cors.add(r)
