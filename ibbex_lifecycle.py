"""Ciclo de vida de subproyectos (pistas/casos) IBBEX dentro de KRK-9.

Gestiona estado, disparadores (precio, noticia, fecha, manual), correlaciones,
plan de acción, veredicto epistémico (Art. 1.2), anulación motivada (K6.4),
historial, cola de avisos y exportación a ~/artur-projects/ibbex/docs/cases/.

Reglas respetadas:
- Solo stdlib + módulos existentes de KRK-9 (cero dependencias nuevas).
- El veredicto es un documento, nunca una orden (gates G0-G6 siguen vigentes).
- Nunca accede a portfolio.yaml ni ejecuta operaciones reales.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import shlex
import subprocess
import threading
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import ideas_store

logger = logging.getLogger("ibbex_lifecycle")

STATUSES = ("abierta", "en_reunion", "con_plan", "seguimiento", "cerrada")
TRIGGER_KINDS = ("precio", "noticia", "fecha", "manual")
TRIGGER_STATUSES = ("pendiente", "disparado", "descartado", "pendiente_revision")
PRICE_OPS = ("<", "<=", ">", ">=", "==", "!=")
BUBBLE_VALUES = ("si", "no", "indeterminado")
AXIS_TYPES = ("HECHO", "ESTIMACIÓN", "OPINIÓN", "ESPECULACIÓN")
AXIS_STATES = ("VERIFICADO", "NO VERIFICADO", "A ACTUALIZAR", "N/A")

_AXIS_TYPE_MAP = {
    "HECHO": "HECHO",
    "ESTIMACION": "ESTIMACIÓN",
    "ESTIMACIÓN": "ESTIMACIÓN",
    "OPINION": "OPINIÓN",
    "OPINIÓN": "OPINIÓN",
    "ESPECULACION": "ESPECULACIÓN",
    "ESPECULACIÓN": "ESPECULACIÓN",
}
_AXIS_STATE_MAP = {
    "VERIFICADO": "VERIFICADO",
    "NO VERIFICADO": "NO VERIFICADO",
    "NO_VERIFICADO": "NO VERIFICADO",
    "A ACTUALIZAR": "A ACTUALIZAR",
    "A_ACTUALIZAR": "A ACTUALIZAR",
    "N/A": "N/A",
    "NA": "N/A",
}

NOTICES_PATH = Path.home() / ".english-bot" / "ibbex_notices.jsonl"
WATCH_STATUS_PATH = Path.home() / ".english-bot" / "ibbex_watch_status.json"
IBBEX_CASES_DIR = Path(os.environ.get("IBBEX_REPO", Path.home() / "artur-projects" / "ibbex")) / "docs" / "cases"

TELEGRAM_SSH_HOST = os.environ.get("IBBEX_TELEGRAM_SSH_HOST", "vaclav@192.168.0.164")
TELEGRAM_HERMES_BIN = os.environ.get("IBBEX_TELEGRAM_HERMES_BIN", "/home/vaclav/.local/bin/hermes")
TELEGRAM_HERMES_PROFILE = os.environ.get("IBBEX_TELEGRAM_HERMES_PROFILE", "ofertas2")

_notice_lock = threading.RLock()
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,19}$")


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _find_project_and_sub(data: Dict[str, Any], project_id: str, sub_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    project = ideas_store._project_or_raise(data, project_id)
    sub = next((s for s in project.get("subprojects", []) if s.get("id") == sub_id), None)
    if not sub:
        raise KeyError(f"Subproject {sub_id} not found")
    ideas_store._ensure_subproject_lifecycle(sub)
    return project, sub


def _normalize_bubble(raw: Any) -> str:
    val = str(raw or "").strip().lower().replace("í", "i")
    if val not in BUBBLE_VALUES:
        raise ValueError(f"bubble debe ser uno de: {', '.join(BUBBLE_VALUES)}")
    return val


def _normalize_axes(axis_type: Any, axis_state: Any) -> Tuple[str, str]:
    """Valida los dos ejes epistémicos según Art. 1.2 de la constitución IBBEX."""
    t_raw = str(axis_type or "").strip().upper()
    s_raw = str(axis_state or "").strip().upper()
    canon_t = _AXIS_TYPE_MAP.get(t_raw)
    canon_s = _AXIS_STATE_MAP.get(s_raw)
    if not canon_t:
        raise ValueError(f"axis_type inválido; usa uno de: {', '.join(AXIS_TYPES)}")
    if not canon_s:
        raise ValueError(f"axis_state inválido; usa uno de: {', '.join(AXIS_STATES)}")
    if canon_t == "HECHO" and canon_s == "N/A":
        raise ValueError("Art. 1.2: HECHO requiere VERIFICADO, NO VERIFICADO o A ACTUALIZAR (no N/A)")
    if canon_t != "HECHO" and canon_s != "N/A":
        raise ValueError(f"Art. 1.2: {canon_t} requiere axis_state='N/A'")
    return canon_t, canon_s


def _compare_price(actual: float, op: str, target: float) -> bool:
    if op == "<":
        return actual < target
    if op == "<=":
        return actual <= target
    if op == ">":
        return actual > target
    if op == ">=":
        return actual >= target
    if op == "==":
        return math.isclose(actual, target, rel_tol=1e-6, abs_tol=1e-6)
    if op == "!=":
        return not math.isclose(actual, target, rel_tol=1e-6, abs_tol=1e-6)
    raise ValueError(f"Operador no soportado: {op}")


# ─── Configuración de avisos y cola persistente ───────────────────────────────

def get_notify_config(user_id: str = "legacy_vaclav") -> Dict[str, Any]:
    """Lee briefing_interests.ibbex_notify desde state_manager (sin romper si falta)."""
    defaults = {
        "enabled": True,
        "on_advance": True,
        "on_correlation": True,
        "channel": "telegram",
        "in_briefing": True,
    }
    try:
        from state_manager import get_news_config, load_state
        cfg = get_news_config(load_state(), user_id)
        raw = (cfg.get("briefing_interests") or {}).get("ibbex_notify") or {}
        if isinstance(raw, dict):
            defaults.update({k: raw[k] for k in defaults if k in raw})
            if raw.get("chat_id"):
                defaults["chat_id"] = str(raw["chat_id"]).strip()
    except Exception as exc:
        logger.warning("No se pudo leer ibbex_notify: %s", exc)
    defaults["channel"] = str(defaults.get("channel") or "none").strip().lower()
    if defaults["channel"] not in {"telegram", "email", "none"}:
        defaults["channel"] = "none"
    return defaults


def _append_notice(notice: Dict[str, Any]) -> Dict[str, Any]:
    with _notice_lock:
        NOTICES_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(NOTICES_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(notice, ensure_ascii=False) + "\n")
    return notice


def list_notices(limit: int = 50) -> List[Dict[str, Any]]:
    """Devuelve los avisos más recientes de la cola JSONL."""
    with _notice_lock:
        if not NOTICES_PATH.exists():
            return []
        lines = NOTICES_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    out: List[Dict[str, Any]] = []
    for line in lines[-max(1, min(limit, 500)):]:
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(out))


def _format_notice_text(notice: Dict[str, Any]) -> str:
    return (
        f"[IBBEX/{notice.get('event', 'aviso')}] "
        f"{notice.get('project_id', 'ib')}/{notice.get('sub_id', '?')}: "
        f"{notice.get('message', '')}"
    )


def _deliver_telegram(text: str, chat_id: str) -> Tuple[str, str]:
    """Envía por SSH usando el patrón hermes -p ofertas2 send -t telegram:<chat_id>."""
    if not chat_id:
        return "queued_no_target", "Falta IBBEX_TELEGRAM_CHAT_ID (o ibbex_notify.chat_id); aviso queda en cola"
    remote_cmd = (
        f"{shlex.quote(TELEGRAM_HERMES_BIN)} -p {shlex.quote(TELEGRAM_HERMES_PROFILE)} "
        f"send -t {shlex.quote('telegram:' + chat_id)} {shlex.quote(text)}"
    )
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", TELEGRAM_SSH_HOST, remote_cmd],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except Exception as exc:
        return "queued_error", f"SSH/hermes no disponible: {exc}"
    if proc.returncode == 0:
        return "sent", f"Entregado vía {TELEGRAM_SSH_HOST}"
    detail = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()[:240]
    return "queued_error", f"Envío Telegram falló ({detail}); aviso queda en cola"


def emit_notice(
    event: str,
    *,
    project_id: str,
    sub_id: str,
    message: str,
    dry_run: bool = True,
    force: bool = False,
    meta: Optional[Dict[str, Any]] = None,
    user_id: str = "legacy_vaclav",
) -> Optional[Dict[str, Any]]:
    """Encola un aviso y (solo si dry_run=False) intenta entregarlo según ibbex_notify."""
    cfg = get_notify_config(user_id=user_id)
    if not force:
        if not cfg.get("enabled", True):
            return None
        if event in {"status_change", "plan_saved", "verdict_signed", "verdict_override", "trigger_fired"} and not cfg.get("on_advance", True):
            return None
        if event == "correlation_added" and not cfg.get("on_correlation", True):
            return None

    channel = cfg.get("channel", "none")
    notice: Dict[str, Any] = {
        "id": f"ntc-{uuid.uuid4().hex[:10]}",
        "at": _now_iso(),
        "event": event,
        "project_id": project_id,
        "sub_id": sub_id,
        "message": str(message).strip()[:500],
        "channel": channel,
        "dry_run": bool(dry_run),
        "in_briefing": bool(cfg.get("in_briefing", True)),
        "delivery_status": "pending",
        "delivery_detail": "",
        "meta": meta or {},
    }

    text = _format_notice_text(notice)
    chat_id = (os.environ.get("IBBEX_TELEGRAM_CHAT_ID") or cfg.get("chat_id") or "").strip()

    if dry_run:
        notice["delivery_status"] = "dry_run"
        if channel == "telegram":
            target_label = f"telegram:{chat_id}" if chat_id else "telegram:<sin_chat_id>"
            notice["delivery_detail"] = (
                f"dry_run: ssh {TELEGRAM_SSH_HOST} {TELEGRAM_HERMES_BIN} -p {TELEGRAM_HERMES_PROFILE} "
                f"send -t {target_label} ..."
            )
        else:
            notice["delivery_detail"] = f"dry_run: canal={channel}"
    elif channel == "none":
        notice["delivery_status"] = "skipped_channel_none"
        notice["delivery_detail"] = "ibbex_notify.channel=none"
    elif channel == "telegram":
        status, detail = _deliver_telegram(text, chat_id)
        notice["delivery_status"] = status
        notice["delivery_detail"] = detail
    elif channel == "email":
        notice["delivery_status"] = "queued_unconfigured"
        notice["delivery_detail"] = "Canal email sin SMTP configurado; aviso queda en cola"

    return _append_notice(notice)


def format_notices_markdown(limit: int = 10, user_id: str = "legacy_vaclav") -> str:
    """Devuelve bloque Markdown de avisos IBBEX si in_briefing está activo."""
    cfg = get_notify_config(user_id=user_id)
    if not cfg.get("in_briefing", True):
        return ""
    notices = [n for n in list_notices(limit=limit * 2) if n.get("in_briefing", True)][:limit]
    if not notices:
        return ""
    lines = ["## 🔔 Avisos de casos IBBEX", ""]
    for n in notices:
        tag = "dry-run" if n.get("dry_run") else n.get("delivery_status", "cola")
        lines.append(
            f"- `{n.get('at', '')}` · **{n.get('sub_id', '?')}** ({n.get('event', '')}, {tag}): "
            f"{n.get('message', '')}"
        )
    return "\n".join(lines) + "\n"


# ─── Operaciones del ciclo de vida ────────────────────────────────────────────

def get_lifecycle(project_id: str, sub_id: str) -> Dict[str, Any]:
    """Devuelve el estado completo del ciclo de vida de un subproyecto."""
    data = ideas_store.load_store()
    project, sub = _find_project_and_sub(data, project_id, sub_id)
    other_cases = [
        {"id": s.get("id"), "name": s.get("name"), "status": s.get("status", "abierta")}
        for s in project.get("subprojects", [])
        if s.get("id") != sub_id
    ]
    sources_meta = [
        {"id": s.get("id"), "name": s.get("name"), "type": s.get("type"), "created_at": s.get("created_at")}
        for s in sub.get("sources", [])
    ]
    project_sources_meta = [
        {"id": s.get("id"), "name": s.get("name"), "type": s.get("type"), "scope": "project"}
        for s in project.get("sources", [])
    ]
    return {
        "project_id": project_id,
        "sub_id": sub_id,
        "name": sub.get("name"),
        "description": sub.get("description", ""),
        "status": sub["status"],
        "statuses": list(STATUSES),
        "triggers": sub["triggers"],
        "correlations": sub["correlations"],
        "plan": sub["plan"],
        "verdict": sub["verdict"],
        "meeting": sub["meeting"],
        "post_mortem": sub.get("post_mortem"),
        "history": list(reversed(sub["history"])),
        "sources": sources_meta,
        "project_sources": project_sources_meta,
        "other_cases": other_cases,
        "counts": {
            "sources": len(sources_meta),
            "triggers": len(sub["triggers"]),
            "triggers_pending": sum(1 for t in sub["triggers"] if t.get("status") in {"pendiente", "pendiente_revision"}),
            "triggers_fired": sum(1 for t in sub["triggers"] if t.get("status") == "disparado"),
            "correlations": len(sub["correlations"]),
            "plan_steps": len(sub["plan"].get("steps") or []),
            "plan_done": sum(1 for s in (sub["plan"].get("steps") or []) if s.get("done")),
        },
        "document_only": True,
        "gates_notice": "Los gates G0-G6 siguen vigentes. El veredicto es un documento, no una orden.",
    }


def set_status(
    project_id: str,
    sub_id: str,
    status: Any,
    *,
    note: str = "",
    by: str = "operator",
    post_mortem: Optional[Dict[str, Any]] = None,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Cambia el estado del caso y actualiza marcas temporales de reunión / post-mortem."""
    new_status = str(status or "").strip().lower()
    if new_status not in STATUSES:
        raise ValueError(f"status inválido; usa uno de: {', '.join(STATUSES)}")

    now = _now_iso()
    with ideas_store._store_lock:
        data = ideas_store.load_store()
        _, sub = _find_project_and_sub(data, project_id, sub_id)
        old_status = sub["status"]
        sub["status"] = new_status
        if new_status == "en_reunion" and not sub["meeting"].get("started_at"):
            sub["meeting"]["started_at"] = now
        elif old_status == "en_reunion" and new_status in {"con_plan", "seguimiento", "cerrada"}:
            sub["meeting"]["closed_at"] = now
        if isinstance(post_mortem, dict) and any(str(v or "").strip() for v in post_mortem.values()):
            sub["post_mortem"] = {
                "outcome": str(post_mortem.get("outcome") or "").strip()[:2000],
                "lessons": str(post_mortem.get("lessons") or "").strip()[:2000],
                "adversarial_note": str(post_mortem.get("adversarial_note") or "").strip()[:2000],
                "closed_at": now,
            }
        msg = f"Estado: {old_status} → {new_status}"
        if note.strip():
            msg += f" ({note.strip()[:200]})"
        ideas_store.append_subproject_history(sub, msg, by=by, at=now)
        ideas_store._save_unlocked(data)

    notice = None
    if old_status != new_status:
        notice = emit_notice(
            "status_change",
            project_id=project_id,
            sub_id=sub_id,
            message=msg,
            dry_run=dry_run,
            meta={"from": old_status, "to": new_status},
        )
    return {"lifecycle": get_lifecycle(project_id, sub_id), "notice": notice}


