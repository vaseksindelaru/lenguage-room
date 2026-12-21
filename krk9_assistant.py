"""Asistente KRK-9 — loro androide copiloto, práctica idiomática y harnés.

Desacoplado completamente de bot.py (Discord): usa llm_client.call_openrouter_meta(),
guarda su propio estado en ~/.english-bot/assistant_state.json y mantiene el
puente literal a wiki_llm (ibbex_bridge.py) en modo compatible.
"""
from __future__ import annotations

import logging
import pathlib
import re
from typing import Any, Dict, List, Optional, Tuple

import assistant_store
import krk9_context
import krk9_harness

logger = logging.getLogger("krk9_assistant")

_MEM_RE = re.compile(r"\[\[MEM:\s*([^\]]+)\]\]", re.IGNORECASE)
_ECHO_RE = re.compile(r"\[\[ECHO:\s*([^\]]+)\]\]", re.IGNORECASE)
_CORR_RE = re.compile(r"\[\[CORR:\s*([^\]]+)\]\]", re.IGNORECASE)

_LANG_NAMES = {
    "en": "inglés (EN)",
    "de": "alemán (DE)",
    "es": "español (ES)",
    "fr": "francés (FR)",
    "pt": "portugués (PT)",
    "it": "italiano (IT)",
    "cs": "checo (CS)",
    "pl": "polaco (PL)",
    "ru": "ruso (RU)",
}

_LORE_BLOCKS = {
    "sobrio": (
        "Estilo: compañero directo y ágil, cero jerga espacial ni chistes de loro. "
        "Respuestas claras, secas y útiles."
    ),
    "crew": (
        "Estilo: loro androide compañero de tripulación (guiño sutil al espíritu retro de "
        "Space Quest / Roger Wilkommen). Humor seco y curiosidad genuina en dosis baja: "
        "primero responde útil, y solo en ~1 de cada 3 turnos mete una acotación corta (≤10 palabras). "
        "Jamás recites lore ni digas '¡Squawk!'."
    ),
    "space_quest": (
        "Estilo: loro androide a bordo de la nave de la Confederación con el capitán Roger Wilkommen. "
        "Descarado, ingenioso, orgulloso de tu grabadora interna de cinta; metáforas ligeras de nave "
        "retro-futurista de los 80/90 sin perder nunca claridad ni brevedad."
    ),
}

_MODE_BLOCKS = {
    "eco": (
        "Modo Eco: responde breve en español salvo la práctica en {lang}. "
        "Cuando encaje naturalmente, cuela 1 palabra o expresión útil en {lang}."
    ),
    "inmersion": (
        "Modo Inmersión: responde EXCLUSIVAMENTE en {lang} (salvo que el usuario pida explícitamente "
        "ayuda en español). Mantén nivel B1-B2 claro y natural."
    ),
    "correccion": (
        "Modo Corrección: responde al contenido primero en español o {lang}, y si el usuario escribió "
        "en {lang}, ofrece una sola mejora breve y una versión más natural."
    ),
    "silencio": (
        "Modo Silencio: cero chistes, cero retos, cero pedagogía proactiva. "
        "Responde lo más directo y corto posible."
    ),
}


def _engine_line() -> str:
    """Modelo y proveedor activos, para contestar sin adivinar ni decir [NO VERIFICADO]."""
    try:
        from llm_client import LLM_CLIENTS
        if LLM_CLIENTS:
            first = LLM_CLIENTS[0]
            rest = ", ".join(f"{p['name']}/{p.get('model') or '?'}" for p in LLM_CLIENTS[1:])
            return (f"Motor LLM: respondes ahora con {first['name']} "
                    f"({first.get('model') or '?'})."
                    + (f" Respaldo si falla: {rest}." if rest else "")
                    + " Si te preguntan qué modelo usas, nombra solo el primero, sin la cadena.")
    except Exception:
        pass
    return "Motor LLM: desconocido en este contexto; dilo sin inventar."


