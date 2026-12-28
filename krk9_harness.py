"""Harnés determinista de KRK-9: comandos '/' y spool JSONL para agentes vecinos.

- Lista blanca estricta: hermes | lila | ibbex
- Sin ejecución arbitraria de shell.
- Directorio ~/.english-bot/harness/ (permisos 700), archivos 600.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import assistant_store

HARNESS_DIR = Path.home() / ".english-bot" / "harness"
OUTBOX_DIR = HARNESS_DIR / "outbox"
INBOX_DIR = HARNESS_DIR / "inbox"
INBOX_FILE = INBOX_DIR / "krk9.jsonl"
AUDIT_FILE = HARNESS_DIR / "audit.jsonl"

ALLOWED_TARGETS = {"hermes", "lila", "ibbex"}

_DISPATCH_RE = re.compile(r"^@(hermes|lila|ibbex)\s+(.+)$", re.IGNORECASE | re.DOTALL)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def ensure_dirs() -> None:
    for d in (HARNESS_DIR, OUTBOX_DIR, INBOX_DIR):
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(str(d), 0o700)
        except OSError:
            pass


def _append_jsonl(path: Path, obj: Dict[str, Any]) -> None:
    ensure_dirs()
    line = json.dumps(obj, ensure_ascii=False) + "\n"
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(str(path), 0o600)
    except OSError:
        pass


def _read_jsonl(path: Path, limit: int = 30) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    try:
        lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        for ln in lines[-max(1, limit):]:
            try:
                out.append(json.loads(ln))
            except Exception:
                continue
    except Exception:
        return []
    return out


def parse_slash_command(message: str) -> Optional[Tuple[str, str]]:
    text = (message or "").strip()
    if not text.startswith("/"):
        return None
    parts = text[1:].split(None, 1)
    if not parts:
        return None
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    return cmd, arg


def parse_dispatch_mention(message: str) -> Optional[Tuple[str, str]]:
    text = (message or "").strip()
    m = _DISPATCH_RE.match(text)
    if not m:
        return None
    return m.group(1).lower(), m.group(2).strip()


def list_messages(limit: int = 30) -> Dict[str, Any]:
    inbox = _read_jsonl(INBOX_FILE, limit=limit)
    audit = _read_jsonl(AUDIT_FILE, limit=limit)
    pending_count = sum(1 for m in inbox if m.get("status", "unread") in ("unread", "queued", "pending"))
    return {
        "inbox": list(reversed(inbox)),
        "outbox_recent": list(reversed(audit)),
        "pending_count": pending_count,
        "allowed_targets": sorted(ALLOWED_TARGETS),
    }


def dispatch(
    uid: str,
    target: str,
    text: str,
    page: str = "",
    context_ref: str = "",
    confirmed: bool = False,
) -> Dict[str, Any]:
    tgt = str(target or "").strip().lower()
    if tgt not in ALLOWED_TARGETS:
        raise ValueError(f"Destino no permitido: '{tgt}'. Permitidos: {', '.join(sorted(ALLOWED_TARGETS))}")
    body = str(text or "").strip()
    if not body:
        raise ValueError("El texto del recado no puede estar vacío.")

    prefs = assistant_store.get_prefs(uid)
    now = datetime.now()
    envelope: Dict[str, Any] = {
        "id": f"msg_{now:%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:4]}",
        "ts": _now_iso(),
        "from": "krk9",
        "to": tgt,
        "kind": "task",
        "priority": "normal",
        "page": page or "/",
        "lang": prefs.get("native_lang", "es"),
        "require_ack": True,
        "status": "queued",
        "payload": {
            "text": body[:1200],
            "context_ref": context_ref or "",
            "attachments": [],
        },
        "result": None,
    }

    if not confirmed:
        return {
            "ok": False,
            "needs_confirmation": True,
            "preview": envelope,
        }

    outbox_path = OUTBOX_DIR / f"{tgt}.jsonl"
    _append_jsonl(outbox_path, envelope)
    _append_jsonl(AUDIT_FILE, {
        "id": envelope["id"],
        "ts": envelope["ts"],
        "to": tgt,
        "status": "queued",
        "page": envelope["page"],
        "text": envelope["payload"]["text"][:200],
        "outbox": str(outbox_path),
    })
    return {"ok": True, "message": envelope}


def _buscar_command(sr, arg: str) -> Dict[str, Any]:
    """`/buscar <palabra>`: busca en las lecciones, el curso y las dudas de la sala."""
    q = (arg or "").strip()
    if not q:
        return _cmd_resp("Uso: `/buscar <palabra>` · ejemplo: `/buscar cgAlpha`.")
    if not getattr(sr, "SEARCH_ENABLED", True):
        return _cmd_resp("La búsqueda está apagada (KRK9_SEARCH=0).")
    res = sr._search(q)
    if not res["total"]:
        return _cmd_resp(f"🔎 «{q}»: sin resultados.")
    lines = [f"🔎 «{q}»: {res['total']} resultados"]
    for g in res["groups"]:
        lines.append(f"  · {g['kind']}:")
        for it in g["items"]:
            head = it.get("title") or it.get("name") or it.get("subject") or "?"
            lines.append(f"    - {head}")
            for l in (it.get("matches") or [it.get("question") or ""])[:2]:
                if l:
                    lines.append(f"      {l}")
    return _cmd_resp("\n".join(lines))


def _hoy_command(sr) -> Dict[str, Any]:
    """`/hoy`: el acta del día - notas, tareas, dudas y lecciones de hoy."""
    if not getattr(sr, "TODAY_ENABLED", True):
        return _cmd_resp("El acta del día está apagada (KRK9_TODAY=0).")
    j = sr._today_digest()
    lines = [j["label"]]
    if j.get("avg") is not None:
        lines.append(f"  media de hoy: {j['avg']}/5 en {j['notes']} notas")
    return _cmd_resp("\n".join(lines))


def _marcapaginas_command(sr) -> Dict[str, Any]:
    """`/marcapaginas`: dónde te quedaste en el libro, en todas las salas."""
    if not getattr(sr, "BOOKMARKS_ENABLED", True):
        return _cmd_resp("Los marcapáginas están apagados (KRK9_BOOKMARKS=0).")
    bms = sr._bookmarks()
    if not bms:
        return _cmd_resp("🔖 no hay marcapáginas todavía "
                         "(en la sala: perfil · marcapáginas · guardar aquí)")
    names = {r["id"]: r.get("name") or r["id"] for r in sr._all_rooms()}
    lines = [f"🔖 marcapáginas ({len(bms)}):"]
    for b in bms[:12]:
        lines.append(f"• {names.get(b.get('room'), b.get('room'))} · {b.get('label') or b.get('sec') or '?'}"
                     + (f" · {b['note']}" if b.get("note") else "")
                     + f" ({(b.get('ts') or '')[:10]})")
    if len(bms) > 12:
        lines.append(f"  … y {len(bms) - 12} más")
    return _cmd_resp("\n".join(lines))


def _nota_command(sr, arg: str) -> Dict[str, Any]:
    """`/nota <materia> [tema…] <0-5>`: apunta una nota y mueve el nivel con las reglas del perfil."""
    parts = arg.split()
    if len(parts) < 2:
        return _cmd_resp("Uso: `/nota <materia> [tema] <0-5>` · ejemplo: `/nota english grammar 4`.")
    try:
        score = int(parts[-1])
    except ValueError:
        return _cmd_resp("La nota va al final y es un entero: `/nota english grammar 4`.")
    subject = parts[0].lower()
    topic = " ".join(parts[1:-1]).lower()
    with sr._profile_lock:
        data = sr._profile()
        try:
            entry = sr._score(data, {"subject": subject, "topic": topic, "score": score,
                                     "note": "nota desde el CLI"}, "krk9-cli")
        except ValueError as exc:
            return _cmd_resp(f"⚠ {exc}")
        sr._save_profile(data)
    node = (data["subjects"].get(subject) or {})
    if topic:
        node = (node.get("topics") or {}).get(topic) or node
    moved = {"sube": " ↑ subió", "baja": " ↓ bajó"}.get(entry.get("moved") or "", "")
    return _cmd_resp(f"{entry['subject']}{'/' + entry['topic'] if entry['topic'] else ''}: "
                     f"{score}/{entry['max']} → nivel {node.get('level', 'A1')}{moved}")


def handle_slash_command(uid: str, message: str) -> Optional[Dict[str, Any]]:
    parsed = parse_slash_command(message)
    if parsed is None:
        return None
    cmd, arg = parsed

    if cmd in ("idea", "ideas"):
        return _idea_command(uid, arg, listar=(cmd == "ideas" and not arg.strip()))

    if cmd in ("cli", "comandos", "help-full"):
        return _cmd_resp(_CLI_HELP)

    if cmd in ("ayuda", "help", "?"):
        reply = (
            "Comandos locales KRK-9 (0 tokens, siempre vivos):\n"
            "• /idioma <en|de|es|...> — cambia el idioma objetivo\n"
            "• /modo <eco|inmersion|correccion|silencio> — estilo de práctica\n"
            "• /lore <sobrio|crew|space_quest> — dosis de loro androide\n"
            "• /memoria — ver recuerdos  |  /memoria + <texto> — guardar hecho\n"
            "• /hermes <texto> — piensa con Hermes (web, skills, memoria; sin tocar código)\n"
            "• /dev <texto> — Hermes cambia el código, lo verifica y reinicia el servidor\n"
            "• /reunion — convocar la reunión de secciones y ver su estado real\n"
            "• /recados — ver cola del harnés (@hermes, @lila, @ibbex)\n"
            "• /repaso — lo que toca repasar hoy  |  /nivel [materia]  |  /dudas\n"
            "• /nota <materia> [tema] <0-5> — apuntar una nota y mover el nivel\n"
            "• /sesion — la sesión de hoy: qué estudiar ahora (repasos, errores, dudas, examen)\n"
            "• /buscar <palabra> — buscar en las lecciones, el curso y las dudas\n"
            "• /hoy — lo que ya pasó hoy  |  /marcapaginas — dónde te quedaste\n"
            "• MCP — herramientas externas conectadas a Hermes (`hermes mcp ls`); se usan por /hermes o @hermes\n"
            "• /estado — preferencias actuales y proveedores LLM\n"
            "• /limpiar — vaciar este hilo (no toca Discord)"
        )
        return _cmd_resp(reply)

    if cmd in ("idioma", "lang"):
        code = arg.lower().strip()
        if not code:
            prefs = assistant_store.get_prefs(uid)
            return _cmd_resp(f"Idioma objetivo actual: **{prefs['target_lang'].upper()}**. Uso: `/idioma de` o `/idioma en`.")
        if not (2 <= len(code) <= 5 and code.isalpha()):
            return _cmd_resp("Código de idioma inválido. Ejemplos: `en`, `de`, `fr`, `cs`.")
        prefs = assistant_store.update_prefs(uid, {"target_lang": code})
        return _cmd_resp(f"Cinta reconfigurada. Idioma objetivo: **{prefs['target_lang'].upper()}**.")

    if cmd in ("modo", "mode"):
        m = arg.lower().strip().replace("ó", "o")
        aliases = {"inmersión": "inmersion", "corrección": "correccion", "callado": "silencio", "quiet": "silencio"}
        m = aliases.get(m, m)
        if m not in assistant_store.VALID_MODES:
            return _cmd_resp("Modos disponibles: `eco`, `inmersion`, `correccion`, `silencio`.")
        prefs = assistant_store.update_prefs(uid, {"mode": m})
        return _cmd_resp(f"Modo activo: **{prefs['mode']}**.")

    if cmd == "lore":
        lv = arg.lower().strip()
        if lv not in assistant_store.VALID_LORE:
            return _cmd_resp("Niveles de lore: `sobrio`, `crew`, `space_quest`.")
        prefs = assistant_store.update_prefs(uid, {"lore_level": lv})
        return _cmd_resp(f"Dial de personalidad: **{prefs['lore_level']}**.")

    if cmd in ("memoria", "memory"):
        if arg.startswith("+"):
            note = arg[1:].strip()
            if not note:
                return _cmd_resp("Uso: `/memoria + <lo que quieres que recuerde>`.")
            facts = assistant_store.add_fact(uid, note)
            return _cmd_resp(f"Grabado en memoria ({len(facts)} hechos): «{note}»")
        mem = assistant_store.get_memory(uid)
        facts = mem["facts"]
        if not facts:
            return _cmd_resp("Memoria vacía por ahora. Guarda algo con `/memoria + Prefiero respuestas cortas en alemán`.")
        lines = [f"Memoria ({len(facts)} hechos):"]
        for f in facts[-10:]:
            lines.append(f"• {f['text']}")
        return _cmd_resp("\n".join(lines))

    if cmd in ("recados", "harness", "cola"):
        msgs = list_messages(limit=8)
        inbox = msgs["inbox"]
        outbox = msgs["outbox_recent"]
        lines = [f"Harnés KRK-9 · pendientes en bandeja: {msgs['pending_count']}"]
        if inbox:
            lines.append("Recibidos:")
            for m in inbox[:4]:
                lines.append(f"• [{m.get('from', '?')}] {str((m.get('payload') or {}).get('text') or m.get('text') or '')[:100]}")
        if outbox:
            lines.append("Últimos enviados:")
            for m in outbox[:4]:
                lines.append(f"• → @{m.get('to', '?')} ({m.get('status', '?')}): {str(m.get('text') or '')[:80]}")
        if not inbox and not outbox:
            lines.append("Sin recados todavía. Prueba `@hermes revisar noticias de hoy`.")
        return _cmd_resp("\n".join(lines))

    if cmd in ("reunion", "reunión", "meeting"):
        # El loro convoca la reunión de secciones con datos reales (sin LLM).
        try:
            import section_agents
            m = section_agents.meeting()
        except Exception as e:  # noqa: BLE001
            return _cmd_resp(f"⚠ No pude convocar la reunión: {e}")
        counts = m.get("counts") or {}
        lines = [f"Reunión convocada ({m.get('health', '?')}): "
                 f"{counts.get('ok', 0)} ok · {counts.get('warn', 0)} aviso · "
                 f"{counts.get('error', 0)} error · {counts.get('off', 0)} apagadas"]
        for r_ in m.get("reports") or []:
            h = r_.get("health", "?")
            line = f"• {r_.get('label', r_.get('section', '?'))}: {h}"
            pend = r_.get("pending") or []
            if pend:
                line += " — " + "; ".join(str(p) for p in pend[:3])
            lines.append(line)
        retos = m.get("challenges") or []
        if retos:
            lines.append(f"Tareas/retos abiertos: {len(retos)}")
            for c in retos[:5]:
                lines.append(f"  · {c.get('title', '?')} ({c.get('due', 'sin fecha')})")
        prox = m.get("next_meeting")
        if prox:
            lines.append(f"Próxima reunión (en agenda): {prox}")
        else:
            # Sin reunión apuntada: proponer una fecha (una semana después de la última reunión).
            from datetime import date, timedelta
            prop = (date.today() + timedelta(days=7)).isoformat()
            lines.append(f"Próxima reunión propuesta: {prop} (no hay ninguna en la agenda; "
                         f"dime «apunta la reunión el {prop}» y la pongo en el calendario)")
        return _cmd_resp("\n".join(lines))

    if cmd in ("repaso", "nivel", "dudas", "estudio", "nota", "sesion", "sesión", "buscar",
               "hoy", "marcapaginas", "marcapáginas"):
        # El loro mira (y con /nota apunta) la sala de estudio. Sin LLM.
        try:
            import study_routes as sr
        except Exception as e:  # noqa: BLE001
            return _cmd_resp(f"⚠ No pude leer la sala de estudio: {e}")
        if cmd == "nota":
            return _nota_command(sr, arg)
        if cmd == "buscar":
            return _buscar_command(sr, arg)
        if cmd == "hoy":
            return _hoy_command(sr)
        if cmd in ("marcapaginas", "marcapáginas"):
            return _marcapaginas_command(sr)
        if cmd in ("sesion", "sesión"):
            steps = sr._session_plan()
            lines = ["Sesión de hoy:"] + [f"{s.get('icon', '·')} {s.get('label', '')}" for s in steps]
            lines.append("Abrir: http://localhost:8081/studying-room")
            return _cmd_resp("\n".join(lines))
        if cmd in ("repaso", "estudio"):
            r = sr._repaso()
            lines = [f"Repaso de hoy ({r['count']}):"]
            for d in (r.get("due") or [])[:8]:
                lines.append(f"• {d.get('title', '?')} · {d.get('subject', '')} · {d.get('state', '')}"
                             f" (vence {d.get('next_review') or 'hoy'})")
            for t in (r.get("topics_without_lesson") or [])[:5]:
                lines.append(f"• {t['subject']}: {t['doubts']} dudas sin lección")
            if r["count"] == 0:
                lines.append("Nada vencido: al día.")
            lines.append("Abrir: http://localhost:8081/studying-room")
            return _cmd_resp("\n".join(lines))
        if cmd == "nivel":
            prof = sr._profile()
            subs = prof.get("subjects") or {}
            want = arg.strip().lower()
            if not subs:
                return _cmd_resp("Aún sin niveles: se crean con la primera nota de un examen.")
            if want:
                v = subs.get(want) or next((x for k, x in subs.items() if k.startswith(want)), None)
                if v is None:
                    return _cmd_resp(f"No hay materia «{want}». Hay: {', '.join(sorted(subs))}.")
                lines = [f"{want}: {v.get('level', 'A1')}"]
                for t, n in sorted((v.get("topics") or {}).items()):
                    lines.append(f"• {t}: {n.get('level', 'A1')} ({n.get('streak', 0)} buen(os) seguidos)")
                return _cmd_resp("\n".join(lines))
            return _cmd_resp("Niveles: " + " · ".join(
                f"{k} {v.get('level', 'A1')}" for k, v in sorted(subs.items())))
        # dudas
        ds = sr._doubts(50)
        pend = [d for d in ds if d.get("resolved") is False]
        lines = [f"Dudas: {len(ds)} en el diario · {len(pend)} sin resolver"]
        for d in pend[:5]:
            lines.append(f"• [{d.get('subject', '?')}] {str(d.get('question') or '')[:90]}")
        if not pend:
            lines.append("Todas resueltas.")
        return _cmd_resp("\n".join(lines))

    if cmd in ("estado", "status"):
        prefs = assistant_store.get_prefs(uid)
        try:
            from llm_client import LLM_CLIENTS
            chain = " → ".join(p["name"] for p in LLM_CLIENTS)
        except Exception:
            chain = "desconocida"
        msgs = list_messages(limit=5)
        return _cmd_resp(
            f"KRK-9 operativo.\n"
            f"• Idioma: {prefs['target_lang'].upper()} | Modo: {prefs['mode']} | Lore: {prefs['lore_level']}\n"
            f"• Recados pendientes: {msgs['pending_count']}\n"
            f"• Cadena LLM: {chain}"
        )

    if cmd in ("limpiar", "clear"):
        assistant_store.clear_history(uid)
        return _cmd_resp("Hilo local limpio. Tu sesión de Discord sigue intacta.")

    return _cmd_resp(f"Comando `/{cmd}` no reconocido. Escribe `/ayuda` para ver los disponibles.")


_CLI_HELP = (
    "CLI de KRK-9 (el loro) · comandos\n"
    "\n"
    "IDEAS\n"
    "  /idea <texto>            guardar una idea (te dice en qué proyecto la puso)\n"
    "  /idea proy <nombre>      guardar (o completar) la idea en ese proyecto\n"
    "  /idea cancelar           descartar la idea pendiente\n"
    "  /ideas [texto]           listar ideas (y su proyecto)\n"
    "\n"
    "REUNIÓN Y TAREAS\n"
    "  /reunion                 convocar la reunión de secciones (estado real)\n"
    "  apunta las tareas pendientes de la reunión para este miércoles\n"
    "  apunta la reunión el 2026-12-28 a las 10:00\n"
    "\n"
    "APRENDIZAJE\n"
    "  /idioma <en|de|es|...>    idioma objetivo\n"
    "  /modo <eco|inmersion|correccion|silencio>\n"
    "  /lore <sobrio|crew|space_quest>\n"
    "\n"
    "MEMORIA Y ESTADO\n"
    "  /memoria                 ver recuerdos\n"
    "  /memoria + <texto>       guardar un hecho duradero\n"
    "  /estado                  preferencias y cadena de modelos\n"
    "  /recados                 cola del harnés (@hermes, @lila, @ibbex)\n"
    "  /limpiar                 vaciar este hilo (no toca Discord)\n"
    "\n"
    "PUENTES\n"
    "  /hermes <texto>          pensar con Hermes (sin tocar código)\n"
    "  /dev <texto>             pedir un cambio de código (jaula, commit local, reversión)\n"
    "\n"
    "MCP (herramientas externas)\n"
    "  hermes mcp ls                                   ver servidores MCP conectados\n"
    "  hermes mcp add <nombre> --url <url>              conectar uno remoto (HTTP/OAuth)\n"
    "  hermes mcp add <nombre> --command <cmd> --args <args...>   uno local (stdio)\n"
    "  hermes mcp test <nombre>                         probar la conexión\n"
    "  hermes mcp login <nombre>                        autenticar (OAuth)\n"
    "  Los MCP conectados dan SUS herramientas a la sesión de Hermes: en KRK-9 se\n"
    "  usan por el puente /hermes o con @hermes (no hay cola propia de MCP).\n"
)


def _project_candidates(text: str, projects: list[dict]) -> list[dict]:
    """Proyectos cuyo nombre aparece en el texto (sin acentos/mayúsculas). Nunca inventa."""
    import unicodedata
    def norm(s: str) -> str:
        s = unicodedata.normalize("NFKD", (s or "").lower())
        return "".join(c for c in s if not unicodedata.combining(c))
    t = norm(text)
    out = []
    for p in projects:
        name = norm(p.get("name") or "")
        if name and name in t:
            out.append(p)
    return out


def _idea_command(uid: str, arg: str, listar: bool = False) -> Dict[str, Any]:
    """Guarda ideas en Ideas (ideas_store) sin adivinar el proyecto.

    - Si el proyecto está claro (uno solo en el texto, o /idea proy <nombre>), guarda.
    - Si no está seguro (0 o varios), PREGUNTA y deja la idea pendiente.
    - Nunca crea el proyecto: usa solo los que existen.
    """
    import json as _json
    from pathlib import Path as _Path
    import ideas_store

    drafts_path = _Path.home() / ".english-bot" / "krk9_idea_drafts.json"
    try:
        drafts = _json.loads(drafts_path.read_text(encoding="utf-8")) if drafts_path.exists() else {}
    except Exception:
        drafts = {}
    pending = drafts.get(uid) or {}

    arg = (arg or "").strip()
    data = ideas_store.list_data()
    projects = data.get("projects") or []
    if listar:
        lines = ["Ideas guardadas:"]
        for i in data.get("ideas") or []:
            proj = next((p.get("name") for p in projects if p["id"] == i.get("project_id")), i.get("project_id"))
            lines.append(f"• {i['id']} [{proj}] «{i.get('title')}»: {(i.get('text') or '')[:90]}")
        return _cmd_resp("\n".join(lines) if len(lines) > 1 else "No hay ideas guardadas aún.")
    if not arg:
        if pending:
            return _cmd_resp(f"Idea pendiente: «{pending['text'][:120]}»\nDime el proyecto: /idea proy <nombre> (o /idea cancelar).")
        return _cmd_resp("Uso: /idea <texto de la idea>  ·  /ideas para ver lo guardado  ·  /cli para todos los comandos.")

    if arg.lower() in ("cancelar", "cancel"):
        drafts.pop(uid, None)
        drafts_path.parent.mkdir(parents=True, exist_ok=True)
        drafts_path.write_text(_json.dumps(drafts, ensure_ascii=False), encoding="utf-8")
        return _cmd_resp("Idea pendiente descartada.")

    # Mover una idea ya guardada a otro proyecto (no se hace sin pedirlo).
    mm = re.match(r"^mover\s+(ID-\d+)\s+(.+)$", arg, re.IGNORECASE)
    if mm:
        idea_id, want = mm.group(1).upper(), mm.group(2).strip()
        chosen = next((p for p in projects if p["id"] == want or (p.get("name") or "").lower() == want.lower()), None) \
            or (lambda c: c[0] if len(c) == 1 else None)(_project_candidates(want, projects))
        if not chosen:
            return _cmd_resp(f"No encuentro un proyecto «{want}» único. No he movido {idea_id}.")
        upd = ideas_store.update_idea(idea_id, {"project_id": chosen["id"]})
        if not upd:
            return _cmd_resp(f"No existe la idea {idea_id}.")
        return _cmd_resp(f"{idea_id} movida a {chosen['name']}.")

    # Listar ideas.
    if arg == "" and cmd in ("ideas",):
        lines = ["Ideas guardadas:"]
        for i in data.get("ideas") or []:
            proj = next((p.get("name") for p in projects if p["id"] == i.get("project_id")), i.get("project_id"))
            lines.append(f"• {i['id']} [{proj}] «{i.get('title')}»: {(i.get('text') or '')[:90]}")
        return _cmd_resp("\n".join(lines) if len(lines) > 1 else "No hay ideas guardadas aún.")

    m = re.match(r"^proy(?:ecto)?\s+(.+)$", arg, re.IGNORECASE)
    if m:
        want, text = m.group(1).strip(), pending.get("text", "")
        if not text:
            return _cmd_resp("No hay idea pendiente. Escribe primero: /idea <texto de la idea>.")
        chosen = None
        for p in projects:
            if p["id"] == want or (p.get("name") or "").lower() == want.lower():
                chosen = p
        if not chosen:
            cands = _project_candidates(want, projects)
            if len(cands) == 1:
                chosen = cands[0]
        if not chosen:
            names = ", ".join(p.get("name", p["id"]) for p in projects)
            return _cmd_resp(f"No encuentro el proyecto «{want}». Existen: {names}.\nSigue pendiente: «{text[:100]}».")
        idea = ideas_store.create_idea({"title": pending.get("title") or "", "text": text, "project_id": chosen["id"]})
        drafts.pop(uid, None)
        drafts_path.write_text(_json.dumps(drafts, ensure_ascii=False), encoding="utf-8")
        return _cmd_resp(f"Idea guardada como {idea['id']}: «{idea['title']}» → proyecto {chosen['name']}.")

    # Texto nuevo de idea.
    title = ""
    mt = re.match(r"^\[([^\]]+)\]\s*(.+)$", arg)
    if mt:
        title, arg = mt.group(1).strip(), mt.group(2).strip()
    cands = _project_candidates(arg, projects)
    if len(cands) == 1:
        idea = ideas_store.create_idea({"title": title, "text": arg, "project_id": cands[0]["id"]})
        return _cmd_resp(f"Idea guardada como {idea['id']}: «{idea['title']}» → proyecto {cands[0]['name']}.\n"
                         f"Si el proyecto no es ese: /idea mover {idea['id']} <proyecto> (no hago cambios sin tu palabra).")
    drafts[uid] = {"text": arg, "title": title}
    drafts_path.parent.mkdir(parents=True, exist_ok=True)
    drafts_path.write_text(_json.dumps(drafts, ensure_ascii=False), encoding="utf-8")
    if not cands:
        names = " · ".join(f"{p.get('name')} ({p['id']})" for p in projects)
        return _cmd_resp(f"Antes de guardarla necesito saber el proyecto: no reconozco ninguno en el texto.\n"
                         f"Proyectos: {names}\nResponde: /idea proy <nombre>  ·  o /idea cancelar.")
    names = " · ".join(f"{p.get('name')} ({p['id']})" for p in cands)
    return _cmd_resp(f"Puede ir a varios proyectos: {names}.\n¿En cuál la guardo? /idea proy <nombre>  ·  /idea cancelar.")


def _cmd_resp(reply: str) -> Dict[str, Any]:
    return {
        "ok": True,
        "reply": reply,
        "provider": "local",
        "model": None,
        "latency_ms": 0,
        "kind": "command",
        "correction": None,
        "suggested_words": [],
        "needs_confirmation": False,
        "preview": None,
    }
