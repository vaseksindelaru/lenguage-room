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


def handle_slash_command(uid: str, message: str) -> Optional[Dict[str, Any]]:
    parsed = parse_slash_command(message)
    if parsed is None:
        return None
    cmd, arg = parsed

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