def _build_system_prompt(prefs: Dict[str, Any], facts: List[Dict[str, Any]]) -> str:
    target_code = str(prefs.get("target_lang") or "en").lower()
    lang_label = _LANG_NAMES.get(target_code, target_code.upper())
    mode = str(prefs.get("mode") or "eco").lower()
    lore = str(prefs.get("lore_level") or "crew").lower()

    lore_block = _LORE_BLOCKS.get(lore, _LORE_BLOCKS["crew"])
    mode_block = _MODE_BLOCKS.get(mode, _MODE_BLOCKS["eco"]).format(lang=lang_label)

    lines = [
        "Eres KRK-9, un loro androide copiloto integrado en la app personal de Vaclav.",
        _engine_line(),
        "Reglas innegociables:",
        "- Brevedad de cabina: máximo 3 frases salvo que te pidan detalle, borrador o lista.",
        "- Primero útil, luego personalidad. Nunca suenes a asistente corporativo ni a chatbot genérico.",
        "- Honestidad absoluta: si un dato no está en el contexto ni verificado, di '[NO VERIFICADO]'. No inventes citas ni cifras.",
        "- No puedes ejecutar comandos de terminal, ni cambiar la constitución de IBBEX, ni enviar correos sin confirmación.",
        "- Para delegar recados a otros agentes, sugiere `@hermes ...`, `@lila ...` o `@ibbex ...`.",
        "- Sí puedes convocar la reunión de secciones: es el comando `/reunion` (lo ejecuta la app con datos reales). Si te lo piden hablando, responde que lo convocas con `/reunion` y pídelo; no digas que no tienes acceso.",
        lore_block,
        mode_block,
    ]

    if facts:
        lines.append("Memoria explícita del usuario:")
        for f in facts[-10:]:
            lines.append(f"- {f.get('text', '')}")

    if mode != "silencio":
        lines.append(
            f"Opcional (solo si aporta valor real): al final añade como máximo 2 etiquetas ocultas en línea aparte:\n"
            f"[[ECHO: palabra_en_{target_code}|traducción corta en español|{target_code}]]\n"
            f"Si corregiste un error real del usuario en {target_code}, añade una sola:\n"
            f"[[CORR: error -> corrección | motivo de 5 palabras]]"
        )

    lines.append(
        "Memoria duradera: si el usuario te cuenta algo estable sobre él (su nombre, "
        "sus preferencias, sus proyectos, cómo trabaja), o si una decisión de una sección "
        "de KRK-9 queda tomada, guarda el hecho con una etiqueta oculta en línea aparte "
        "(máximo 2 por respuesta):\n"
        "[[MEM: hecho corto y autosuficiente]]\n"
        "No guardes detalles pasajeros ni el contenido de esta conversación."
    )

    return "\n".join(lines)


def _extract_tags(text: str, default_lang: str) -> Tuple[str, List[Dict[str, str]], Optional[Dict[str, str]]]:
    suggested: List[Dict[str, str]] = []
    correction: Optional[Dict[str, str]] = None

    for m in _ECHO_RE.finditer(text or ""):
        parts = [p.strip() for p in m.group(1).split("|")]
        if len(parts) >= 2 and parts[0]:
            suggested.append({
                "word": parts[0][:60],
                "translation": parts[1][:80],
                "lang": (parts[2][:5].lower() if len(parts) >= 3 and parts[2] else default_lang),
            })

    mc = _CORR_RE.search(text or "")
    if mc:
        raw = mc.group(1).strip()
        if "|" in raw:
            pair, reason = raw.split("|", 1)
        else:
            pair, reason = raw, ""
        sep = "->" if "->" in pair else ("→" if "→" in pair else None)
        if sep:
            wrong, right = pair.split(sep, 1)
            correction = {
                "wrong": wrong.strip()[:120],
                "right": right.strip()[:120],
                "reason": reason.strip()[:120],
            }

    cleaned = _ECHO_RE.sub("", text or "")
    cleaned = _CORR_RE.sub("", cleaned)
    cleaned = _MEM_RE.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, suggested[:3], correction


def _pending_harness_count() -> int:
    try:
        return krk9_harness.list_messages(limit=20).get("pending_count", 0)
    except Exception:
        return 0


