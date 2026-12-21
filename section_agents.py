"""Agentes de sección del The Command Roost (KRK-9).

Cada sección de KRK-9 tiene un agente ligero que NO piensa con un LLM:
solo comprueba hechos reales (estado, ficheros, servicios, APIs) y devuelve
un informe corto y estructurado. El asistente (el orquestador) es el único
que razona sobre esos informes y propone decisiones.

Forma de cada informe:
    {section, label, health, metrics, pending, questions, risk}

health: ok | warn | error | off
"""
from __future__ import annotations

import json
import os
import shutil
import socket
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
EB = HOME / ".english-bot"
LIBRARY_ROOT = Path(os.environ.get("KRK9_LIBRARY_ROOT", HOME / "wiki-llm"))
REPO = Path(__file__).resolve().parent


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _jsonl_count(path: Path) -> int:
    try:
        with path.open(encoding="utf-8") as fh:
            return sum(1 for line in fh if line.strip())
    except Exception:
        return 0


def _port_open(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def _report(section: str, label: str, health: str, metrics: dict,
            pending: list | None = None, questions: list | None = None,
            risk: str = "") -> dict:
    return {
        "section": section, "label": label, "health": health,
        "metrics": metrics, "pending": pending or [],
        "questions": questions or [], "risk": risk, "at": _now(),
    }


# ─── Secciones ────────────────────────────────────────────────

def _news_sources() -> list:
    """Fuentes del espacio principal, tal como las ve KRK-9."""
    try:
        import state_manager
        state = _json(EB / "state.json", {})
        cfg = state_manager.get_news_config(state, "legacy_vaclav")
        return cfg.get("sources") or []
    except Exception:
        return []


def agent_news() -> dict:
    ws_dir = EB / "ibbex-news" / "workspaces"
    spaces = []
    if ws_dir.is_dir():
        spaces = [p.name for p in ws_dir.iterdir() if p.is_dir()]
    sources = _news_sources()
    notices = _jsonl_count(EB / "ibbex_notices.jsonl")
    pending = []
    if not sources:
        pending.append("El espacio principal no tiene fuentes de noticias")
    if notices and not os.environ.get("IBBEX_TELEGRAM_CHAT_ID"):
        pending.append(f"{notices} avisos de IBBEX sin canal de entrega (dry_run)")
    return _report(
        "news", "📰 Briefing / Noticias",
        "ok" if sources else "warn",
        {"espacios": len(spaces) + 1, "fuentes_principal": len(sources), "avisos": notices},
        pending,
        ["¿Renombrar espacios o borrar los que ya no usas?"],
    )


def agent_library() -> dict:
    index = LIBRARY_ROOT / "index.jsonl"
    items = _jsonl_count(index)
    fields = {}
    for sub in ("raw", "sources", "concepts", "ideas", "themes", "book"):
        d = LIBRARY_ROOT / sub
        if d.is_dir():
            fields[sub] = sum(1 for _ in d.rglob("*") if _.is_file())
    size = 0
    try:
        for p in LIBRARY_ROOT.rglob("*"):
            if p.is_file():
                size += p.stat().st_size
    except Exception:
        pass
    pending = []
    if items == 0:
        pending.append("La biblioteca está vacía")
    return _report(
        "library", "📚 Library",
        "ok" if items else "warn",
        {"elementos": items, "ficheros": fields, "tamano_mb": round(size / 1048576, 1)},
        pending,
        ["¿Qué material merece entrar primero en wiki-llm?"],
    )


def agent_radio() -> dict:
    state = _json(EB / "radio.json", {})
    stations = state.get("stations") or []
    cur = (state.get("current") or {})
    track = cur.get("track") or {}
    pending = []
    if not any((s.get("tracks") or []) for s in stations):
        pending.append("Ninguna estación tiene canciones")
    return _report(
        "radio", "📻 Radio",
        "ok" if any((s.get("tracks") or []) for s in stations) else "warn",
        {"estaciones": len(stations),
         "canciones": sum(len(s.get("tracks") or []) for s in stations),
         "sonando": track.get("title") if track else None,
         "playing": bool(cur.get("playing"))},
        pending,
        ["¿La música de fondo es lo importante o el widget?"],
    )


def agent_charts() -> dict:
    cache = _json(EB / "charts_cache.json", {})
    keys = sorted(cache.keys())
    pending = [] if keys else ["Sin datos de mercado en caché"]
    return _report(
        "charts", "📈 Charts",
        "ok" if keys else "warn",
        {"series_en_cache": len(keys), "simbolos": sorted({k.split("|")[0] for k in keys})},
        pending,
        ["¿Qué símbolos sigues de verdad?"],
    )


def _projects_data() -> dict:
    return _json(EB / "ideas_store.json", {})


def agent_projects() -> dict:
    data = _projects_data()
    projects = data.get("projects") or []
    subs = sum(len(p.get("subprojects") or []) for p in projects)
    pending = []
    for p in projects:
        if not (p.get("sources") or []) and not (p.get("subprojects") or []):
            pending.append(f"Proyecto «{p.get('name', p.get('id'))}» sin fuentes ni casos")
    return _report(
        "projects", "📁 Proyectos",
        "ok" if projects else "warn",
        {"proyectos": len(projects), "subproyectos": subs},
        pending[:5],
        ["¿Qué proyecto debería subir de prioridad?"],
    )


def agent_mail() -> dict:
    has_cli = bool(shutil.which("himalaya"))
    conf = HOME / ".config" / "himalaya" / "config.toml"
    pending = [] if has_cli and conf.exists() else ["himalaya o su configuración no están disponibles"]
    return _report(
        "mail", "💬 Messages",
        "ok" if not pending else "warn",
        {"himalaya": has_cli, "config": conf.exists()},
        pending,
        ["¿Sigues usando la cuenta de Gmail para todo?"],
    )


def _calendar_upcoming(days: int = 60) -> dict:
    """Próxima reunión y retos apuntados en el calendario."""
    out = {"next_meeting": None, "challenges": [], "error": None}
    try:
        import gcalendar
        from datetime import timedelta
        now = datetime.now().astimezone()
        events = gcalendar.list_events(now.isoformat(), (now + timedelta(days=days)).isoformat())
    except Exception as e:  # sin token o sin red
        out["error"] = str(e)
        return out
    for e in events:
        title = (e.get("title") or "").strip()
        low = title.lower()
        # Solo cuenta como reunión lo que EMPIEZA por "reunión"/"reunion":
        # un reto puede mencionarla en su título y no es la reunión.
        if low.startswith("reuni") or low.startswith("krk") and "reuni" in low[:14]:
            if out["next_meeting"] is None:
                out["next_meeting"] = {"title": title, "start": e.get("start")}
        elif low.startswith(("reto", "desafío", "desafio", "challenge")):
            out["challenges"].append({"title": title, "start": e.get("start"), "id": e.get("id")})
    return out


def agent_calendar() -> dict:
    token = EB / "gcalendar" / "token.json"
    pending = [] if token.exists() else ["Calendar no está autorizado"]
    up = _calendar_upcoming() if token.exists() else {"next_meeting": None, "challenges": [], "error": None}
    if up.get("error"):
        pending.append(f"Calendar no responde: {up['error']}")
    return _report(
        "calendar", "📅 Calendar",
        "ok" if token.exists() and not up.get("error") else ("warn" if token.exists() else "off"),
        {"token": token.exists(),
         "proxima_reunion": (up.get("next_meeting") or {}).get("start"),
         "retos_apuntados": len(up.get("challenges") or []) + len(_local_challenges())},
        pending,
        ["¿Qué retos quieres cerrar antes de la próxima reunión?"],
    )


def agent_server() -> dict:
    up = _port_open(8081)
    log = Path("/tmp/krk9-server.log")
    errors = 0
    if log.exists():
        try:
            text = log.read_text(errors="ignore")
            errors = text.count("ERROR") + text.count("Traceback")
        except Exception:
            pass
    pending = []
    if not up:
        pending.append("El servidor KRK-9 (8081) no responde")
    if errors > 20:
        pending.append(f"{errors} errores acumulados en el log")
    return _report(
        "server", "🧩 Servidor KRK-9",
        "ok" if up else "error",
        {"puerto_8081": up, "errores_log": errors},
        pending,
        ["¿Rotar el log del servidor?"],
    )


def agent_assistant() -> dict:
    # El store real tiene la forma {"version": 1, "users": {uid: {facts: [...]}}}
    state = _json(EB / "assistant_state.json", {})
    facts = []
    for uid, v in ((state or {}).get("users") or {}).items():
        if isinstance(v, dict):
            facts.extend(v.get("facts") or [])
    pending = [] if facts else ["La memoria del asistente está vacía: no recuerda nada entre sesiones"]
    return _report(
        "assistant", "🦜 Asistente",
        "ok" if facts else "warn",
        {"usuarios": len(state or {}), "hechos_memoria": len(facts)},
        pending,
        ["¿Qué debería recordar siempre el asistente?"],
    )


AGENTS = {
    "news": agent_news, "library": agent_library, "radio": agent_radio,
    "charts": agent_charts, "projects": agent_projects, "mail": agent_mail,
    "calendar": agent_calendar, "server": agent_server, "assistant": agent_assistant,
}


def sections() -> list[dict]:
    """Registro de secciones: id, nombre y si su agente está disponible."""
    return [
        {"id": k, "label": fn().get("label", k), "available": True}
        for k, fn in AGENTS.items()
    ]


def run_agent(section: str) -> dict:
    fn = AGENTS.get(section)
    if not fn:
        return _report(section, section, "error", {}, [f"Sección desconocida: {section}"])
    try:
        return fn()
    except Exception as e:  # un agente roto no debe tumbar la reunión
        return _report(section, section, "error", {}, [f"El agente falló: {e}"])


def meeting(sections_filter: list | None = None) -> dict:
    """Reúne los informes de todas las secciones y los resume."""
    ids = sections_filter or list(AGENTS.keys())
    reports = [run_agent(s) for s in ids]
    counts = {"ok": 0, "warn": 0, "error": 0, "off": 0}
    for r in reports:
        counts[r["health"]] = counts.get(r["health"], 0) + 1
    pending = [p for r in reports for p in r["pending"]]
    questions = [q for r in reports for q in r["questions"]]
    if counts["error"]:
        overall = "error"
    elif counts["warn"]:
        overall = "warn"
    else:
        overall = "ok"
    agenda = _calendar_upcoming()
    local = _local_challenges()
    # Los retos de KRK-9 y los del calendario se juntan sin duplicar.
    cal = agenda.get("challenges") or []
    def _key(t: str) -> str:
        t = (t or "").strip().lower()
        return t[5:].strip() if t.startswith("reto:") else t
    seen = {_key(c.get("title")) for c in local}
    merged = local + [c for c in cal if _key(c.get("title")) not in seen]
    return {
        "at": _now(), "health": overall, "counts": counts,
        "reports": reports, "pending": pending, "questions": questions,
        "agenda": {"next_meeting": agenda.get("next_meeting"),
                   "challenges": merged,
                   "error": agenda.get("error")},
    }


def _local_challenges() -> list[dict]:
    try:
        items = _json(EB / "krk9_challenges.json", [])
    except Exception:
        return []
    return [{"title": c.get("title"), "start": c.get("due"), "id": c.get("id"),
             "calendar_event_id": c.get("calendar_event_id"),
             "calendar_error": c.get("calendar_error")}
            for c in (items if isinstance(items, list) else [])]