def add_trigger(project_id: str, sub_id: str, payload: Dict[str, Any], *, by: str = "operator") -> Dict[str, Any]:
    """Añade un disparador validado (precio, noticia, fecha o manual)."""
    text = str(payload.get("text") or "").strip()[:400]
    kind = str(payload.get("kind") or "").strip().lower()
    if not text:
        raise ValueError("El texto del disparador es obligatorio")
    if kind not in TRIGGER_KINDS:
        raise ValueError(f"kind inválido; usa uno de: {', '.join(TRIGGER_KINDS)}")

    symbol = ""
    op = ""
    value: Optional[float] = None
    due = ""

    if kind == "precio":
        symbol = str(payload.get("symbol") or "").strip().upper()
        if not symbol or not _SYMBOL_RE.match(symbol):
            raise ValueError("Para kind=precio, indica un symbol válido (ej: IBM)")
        op = str(payload.get("op") or "").strip()
        if op not in PRICE_OPS:
            raise ValueError(f"op inválido; usa uno de: {', '.join(PRICE_OPS)}")
        try:
            value = float(payload.get("value"))
        except (TypeError, ValueError):
            raise ValueError("Para kind=precio, value debe ser numérico")
        if not math.isfinite(value):
            raise ValueError("value debe ser un número finito")
    elif kind == "fecha":
        due = str(payload.get("due") or "").strip()
        if not _ISO_DATE_RE.match(due):
            raise ValueError("Para kind=fecha, due debe tener formato YYYY-MM-DD")
        try:
            date.fromisoformat(due)
        except ValueError as exc:
            raise ValueError(f"Fecha due inválida: {due}") from exc
    else:
        if payload.get("symbol"):
            symbol = str(payload.get("symbol")).strip().upper()
        if payload.get("due"):
            due = str(payload.get("due")).strip()

    now = _now_iso()
    trigger = {
        "id": f"trg-{uuid.uuid4().hex[:8]}",
        "text": text,
        "kind": kind,
        "symbol": symbol,
        "op": op,
        "value": value,
        "due": due,
        "status": "pendiente",
        "fired_at": None,
        "note": str(payload.get("note") or "").strip()[:400],
        "created_at": now,
        "last_checked_at": None,
        "last_value": None,
        "last_error": None,
    }
    with ideas_store._store_lock:
        data = ideas_store.load_store()
        _, sub = _find_project_and_sub(data, project_id, sub_id)
        sub["triggers"].append(trigger)
        ideas_store.append_subproject_history(sub, f"Disparador añadido ({kind}): {text}", by=by, at=now)
        ideas_store._save_unlocked(data)
    return {"trigger": trigger, "lifecycle": get_lifecycle(project_id, sub_id)}