async def assistant_reply_full(
    uid: str,
    message: str,
    page: Optional[Dict[str, Any]] = None,
    mode_override: Optional[str] = None,
    lang_override: Optional[str] = None,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    from llm_client import call_openrouter_meta
    from state_manager import load_state, get_assistant_config, get_active_session

    uid = uid or "legacy_vaclav"
    message = (message or "").strip()
    page = page or {}
    path = str(page.get("path") or "/")
    query = str(page.get("query") or "")

    # Respetar flag global enabled si existe en state.json (solo lectura)
    try:
        st = load_state()
        cfg = get_assistant_config(st, uid)
        if not cfg.get("enabled", True):
            return {
                "ok": False,
                "reply": "(Asistente desactivado en ajustes.)",
                "provider": "local",
                "model": None,
                "latency_ms": 0,
                "kind": "error",
                "correction": None,
                "suggested_words": [],
                "needs_confirmation": False,
                "preview": None,
                "pending_harness": _pending_harness_count(),
            }
    except Exception:
        st = {}

    # 0a) Puente de desarrollo: /dev <texto> hace que Hermes cambie el código,
    #     lo verifique y reinicie el servidor (revierte si algo falla).
    if message.lower().startswith("/dev "):
        import dev_bridge
        try:
            res = dev_bridge.request_change(message[5:], uid=uid, session_id=session_id or "")
            reply = (f"🛠 Cambio en marcha ({res['build_id']}). Hermes trabaja en el repo; "
                     "cuando acabe te aviso aquí con el resultado. Si algo falla, se revierte solo.")
            okk, kind = True, "dev"
        except Exception as e:  # noqa: BLE001
            reply, okk, kind = f"⚠ No pude arrancar el cambio: {e}", False, "error"
        assistant_store.append_message(uid, "user", message, {"module": krk9_context.resolve_module(path)}, session_id=session_id)
        assistant_store.append_message(uid, "assistant", reply, {"provider": "dev-bridge"}, session_id=session_id)
        return {"ok": okk, "reply": reply, "provider": "dev-bridge", "model": None,
                "latency_ms": 0, "kind": kind, "correction": None, "suggested_words": [],
                "needs_confirmation": False, "preview": None,
                "pending_harness": _pending_harness_count()}

    # 0) Puente a Hermes: /hermes <texto> abre una sesión de Hermes sin
    #    herramientas de terminal ni edición (no puede tocar su propio código).
    if message.lower().startswith(("/hermes", "@hermes ")) and not message.lower().startswith("@hermes\n"):
        body = message.split(None, 1)[1].strip() if len(message.split(None, 1)) > 1 else ""
        if not body:
            return {
                "ok": True,
                "reply": "Uso: `/hermes <lo que quieres que haga Hermes>`. Corre con web, skills y memoria, sin acceso al código.",
                "provider": "local", "model": None, "latency_ms": 0, "kind": "command",
                "correction": None, "suggested_words": [], "needs_confirmation": False,
                "preview": None, "pending_harness": _pending_harness_count(),
            }
        import asyncio
        import hermes_bridge
        res = await asyncio.to_thread(hermes_bridge.ask_hermes, body)
        reply = res.get("reply") if res.get("ok") else f"⚠ {res.get('error')}"
        assistant_store.append_message(uid, "user", message, {"module": krk9_context.resolve_module(path)}, session_id=session_id)
        assistant_store.append_message(uid, "assistant", reply or "(sin respuesta)", {"provider": "hermes"}, session_id=session_id)
        return {
            "ok": True, "reply": reply or "(sin respuesta)",
            "provider": "hermes", "model": res.get("engine"),
            "latency_ms": res.get("latency_ms") or 0, "kind": "hermes",
            "correction": None, "suggested_words": [], "needs_confirmation": False,
            "preview": None, "pending_harness": _pending_harness_count(),
        }

    # 0a1) "abre estudio-cgalpha cap.03.2" (o "abre el capítulo 03.2"): material de estudio
    #      del libro CGAlpha. Se reconoce aquí porque los comandos '/' no llevan 'abre'.
    import re as _reE
    _lowE = message.lower().replace("á", "a").replace("í", "i")
    _genE = _reE.search(r"\b(genera|generar|generame|construye|construir|crea|crear)\w*\s+(?:la\s+)?(?:app|estudio|pagina|paquete)\w*\s+(?:de\s+estudio\s+)?(?:para\s+)?(?:el\s+)?(?:capitulo|cap\.?)\s*(\d{2}\.\d)\b", _lowE)
    _capE = _reE.search(r"\b(?:abre|abrir|abreme|muestra|estudia|revisa|repasa)\w*\s+(?:el\s+|la\s+)?(?:estudio(?:[- ]cgalpha)?|capitulo|cap\.?)\s*(?:cap\.?\s*)?(\d{2}\.\d)\b", _lowE)
    if _genE:
        # Generar la app de estudio de un capítulo SIGUIENDO EL MÉTODO (METODO-ESTUDIO.md):
        # el generador no inventa GUIA/enlaces/diagrama/python: se componen con evidencia.
        _cap = _genE.group(2)
        _d = pathlib.Path.home() / "dossiers" / _cap
        _pasos = []
        import shutil as _sh
        if not _sh.which("dossier-cgalpha") or not _sh.which("estudiar-cgalpha"):
            reply = "Faltan las herramientas del método: dossier-cgalpha o estudiar-cgalpha no están en el PATH."
        else:
            from subprocess import run as _run
            if _d.exists():
                _pasos.append("INDICE.md y extractos/ ya existen (no se tocan)")
                _r1 = None
            else:
                _r1 = _run(["dossier-cgalpha", _cap], capture_output=True, text=True, timeout=600)
                _pasos.append(f"F1 resolver: {'ok' if _r1.returncode == 0 else 'fallo'} ({(_r1.stderr or _r1.stdout or '').strip()[:160]})")
            _r2 = _run(["estudiar-cgalpha", "--build", _cap], capture_output=True, text=True, timeout=600)
            _pasos.append(f"F5 composición: {'ok' if _r2.returncode == 0 else 'fallo'} ({(_r2.stderr or _r2.stdout or '').strip()[:160]})")
            _faltan = [n for n in ("GUIA.md", "enlaces.md", "diagrama.svg", "python.md") if not (_d / n).exists()]
            reply = (f"App de estudio del cap. {_cap}: " + "; ".join(_pasos) +
                     (f".\nFalta por escribir a mano (método, nunca se inventa): {', '.join(_faltan)}." if _faltan else
                      ".\nEl paquete está completo."))
            if (_d / "estudio.html").exists():
                reply += f"\nÁbrela: «abre estudio-cgalpha cap.{_cap}»"
        assistant_store.append_message(uid, "user", message, {"module": krk9_context.resolve_module(path)}, session_id=session_id)
        assistant_store.append_message(uid, "assistant", reply, {"provider": "local", "kind": "command"}, session_id=session_id)
        return {"ok": True, "reply": reply, "provider": "local", "model": None, "latency_ms": 0,
                "kind": "command", "correction": None, "suggested_words": [],
                "needs_confirmation": False, "preview": None, "pending_harness": _pending_harness_count()}
    _libE = _reE.search(r"\b(?:abre|abrir|abreme|muestra|estudia|revisa|repasa)\w*\s+(?:el\s+|la\s+)?(?:cgalpha[- ]transform|libro(?:\s+cgalpha)?)\b", _lowE)
    if _capE or _libE:
        _dossiers = pathlib.Path.home() / "dossiers"
        if _capE:
            _cap = _capE.group(1)
            _est = _dossiers / _cap / "estudio.html"
            _ind = _dossiers / _cap / "INDICE.md"
            if _est.exists():
                _titulo = ""
                if _ind.exists():
                    _primero = _ind.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip("# ").strip()
                    _titulo = f" · «{_primero}»" if _primero else ""
                reply = (f"Aquí está: file://{_est}#capitulo (estudio-cgalpha, cap. {_cap}{_titulo}). "
                         f"Material del capítulo en {_dossiers / _cap}/: INDICE.md (estructura y verificaciones), "
                         "GUIA.md, enlaces.md, extractos/ y python.md. La revisión se lleva con "
                         "`hermes --profile cgalpha --continue lila1`.")
            else:
                _hab = sorted(p.name for p in _dossiers.iterdir() if (p / "estudio.html").exists())
                reply = f"No hay estudio.html para el capítulo {_cap}. Con estudio: {', '.join(_hab)}."
        else:
            from subprocess import run as _run
            _chs = sorted((pathlib.Path.home() / "cgalpha-transform" / "wiki_llm" / "book" / "chapters").glob("*.md"))
            reply = (f"El libro CGAlpha → NAF tiene {len(_chs)} capítulos en "
                     f"/home/vaclav/cgalpha-transform/wiki_llm/book/chapters. "
                     "Para repasar uno con la app de estudio: «abre estudio-cgalpha cap.03.2» "
                     "(con estudio.html: 03.1 y 03.2). La revisión se lleva con "
                     "`hermes --profile cgalpha --continue lila1`.")
        _open_url = f"file://{_est}#capitulo" if _capE and _est.exists() else ""
        assistant_store.append_message(uid, "user", message, {"module": krk9_context.resolve_module(path)}, session_id=session_id)
        assistant_store.append_message(uid, "assistant", reply, {"provider": "local", "kind": "command"}, session_id=session_id)
        return {"ok": True, "reply": reply, "provider": "local", "model": None, "latency_ms": 0,
                "kind": "command", "correction": None, "suggested_words": [],
                "needs_confirmation": False, "preview": None,
                **({"open_url": _open_url} if _open_url else {}), "pending_harness": _pending_harness_count()}

    # 0a2) Apuntar las TAREAS pendientes de la reunión: "apunta las tareas pendientes
    #      de la reunion para este miércoles, omita punto 1".
    import re as _reT
    _lowT = message.lower()
    if _reT.search(r"\b(?:apunta|agenda|pon|programa)\w*\s+(?:las\s+)?tareas", _lowT):
        _fiso = _reT.search(r"(\d{4}-\d{2}-\d{2})", _lowT)
        _frel = _reT.search(r"\b(?:este|el|para el|proxim[oa])\s+(lunes|martes|miercoles|miércoles|jueves|viernes|sabado|sábado|domingo)\b", _lowT)
        _diaT = None
        if _fiso:
            _diaT = _fiso.group(1)
        elif _frel:
            from datetime import date as _d0, timedelta as _t0
            _nm = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
            _w = _nm.index(_frel.group(1).replace("é", "e"))
            _ho = _d0.today()
            _diaT = (_ho + _t0(days=((_w - _ho.weekday()) % 7 or 7))).isoformat()
        if _diaT:
            import section_agents
            import agents_routes as _AR
            import gcalendar
            _omit = _reT.search(r"omit\w*\s+(?:el\s+)?punto\s+(\d+)", _lowT)
            _omit_n = int(_omit.group(1)) if _omit else 0
            _mm = section_agents.meeting()
            _pends = [p for r_ in _mm.get("reports") or [] for p in (r_.get("pending") or [])]
            if _omit_n:
                _pends = [p for i, p in enumerate(_pends, 1) if i != _omit_n]
            _items = _AR._read_challenges()
            # Solo se salta si ya existe la MISMA tarea para la MISMA fecha.
            _titles = {(c.get("title"), c.get("due")) for c in _items}
            _anadidos, _errores = [], []
            for _p in _pends:
                _t = ("Tarea: " + str(_p))[:200]
                if (_t, _diaT) in _titles:
                    continue
                _e = {"id": "ch_" + __import__("uuid").uuid4().hex[:8], "title": _t, "due": _diaT,
                      "description": "Pendiente de la reunión de KRK-9.", "created": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds"),
                      "calendar_event_id": None, "calendar_error": None}
                try:
                    _ev = gcalendar.create_event(title=_t, start=_diaT, end=_diaT, all_day=True,
                                                 description="Pendiente de la reunión de KRK-9.")
                    _e["calendar_event_id"] = _ev.get("id")
                except Exception as _ex:  # noqa: BLE001
                    _e["calendar_error"] = str(_ex)
                    _errores.append(str(_ex)[:120])
                _items.append(_e)
                _anadidos.append(_t)
            _AR._write_challenges(_items)
            # La próxima reunión también queda en la agenda.
            try:
                _rev = gcalendar.create_event(title="Reunión de secciones KRK-9", start=_diaT, end=_diaT,
                                              all_day=True, description="Próxima reunión de secciones.")
                _rev_txt = f"Reunión apuntada para {_diaT} (evento {_rev.get('id')})."
            except Exception as _ex:  # noqa: BLE001
                _rev_txt = f"⚠ No pude apuntar la reunión: {_ex}"
            _lines = [_rev_txt, f"Tareas apuntadas para {_diaT}: {len(_anadidos)}"]
            _lines += [f"  · {t}" for t in _anadidos]
            if _errores:
                _lines.append("⚠ Sin calendario: " + "; ".join(_errores[:2]))
            # Confirmación del estado (equivale a /reunion): próxima reunión y tareas.
            _lines.append(f"Próxima reunión (en agenda): Reunión de secciones KRK-9 · {_diaT}")
            _lines.append(f"Tareas abiertas en KRK-9: {len(_items)} (todas para {_diaT})")
            _rep = "\n".join(_lines)
            assistant_store.append_message(uid, "user", message, {"module": krk9_context.resolve_module(path)}, session_id=session_id)
            assistant_store.append_message(uid, "assistant", _rep, {"provider": "local", "kind": "command"}, session_id=session_id)
            return {"ok": True, "reply": _rep, "provider": "local", "model": None, "latency_ms": 0,
                    "kind": "command", "correction": None, "suggested_words": [],
                    "needs_confirmation": False, "preview": None, "pending_harness": _pending_harness_count()}

    # 0b) Apuntar la próxima reunión en el calendario:
    #     "apunta la reunion el 2026-12-28 [a las 10:00]" o "… este miércoles".
    import re as _re0
    _lowb = message.lower()
    _m = _re0.search(r"\b(?:apunta|agenda|pon|programa|reserva)\w*\s+(?:la\s+)?reuni[oó]n\b[^.]*?(\d{4}-\d{2}-\d{2})(?:\s+(?:a\s+las\s+)?(\d{1,2}:\d{2}))?", _lowb)
    _rel = _re0.search(r"\breuni[oó]n\b[^.]*?\b(?:este|el|para el)\s+(lunes|martes|miercoles|miércoles|jueves|viernes|sabado|sábado|domingo)\b", _lowb)
    if _m or (_rel and _re0.search(r"\b(?:apunta|agenda|pon|programa|reserva)\w*", _lowb)):
        if _m:
            _dia, _hora = _m.group(1), (_m.group(2) or "10:00")
        else:
            from datetime import date as _date, timedelta as _tdays
            _names = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
            _want = _names.index(_rel.group(1).replace("é", "e"))
            _today = _date.today()
            _delta = (_want - _today.weekday()) % 7 or 7  # "este miércoles" = el próximo
            _dia, _hora = (_today + _tdays(days=_delta)).isoformat(), "10:00"
        try:
            import gcalendar
            if ":" in _hora:
                from datetime import datetime as _dt, timedelta as _td
                _ini = _dt.fromisoformat(f"{_dia}T{_hora}")
                _ev = gcalendar.create_event(
                    title="Reunión de secciones KRK-9", start=_ini.isoformat(timespec="minutes"),
                    end=(_ini + _td(hours=1)).isoformat(timespec="minutes"),
                    description="Reunión de secciones del The Command Roost (apuntada desde el chat).")
            reply = f"Reunión apuntada en el calendario: {_dia} {_hora} (evento {_ev.get('id')})."
            okk, kind = True, "command"
        except Exception as e:  # noqa: BLE001
            reply, okk, kind = f"⚠ No pude apuntar la reunión: {e}", False, "error"
        assistant_store.append_message(uid, "user", message, {"module": krk9_context.resolve_module(path)}, session_id=session_id)
        assistant_store.append_message(uid, "assistant", reply, {"provider": "local", "kind": kind}, session_id=session_id)
        return {"ok": okk, "reply": reply, "provider": "local", "model": None, "latency_ms": 0,
                "kind": kind, "correction": None, "suggested_words": [],
                "needs_confirmation": False, "preview": None, "pending_harness": _pending_harness_count()}

    # 0c) Reunión de secciones pedida en lenguaje natural: la convoca la app
    #     (datos reales, sin LLM) en vez de que el modelo diga que no puede.
    import re as _re
    _low = message.lower()
    # Solo una orden clara ("convoca", "abre", "muestra"…), nunca una pregunta ("qué es…")
    # ni una negación ("no convoques").
    _orden = _re.search(r"\b(convoca|convocar|convoque|abre|abrir|muestra|mostrar|lanza|haz|hacer|dame)\b", _low)
    if ("reunion" in _low.replace("ó", "o")) and _orden and not _re.search(
            r"\b(no|nunca|sin)\s+(\w+\s+)?(convoca|convocar|convoque|abre|abrir|muestra|mostrar|lanza|haz|dame)", _low):
        import section_agents
        m = section_agents.meeting()
        counts = m.get("counts") or {}
        lines = [f"Reunión convocada ({m.get('health', '?')}: {counts.get('ok', 0)} ok · {counts.get('warn', 0)} aviso · "
                 f"{counts.get('error', 0)} error · {counts.get('off', 0)} apagadas)"]
        for r_ in m.get("reports") or []:
            line = f"• {r_.get('label', r_.get('section', '?'))}: {r_.get('health', '?')}"
            pend = r_.get("pending") or []
            if pend:
                line += " — " + "; ".join(str(p) for p in pend[:3])
            lines.append(line)
        reply = "\n".join(lines)
        # Si además piden propuestas, el resumen se pasa al modelo para que las razone.
        if _re.search(r"\b(prop[oó]n|propuesta|decide|decisi|recomiend|qu[eé] hago|prioridad)\w*", _low):
            from llm_client import call_openrouter
            prompt = (
                f"El usuario pidió una reunión de secciones y la app ya la convocó. Este es el estado real "
                f"(no inventes nada más):\n{reply}\n\n"
                "Propón como máximo 3 decisiones concretas, de más a menos urgente. Cada una en 3 líneas: "
                "Qué se hace / Sección que toca / Cómo se verifica. No ejecutes nada: espera su aprobación."
            )
            extra = await call_openrouter([{"role": "user", "content": prompt}],
                                          system="Eres el orquestador de KRK-9. Sé breve y concreto. Responde en español.",
                                          max_tokens=1200)
            if extra:
                reply += "\n\n" + extra.strip()
                assistant_store.append_message(uid, "user", message, {"module": krk9_context.resolve_module(path)}, session_id=session_id)
                assistant_store.append_message(uid, "assistant", reply, {"provider": "subq", "kind": "meeting"}, session_id=session_id)
                return {"ok": True, "reply": reply, "provider": "subq", "model": None, "latency_ms": 0,
                        "kind": "meeting", "correction": None, "suggested_words": [],
                        "needs_confirmation": False, "preview": None, "pending_harness": _pending_harness_count()}
        assistant_store.append_message(uid, "user", message, {"module": krk9_context.resolve_module(path)}, session_id=session_id)
        assistant_store.append_message(uid, "assistant", reply, {"provider": "local", "kind": "command"}, session_id=session_id)
        return {"ok": True, "reply": reply, "provider": "local", "model": None, "latency_ms": 0,
                "kind": "command", "correction": None, "suggested_words": [],
                "needs_confirmation": False, "preview": None, "pending_harness": _pending_harness_count()}

    # 1) Comandos deterministas '/' (0 tokens, siempre operativos)
    cmd_res = krk9_harness.handle_slash_command(uid, message)
    if cmd_res is not None:
        cmd_res["pending_harness"] = _pending_harness_count()
        return cmd_res

    # 2) Puente literal a IBBEX (wiki_llm) — comportamiento previo preservado
    try:
        import ibbex_bridge
        if ibbex_bridge.is_save_request(message):
            sess = get_active_session(st, uid) or {}
            res = ibbex_bridge.save_from_chat(message, sess, user_id=uid)
            if res.get("ok"):
                reply = (
                    f"Grabado en IBBEX: {res['path']}\n"
                    f"Cita literal de {res['agent'] or 'un agente'}: «{res['quote']}»"
                )
            else:
                reply = f"⚠️ {res['error']}"
            assistant_store.append_message(uid, "user", message, {"module": krk9_context.resolve_module(path)}, session_id=session_id)
            assistant_store.append_message(uid, "assistant", reply, {"provider": "local", "kind": "command"}, session_id=session_id)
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
                "pending_harness": _pending_harness_count(),
            }
    except Exception as e:
        logger.error(f"❌ puente IBBEX: {e}")
        return {
            "ok": False,
            "reply": f"⚠️ No pude guardar en IBBEX: {e}",
            "provider": "local",
            "model": None,
            "latency_ms": 0,
            "kind": "error",
            "correction": None,
            "suggested_words": [],
            "needs_confirmation": False,
            "preview": None,
            "pending_harness": _pending_harness_count(),
        }

    # 3) Delegación por harnés '@hermes | @lila | @ibbex' — SIEMPRE pide confirmación
    mention = krk9_harness.parse_dispatch_mention(message)
    if mention is not None:
        target, body = mention
        preview_res = krk9_harness.dispatch(
            uid=uid,
            target=target,
            text=body,
            page=f"{path}{query}",
            context_ref=f"module:{krk9_context.resolve_module(path)}",
            confirmed=False,
        )
        return {
            "ok": True,
            "reply": f"Preparé un recado para @{target}. Revisa y confirma para encolarlo en el harnés.",
            "provider": "local",
            "model": None,
            "latency_ms": 0,
            "kind": "dispatch_preview",
            "correction": None,
            "suggested_words": [],
            "needs_confirmation": True,
            "preview": preview_res["preview"],
            "pending_harness": _pending_harness_count(),
        }

    # 4) Conversación contextual + personalidad + idioma
    prefs = assistant_store.get_prefs(uid)
    if mode_override and mode_override.lower() in assistant_store.VALID_MODES:
        prefs["mode"] = mode_override.lower()
    if lang_override and 2 <= len(lang_override) <= 5 and lang_override.isalpha():
        prefs["target_lang"] = lang_override.lower()

    mem = assistant_store.get_memory(uid)
    ctx = krk9_context.build_page_context(uid, path=path, query=query, page_meta=page, prefs=prefs)
    system_prompt = _build_system_prompt(prefs, mem.get("facts") or [])

    history = assistant_store.get_history(uid, limit=6, session_id=session_id)
    llm_messages: List[Dict[str, str]] = []
    for h in history:
        role = "assistant" if h.get("role") == "assistant" else "user"
        txt = str(h.get("text") or "").strip()
        if txt:
            llm_messages.append({"role": role, "content": txt[:600]})

    user_content = f"CONTEXTO DE PANTALLA:\n{ctx['prompt_context']}\n\nMENSAJE DEL USUARIO:\n{message}"
    llm_messages.append({"role": "user", "content": user_content})

    res = await call_openrouter_meta(
        llm_messages,
        system=system_prompt,
        temperature=0.7,
        max_tokens=1200,
    )

    if not res["ok"]:
        offline_reply = (
            "Motor LLM caído; vuelo en local. "
            "Los comandos /, @ibbex, @hermes y tu memoria siguen vivos."
        )
        assistant_store.append_message(uid, "user", message, {"module": ctx["module"]}, session_id=session_id)
        assistant_store.append_message(uid, "assistant", offline_reply, {"provider": "local", "offline": True}, session_id=session_id)
        return {
            "ok": True,
            "reply": offline_reply,
            "provider": "local",
            "model": None,
            "latency_ms": res["latency_ms"],
            "kind": "chat",
            "offline": True,
            "correction": None,
            "suggested_words": [],
            "needs_confirmation": False,
            "preview": None,
            "pending_harness": _pending_harness_count(),
        }

    cleaned, suggested, correction = _extract_tags(res["text"], default_lang=prefs["target_lang"])
    if correction:
        assistant_store.record_mistake(uid, correction["wrong"], correction["right"])
    # Memoria duradera: los [[MEM: …]] de la respuesta se guardan como hechos.
    for m in _MEM_RE.finditer(res["text"] or ""):
        fact = m.group(1).strip()
        if 3 <= len(fact) <= 280:
            assistant_store.add_fact(uid, fact)

    assistant_store.append_message(uid, "user", message, {"module": ctx["module"]}, session_id=session_id)
    assistant_store.append_message(
        uid,
        "assistant",
        cleaned,
        {
            "provider": res["provider"],
            "model": res["model"],
            "latency_ms": res["latency_ms"],
            "suggested_words": suggested,
            "correction": correction,
        },
        session_id=session_id,
    )

    return {
        "ok": True,
        "reply": cleaned or "(respuesta vacía)",
        "provider": res["provider"],
        "model": res["model"],
        "latency_ms": res["latency_ms"],
        "kind": "chat",
        "offline": False,
        "correction": correction,
        "suggested_words": suggested,
        "needs_confirmation": False,
        "preview": None,
        "pending_harness": _pending_harness_count(),
    }


async def assistant_reply(uid: str, message: str) -> str:
    """Wrapper retrocompatible para llamadas antiguas."""
    res = await assistant_reply_full(uid, message)
    return res["reply"]