def update_trigger(
    project_id: str,
    sub_id: str,
    trigger_id: str,
    payload: Dict[str, Any],
    *,
    by: str = "operator",
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Actualiza estado o nota de un disparador; si pasa a disparado, genera aviso."""
    now = _now_iso()
    fired_now = False
    with ideas_store._store_lock:
        data = ideas_store.load_store()
        _, sub = _find_project_and_sub(data, project_id, sub_id)
        trg = next((t for t in sub["triggers"] if t.get("id") == trigger_id), None)
        if not trg:
            raise KeyError(f"Trigger {trigger_id} not found")
        old_status = trg.get("status")
        if "status" in payload and payload["status"] is not None:
            new_st = str(payload["status"]).strip().lower()
            if new_st not in TRIGGER_STATUSES:
                raise ValueError(f"status inválido; usa uno de: {', '.join(TRIGGER_STATUSES)}")
            trg["status"] = new_st
            if new_st == "disparado" and old_status != "disparado":
                trg["fired_at"] = now
                fired_now = True
            elif new_st == "pendiente":
                trg["fired_at"] = None
        if "note" in payload and payload["note"] is not None:
            trg["note"] = str(payload["note"]).strip()[:400]
        if "text" in payload and payload["text"] is not None:
            val = str(payload["text"]).strip()[:400]
            if not val:
                raise ValueError("El texto del disparador no puede quedar vacío")
            trg["text"] = val
        ideas_store.append_subproject_history(
            sub,
            f"Disparador {trigger_id}: {old_status} → {trg['status']} ({trg['text'][:80]})",
            by=by,
            at=now,
        )
        ideas_store._save_unlocked(data)
        trg_copy = dict(trg)

    notice = None
    if fired_now:
        notice = emit_notice(
            "trigger_fired",
            project_id=project_id,
            sub_id=sub_id,
            message=f"Disparador activado ({trg_copy.get('kind')}): {trg_copy.get('text')}",
            dry_run=dry_run,
            meta={"trigger_id": trigger_id, "kind": trg_copy.get("kind")},
        )
    return {"trigger": trg_copy, "notice": notice, "lifecycle": get_lifecycle(project_id, sub_id)}


def delete_trigger(project_id: str, sub_id: str, trigger_id: str, *, by: str = "operator") -> bool:
    with ideas_store._store_lock:
        data = ideas_store.load_store()
        _, sub = _find_project_and_sub(data, project_id, sub_id)
        removed = next((t for t in sub["triggers"] if t.get("id") == trigger_id), None)
        if not removed:
            return False
        sub["triggers"] = [t for t in sub["triggers"] if t.get("id") != trigger_id]
        ideas_store.append_subproject_history(
            sub, f"Disparador eliminado: {removed.get('text', trigger_id)}", by=by
        )
        ideas_store._save_unlocked(data)
        return True


def add_correlation(
    project_id: str,
    sub_id: str,
    with_case: str,
    note: str,
    *,
    source_ids: Optional[List[str]] = None,
    by: str = "operator",
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Enlaza una correlación con otro caso del mismo proyecto (evidencia trazable)."""
    target_id = str(with_case or "").strip()
    clean_note = str(note or "").strip()[:1000]
    if not target_id:
        raise ValueError("with_case es obligatorio")
    if target_id == sub_id:
        raise ValueError("Un caso no puede correlacionarse consigo mismo")
    if not clean_note:
        raise ValueError("La nota de correlación es obligatoria")

    now = _now_iso()
    with ideas_store._store_lock:
        data = ideas_store.load_store()
        project, sub = _find_project_and_sub(data, project_id, sub_id)
        other = next((s for s in project.get("subprojects", []) if s.get("id") == target_id), None)
        if not other:
            raise ValueError(f"El caso correlacionado '{target_id}' no existe en el proyecto '{project_id}'")
        valid_sources = {s.get("id") for s in sub.get("sources", [])}
        valid_sources.update(s.get("id") for s in other.get("sources", []))
        valid_sources.update(s.get("id") for s in project.get("sources", []))
        clean_sources = list(dict.fromkeys(str(x).strip() for x in (source_ids or []) if str(x).strip()))
        invalid = [x for x in clean_sources if x not in valid_sources]
        if invalid:
            raise ValueError(f"Fuentes no enlazadas al caso/proyecto: {', '.join(invalid)}")
        corr = {
            "id": f"cor-{uuid.uuid4().hex[:8]}",
            "with_case": target_id,
            "note": clean_note,
            "sources": clean_sources,
            "created_at": now,
        }
        sub["correlations"].append(corr)
        ideas_store.append_subproject_history(
            sub, f"Correlación añadida con {target_id}: {clean_note[:120]}", by=by, at=now
        )
        ideas_store._save_unlocked(data)

    notice = emit_notice(
        "correlation_added",
        project_id=project_id,
        sub_id=sub_id,
        message=f"Correlación con {target_id}: {clean_note[:160]}",
        dry_run=dry_run,
        meta={"correlation_id": corr["id"], "with_case": target_id},
    )
    return {"correlation": corr, "notice": notice, "lifecycle": get_lifecycle(project_id, sub_id)}


def delete_correlation(project_id: str, sub_id: str, corr_id: str, *, by: str = "operator") -> bool:
    with ideas_store._store_lock:
        data = ideas_store.load_store()
        _, sub = _find_project_and_sub(data, project_id, sub_id)
        removed = next((c for c in sub["correlations"] if c.get("id") == corr_id), None)
        if not removed:
            return False
        sub["correlations"] = [c for c in sub["correlations"] if c.get("id") != corr_id]
        ideas_store.append_subproject_history(
            sub, f"Correlación eliminada ({removed.get('with_case', corr_id)})", by=by
        )
        ideas_store._save_unlocked(data)
        return True


def save_plan(
    project_id: str,
    sub_id: str,
    steps: Any,
    *,
    by: str = "operator",
    auto_status: bool = True,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Guarda el plan numerado con responsables y criterio de hecho."""
    if not isinstance(steps, list):
        raise ValueError("steps debe ser una lista")
    norm_steps: List[Dict[str, Any]] = []
    for idx, raw in enumerate(steps, 1):
        if not isinstance(raw, dict):
            raise ValueError(f"El paso {idx} debe ser un objeto")
        text = str(raw.get("text") or "").strip()[:500]
        if not text:
            raise ValueError(f"El paso {idx} requiere un texto no vacío")
        norm_steps.append({
            "n": idx,
            "text": text,
            "owner": str(raw.get("owner") or "").strip()[:80],
            "done_criteria": str(raw.get("done_criteria") or "").strip()[:300],
            "done": bool(raw.get("done", False)),
        })

    now = _now_iso()
    advanced = False
    with ideas_store._store_lock:
        data = ideas_store.load_store()
        _, sub = _find_project_and_sub(data, project_id, sub_id)
        created_at = sub["plan"].get("created_at") or now
        sub["plan"] = {"steps": norm_steps, "created_at": created_at, "updated_at": now}
        if auto_status and norm_steps and sub["status"] in {"abierta", "en_reunion"}:
            if sub["status"] == "en_reunion":
                sub["meeting"]["closed_at"] = now
            sub["status"] = "con_plan"
            advanced = True
        ideas_store.append_subproject_history(
            sub, f"Plan guardado ({len(norm_steps)} pasos){' · estado → con_plan' if advanced else ''}", by=by, at=now
        )
        ideas_store._save_unlocked(data)

    notice = None
    if advanced:
        notice = emit_notice(
            "plan_saved",
            project_id=project_id,
            sub_id=sub_id,
            message=f"Plan consensuado ({len(norm_steps)} pasos). Estado → con_plan.",
            dry_run=dry_run,
        )
    return {"plan": sub["plan"], "notice": notice, "lifecycle": get_lifecycle(project_id, sub_id)}


def sign_verdict(
    project_id: str,
    sub_id: str,
    payload: Dict[str, Any],
    *,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Firma el veredicto BURBUJA (K2.3, Art. 1.2 y K6.2 evidencia trazable)."""
    bubble = _normalize_bubble(payload.get("bubble"))
    axis_type, axis_state = _normalize_axes(payload.get("axis_type"), payload.get("axis_state"))
    signed_by = str(payload.get("signed_by") or "experto_inversion").strip()[:80]
    note = str(payload.get("note") or "").strip()[:1500]
    raw_ev = payload.get("evidence") or []
    if not isinstance(raw_ev, list):
        raise ValueError("evidence debe ser una lista de IDs de fuentes")
    evidence = list(dict.fromkeys(str(x).strip() for x in raw_ev if str(x).strip()))

    now = _now_iso()
    with ideas_store._store_lock:
        data = ideas_store.load_store()
        project, sub = _find_project_and_sub(data, project_id, sub_id)
        allowed_ids = {s.get("id") for s in sub.get("sources", [])}
        allowed_ids.update(s.get("id") for s in project.get("sources", []))
        bad = [eid for eid in evidence if eid not in allowed_ids]
        if bad:
            raise ValueError(f"K6.2: evidencia no enlazada al caso/proyecto: {', '.join(bad)}")
        verdict = {
            "bubble": bubble,
            "axis_type": axis_type,
            "axis_state": axis_state,
            "evidence": evidence,
            "note": note,
            "signed_by": signed_by,
            "signed_at": now,
            "operator_override": False,
            "override_reason": "",
            "override_at": None,
            "override_by": None,
            "document_only": True,
        }
        sub["verdict"] = verdict
        ideas_store.append_subproject_history(
            sub,
            f"Veredicto firmado: BURBUJA={bubble.upper()} [{axis_type}|{axis_state}] ({len(evidence)} fuentes)",
            by=signed_by,
            at=now,
        )
        ideas_store._save_unlocked(data)

    notice = emit_notice(
        "verdict_signed",
        project_id=project_id,
        sub_id=sub_id,
        message=f"Veredicto firmado: BURBUJA={bubble.upper()} [{axis_type}|{axis_state}] (solo documento, G0-G6 vigentes)",
        dry_run=dry_run,
        meta={"bubble": bubble, "axis_type": axis_type, "axis_state": axis_state},
    )
    return {"verdict": verdict, "notice": notice, "lifecycle": get_lifecycle(project_id, sub_id)}


def override_verdict(
    project_id: str,
    sub_id: str,
    reason: Any,
    *,
    by: str = "operador",
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Anulación motivada del veredicto por el Operador (K6.4)."""
    clean_reason = str(reason or "").strip()[:1000]
    if not clean_reason:
        raise ValueError("K6.4: la anulación del Operador requiere un motivo escrito (reason)")
    now = _now_iso()
    with ideas_store._store_lock:
        data = ideas_store.load_store()
        _, sub = _find_project_and_sub(data, project_id, sub_id)
        if not sub.get("verdict"):
            raise ValueError("No hay veredicto firmado que anular")
        sub["verdict"]["operator_override"] = True
        sub["verdict"]["override_reason"] = clean_reason
        sub["verdict"]["override_at"] = now
        sub["verdict"]["override_by"] = by
        verdict = dict(sub["verdict"])
        ideas_store.append_subproject_history(
            sub, f"Veredicto anulado por Operador: {clean_reason[:200]}", by=by, at=now
        )
        ideas_store._save_unlocked(data)

    notice = emit_notice(
        "verdict_override",
        project_id=project_id,
        sub_id=sub_id,
        message=f"Veredicto anulado por Operador: {clean_reason[:160]}",
        dry_run=dry_run,
    )
    return {"verdict": verdict, "notice": notice, "lifecycle": get_lifecycle(project_id, sub_id)}


# ─── Comprobador de disparadores ──────────────────────────────────────────────

def _default_price_fetcher(symbol: str) -> Dict[str, Any]:
    """Reutiliza charts_routes._fetch_quote con caché y fail-fast ante HTTP 429."""
    import charts_routes
    d = charts_routes._fetch_quote(symbol, "5d", "1d", max_attempts=1, timeout=10, fail_fast_429=True)
    price = d.get("price")
    if price is None:
        closes = [c for c in (d.get("close") or []) if c is not None]
        if closes:
            price = closes[-1]
    if price is None:
        raise ValueError(f"Sin precio disponible para {symbol}")
    return {
        "symbol": d.get("symbol", symbol),
        "price": float(price),
        "currency": d.get("currency", "USD"),
        "stale_cache": bool(d.get("stale_cache")),
        "partial": bool(d.get("partial")),
    }


def _check_news_hook(sub: Dict[str, Any], trg: Dict[str, Any]) -> Tuple[str, str]:
    """Gancho documentado para disparadores kind=noticia.

    Todavía no existe un feed RSS específico por caso. Consulta las fuentes
    enlazadas al subproyecto y devuelve una nota para revisión del Operador,
    marcando el disparador como 'pendiente_revision' (nunca inventa noticias).
    """
    sources = sub.get("sources") or []
    latest = max((str(s.get("created_at") or "") for s in sources), default="")
    if not sources:
        return "pendiente_revision", "Gancho noticia: caso sin fuentes enlazadas; añadir fuente y revisar"
    return (
        "pendiente_revision",
        f"Gancho noticia (sin feed por caso): {len(sources)} fuente(s) enlazada(s); última={latest[:19]} · pendiente de revisión",
    )


def _save_watch_status(status: Dict[str, Any]) -> None:
    try:
        WATCH_STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
        WATCH_STATUS_PATH.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        logger.warning("No se pudo guardar watch_status: %s", exc)


def get_watch_status() -> Dict[str, Any]:
    if not WATCH_STATUS_PATH.exists():
        return {"last_run_at": None, "total_runs": 0, "last_summary": None, "last_errors": []}
    try:
        return json.loads(WATCH_STATUS_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"last_run_at": None, "total_runs": 0, "last_errors": [str(exc)]}


def run_watch(
    *,
    dry_run: bool = True,
    project_id: Optional[str] = "ib",
    sub_id: Optional[str] = None,
    price_fetcher: Optional[Callable[[str], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Comprueba disparadores pendientes (precio, fecha, noticia). Nunca cuelga por 429."""
    fetcher = price_fetcher or _default_price_fetcher
    now = _now_iso()
    today_iso = date.today().isoformat()
    price_cache: Dict[str, Tuple[Optional[Dict[str, Any]], Optional[str]]] = {}

    summary = {"checked": 0, "fired": 0, "needs_review": 0, "skipped": 0, "errors": 0}
    results: List[Dict[str, Any]] = []
    errors: List[str] = []
    pending_notices: List[Dict[str, Any]] = []

    with ideas_store._store_lock:
        data = ideas_store.load_store()
        dirty = False
        for proj in data.get("projects", []):
            pid = proj.get("id")
            if project_id and pid != project_id:
                continue
            for sub in proj.get("subprojects", []) or []:
                sid = sub.get("id")
                if sub_id and sid != sub_id:
                    continue
                ideas_store._ensure_subproject_lifecycle(sub)
                for trg in sub["triggers"]:
                    st = trg.get("status", "pendiente")
                    kind = trg.get("kind", "manual")
                    if st in {"disparado", "descartado"}:
                        summary["skipped"] += 1
                        continue
                    if kind == "manual":
                        summary["skipped"] += 1
                        continue

                    summary["checked"] += 1
                    trg["last_checked_at"] = now
                    dirty = True

                    if kind == "fecha":
                        due = str(trg.get("due") or "").strip()
                        trg["last_value"] = f"hoy={today_iso} vs due={due}"
                        trg["last_error"] = None
                        if due and due <= today_iso:
                            trg["status"] = "disparado"
                            trg["fired_at"] = now
                            summary["fired"] += 1
                            msg = f"Disparador fecha alcanzado ({due}): {trg.get('text')}"
                            ideas_store.append_subproject_history(sub, msg, by="watch", at=now)
                            pending_notices.append({"project_id": pid, "sub_id": sid, "message": msg, "meta": {"trigger_id": trg["id"], "kind": "fecha", "due": due}})
                            results.append({"project_id": pid, "sub_id": sid, "trigger_id": trg["id"], "kind": kind, "status": "disparado", "detail": trg["last_value"]})
                        else:
                            results.append({"project_id": pid, "sub_id": sid, "trigger_id": trg["id"], "kind": kind, "status": st, "detail": trg["last_value"]})

                    elif kind == "noticia":
                        new_st, note = _check_news_hook(sub, trg)
                        prev_st = trg.get("status")
                        trg["status"] = new_st
                        trg["last_value"] = note
                        trg["last_error"] = None
                        summary["needs_review"] += 1
                        if prev_st != new_st:
                            ideas_store.append_subproject_history(sub, f"Disparador noticia marcado pendiente_revision: {trg.get('text')}", by="watch", at=now)
                        results.append({"project_id": pid, "sub_id": sid, "trigger_id": trg["id"], "kind": kind, "status": new_st, "detail": note})

                    elif kind == "precio":
                        sym = str(trg.get("symbol") or "").upper()
                        if sym not in price_cache:
                            try:
                                price_cache[sym] = (fetcher(sym), None)
                            except Exception as exc:
                                price_cache[sym] = (None, str(exc))
                        quote, err = price_cache[sym]
                        if err or not quote:
                            trg["last_error"] = err or "sin cotización"
                            summary["errors"] += 1
                            err_msg = f"{pid}/{sid}/{trg['id']} ({sym}): {trg['last_error']}"
                            errors.append(err_msg)
                            results.append({"project_id": pid, "sub_id": sid, "trigger_id": trg["id"], "kind": kind, "status": st, "error": trg["last_error"]})
                            continue
                        actual = float(quote["price"])
                        target = float(trg["value"])
                        op = str(trg["op"])
                        suffix = " [stale_cache]" if quote.get("stale_cache") else ""
                        trg["last_value"] = f"{sym}={actual:.2f} {quote.get('currency', 'USD')} (cond: {op} {target}){suffix}"
                        trg["last_error"] = None
                        if _compare_price(actual, op, target):
                            trg["status"] = "disparado"
                            trg["fired_at"] = now
                            summary["fired"] += 1
                            msg = f"Disparador precio ({sym} {actual:.2f} {op} {target}{suffix}): {trg.get('text')}"
                            ideas_store.append_subproject_history(sub, msg, by="watch", at=now)
                            pending_notices.append({"project_id": pid, "sub_id": sid, "message": msg, "meta": {"trigger_id": trg["id"], "kind": "precio", "symbol": sym, "price": actual, "op": op, "target": target, "stale_cache": bool(quote.get("stale_cache"))}})
                            results.append({"project_id": pid, "sub_id": sid, "trigger_id": trg["id"], "kind": kind, "status": "disparado", "detail": trg["last_value"], "price": actual})
                        else:
                            results.append({"project_id": pid, "sub_id": sid, "trigger_id": trg["id"], "kind": kind, "status": st, "detail": trg["last_value"], "price": actual})

        if dirty:
            ideas_store._save_unlocked(data)

    notices_out = []
    for n in pending_notices:
        emitted = emit_notice(
            "trigger_fired",
            project_id=n["project_id"],
            sub_id=n["sub_id"],
            message=n["message"],
            dry_run=dry_run,
            meta=n["meta"],
        )
        if emitted:
            notices_out.append(emitted)

    prev = get_watch_status()
    watch_state = {
        "last_run_at": now,
        "last_run_dry_run": bool(dry_run),
        "total_runs": int(prev.get("total_runs") or 0) + 1,
        "last_summary": summary,
        "last_errors": errors[:20],
        "last_notices_count": len(notices_out),
    }
    _save_watch_status(watch_state)
    return {"ok": True, "dry_run": bool(dry_run), "summary": summary, "results": results, "errors": errors, "notices": notices_out, "status": watch_state}


# ─── Exportación a IBBEX docs/cases/ ──────────────────────────────────────────

def _body_without_date_header(text: str) -> str:
    """Elimina la línea 'Exportado:' para comparar si el contenido real cambió."""
    return "\n".join(ln for ln in text.splitlines() if not ln.startswith("> Exportado:")).strip()


def _write_with_backup(path: Path, content: str) -> Tuple[bool, Optional[str]]:
    path.parent.mkdir(parents=True, exist_ok=True)
    backup_path = None
    if path.exists():
        old = path.read_text(encoding="utf-8", errors="replace")
        if _body_without_date_header(old) == _body_without_date_header(content):
            return False, None
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = path.with_name(f"{path.name}.bak.{stamp}")
        bak.write_text(old, encoding="utf-8")
        backup_path = str(bak)
    path.write_text(content, encoding="utf-8")
    return True, backup_path


def _render_case_md(project_id: str, sub: Dict[str, Any], exported_at: str) -> str:
    ideas_store._ensure_subproject_lifecycle(sub)
    verdict = sub.get("verdict")
    lines = [
        f"# Caso IBBEX: {sub.get('name', sub.get('id'))}",
        "",
        f"> Exportado: {exported_at}",
        f"> Origen: KRK-9 `/projects?project={project_id}` (id: `{sub.get('id')}`)",
        f"> Estado: `{sub.get('status', 'abierta')}`",
        "> Aviso: [HECHO|VERIFICADO] Documento informativo; gates G0-G6 vigentes. No es orden ni accede a portfolio.yaml.",
        "",
    ]
    if sub.get("description"):
        lines += [sub["description"], ""]
    if sub.get("repo"):
        lines += [f"- Repo/enlace: `{sub['repo']}`", ""]

    lines += ["## Veredicto", ""]
    if verdict:
        lines.append(
            f"- **BURBUJA:** `{str(verdict.get('bubble', '')).upper()}` "
            f"[{verdict.get('axis_type')}|{verdict.get('axis_state')}]"
        )
        lines.append(f"- Firmado por: `{verdict.get('signed_by')}` ({verdict.get('signed_at')})")
        lines.append(f"- Evidencia enlazada: {', '.join(f'`{x}`' for x in verdict.get('evidence') or []) or 'ninguna'}")
        if verdict.get("note"):
            lines.append(f"- Nota: {verdict['note']}")
        if verdict.get("operator_override"):
            lines.append(f"- **Anulación Operador ({verdict.get('override_at')}):** {verdict.get('override_reason')}")
    else:
        lines.append("- Sin veredicto firmado todavía.")
    lines.append("")

    lines += ["## Plan", ""]
    steps = (sub.get("plan") or {}).get("steps") or []
    if steps:
        for st in steps:
            mark = "x" if st.get("done") else " "
            owner = f" (@{st['owner']})" if st.get("owner") else ""
            crit = f" — criterio: {st['done_criteria']}" if st.get("done_criteria") else ""
            lines.append(f"- [{mark}] {st.get('n')}. {st.get('text')}{owner}{crit}")
    else:
        lines.append("- Sin plan definido.")
    lines.append("")

    lines += ["## Disparadores", ""]
    trgs = sub.get("triggers") or []
    if trgs:
        for t in trgs:
            cond = ""
            if t.get("kind") == "precio":
                cond = f" [{t.get('symbol')} {t.get('op')} {t.get('value')}]"
            elif t.get("kind") == "fecha":
                cond = f" [due {t.get('due')}]"
            lines.append(f"- `{t.get('status')}` ({t.get('kind')}){cond}: {t.get('text')}")
    else:
        lines.append("- Sin disparadores.")
    lines.append("")

    lines += ["## Correlaciones", ""]
    corrs = sub.get("correlations") or []
    if corrs:
        for c in corrs:
            lines.append(f"- `{c.get('with_case')}`: {c.get('note')}")
    else:
        lines.append("- Sin correlaciones.")
    lines.append("")

    lines += ["## Fuentes enlazadas", ""]
    srcs = sub.get("sources") or []
    if srcs:
        for s in srcs:
            lines.append(f"- `{s.get('id')}` · {s.get('name')} ({s.get('type')})")
    else:
        lines.append("- Sin fuentes.")
    lines.append("")

    pm = sub.get("post_mortem")
    if pm:
        lines += ["## Post-mortem", ""]
        if pm.get("outcome"):
            lines.append(f"- Resultado: {pm['outcome']}")
        if pm.get("lessons"):
            lines.append(f"- Lecciones: {pm['lessons']}")
        if pm.get("adversarial_note"):
            lines.append(f"- Revisión adversarial (Art. 1.3): {pm['adversarial_note']}")
        lines.append("")

    lines += ["## Historial (más reciente primero)", ""]
    hist = list(reversed(sub.get("history") or []))
    if hist:
        for h in hist[:30]:
            lines.append(f"- `{h.get('at')}` ({h.get('by')}): {h.get('what')}")
    else:
        lines.append("- Sin entradas de historial.")
    lines.append("")
    return "\n".join(lines)


def export_cases_to_ibbex(project_id: str = "ib", target_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Exporta todos los subproyectos del proyecto a docs/cases/<id>.md + INDEX.md."""
    out_dir = Path(target_dir or IBBEX_CASES_DIR)
    data = ideas_store.load_store()
    project = ideas_store._project_or_raise(data, project_id)
    subs = project.get("subprojects") or []
    now = _now_iso()
    written: List[str] = []
    skipped: List[str] = []
    backups: List[str] = []
    index_rows: List[str] = []

    for sub in subs:
        ideas_store._ensure_subproject_lifecycle(sub)
        sid = re.sub(r"[^a-zA-Z0-9_\-]", "-", str(sub.get("id") or "caso"))
        case_path = out_dir / f"{sid}.md"
        md = _render_case_md(project_id, sub, now)
        changed, bak = _write_with_backup(case_path, md)
        if changed:
            written.append(str(case_path))
        else:
            skipped.append(str(case_path))
        if bak:
            backups.append(bak)
        v = sub.get("verdict")
        v_str = f"{str(v.get('bubble', '')).upper()} [{v.get('axis_type')}|{v.get('axis_state')}]" if v else "pendiente"
        index_rows.append(
            f"| [{sub.get('name', sid)}]({sid}.md) | `{sub.get('status')}` | "
            f"{len(sub.get('sources') or [])} | {len(sub.get('triggers') or [])} | "
            f"{len(sub.get('correlations') or [])} | {v_str} |"
        )

    index_lines = [
        "# Índice de casos IBBEX (espejo desde KRK-9)",
        "",
        f"> Exportado: {now}",
        f"> Proyecto origen: `{project_id}` ({len(subs)} casos)",
        "> Gates G0-G6 siguen vigentes. Este índice es documental y no accede a portfolio.yaml.",
        "",
        "| Caso | Estado | Fuentes | Disparadores | Correlaciones | Veredicto |",
        "|---|---|---:|---:|---:|---|",
        *(index_rows or ["| _(sin casos)_ | — | 0 | 0 | 0 | — |"]),
        "",
    ]
    idx_path = out_dir / "INDEX.md"
    changed, bak = _write_with_backup(idx_path, "\n".join(index_lines))
    if changed:
        written.append(str(idx_path))
    else:
        skipped.append(str(idx_path))
    if bak:
        backups.append(bak)

    return {"ok": True, "dir": str(out_dir), "cases": len(subs), "written": written, "skipped": skipped, "backups": backups}
