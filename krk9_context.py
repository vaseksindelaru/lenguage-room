"""Constructores ligeros de contexto por página para KRK-9.

Lee exclusivamente datos locales/estado en modo SOLO LECTURA.
Privacidad de /mail: nunca lee el cuerpo de un correo por su cuenta; solo usa
`selected_body` cuando la UI marca explícitamente `body_explicit: true`.
"""
from __future__ import annotations

import json
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional

STATE_DIR = Path.home() / ".english-bot"
NOTICES_FILE = STATE_DIR / "ibbex_notices.jsonl"
CHARTS_CACHE_FILE = STATE_DIR / "charts_cache.json"
IDEAS_FILE = STATE_DIR / "ideas_store.json"

MAX_CONTEXT_CHARS = 2400

LANG_LABELS = {
    "en": "EN",
    "de": "DE",
    "es": "ES",
    "fr": "FR",
    "pt": "PT",
    "it": "IT",
    "cs": "CS",
    "pl": "PL",
    "ru": "RU",
}


def resolve_module(path: str) -> str:
    p = (path or "/").split("?", 1)[0].rstrip("/") or "/"
    if p in ("/", "/index.html"):
        return "home"
    if p.startswith("/news"):
        return "news"
    if p.startswith("/chat"):
        return "chat"
    if p.startswith("/projects"):
        return "projects"
    if p.startswith("/ideas"):
        return "ideas"
    if p.startswith("/dictionary"):
        return "dictionary"
    if p.startswith("/story"):
        return "story"
    if p.startswith("/charts"):
        return "charts"
    if p.startswith("/mail") or p.startswith("/correos"):
        return "mail"
    if p.startswith("/calendar"):
        return "calendar"
    if p.startswith("/assistant"):
        return "assistant"
    return "other"


def _parse_query(query: str) -> Dict[str, str]:
    q = (query or "").lstrip("?")
    if not q:
        return {}
    parsed = urllib.parse.parse_qs(q, keep_blank_values=False)
    return {k: (v[0] if v else "") for k, v in parsed.items()}


def _lang_tag(prefs: Optional[Dict[str, Any]]) -> str:
    code = str((prefs or {}).get("target_lang") or "en").lower()
    return LANG_LABELS.get(code, code.upper())


def build_chips(module: str, query_dict: Dict[str, str], prefs: Optional[Dict[str, Any]] = None) -> List[Dict[str, str]]:
    lt = _lang_tag(prefs)
    sym = (query_dict.get("symbol") or "").upper()
    proj = query_dict.get("project") or ""
    idea = query_dict.get("idea") or ""
    scene = query_dict.get("scene") or ""
    lst = query_dict.get("list") or ""

    if module == "home":
        return [
            {"id": "home_brief", "label": "Resumen del día", "prompt": "Dame un resumen ultra breve del día con mi briefing y avisos pendientes."},
            {"id": "home_lang", "label": f"Arrancar en {lt}", "prompt": f"Lánzame una sola frase de calentamiento en {lt} para empezar el turno."},
            {"id": "home_hermes", "label": "Recado a @hermes", "prompt": "@hermes revisar pendientes del día"},
        ]
    if module == "news":
        return [
            {"id": "news_sum", "label": f"Resumir en {lt}", "prompt": f"Resume las 3 noticias más importantes del briefing actual en {lt} (máx 3 frases) y destaca 2 palabras útiles."},
            {"id": "news_words", "label": "Sacar 3 palabras", "prompt": f"Saca 3 palabras o colocaciones clave en {lt} del briefing actual con su traducción corta al español."},
            {"id": "news_ibbex", "label": "Nota a @ibbex", "prompt": "@ibbex revisar el titular más relevante del briefing de hoy"},
        ]
    if module == "chat":
        return [
            {"id": "chat_save", "label": "Guardar cita", "prompt": "krk9 guarda en ibbex lo que dijo "},
            {"id": "chat_fix", "label": "Corrige mi frase", "prompt": f"Corrige suavemente mi último mensaje en el chat en {lt} y dame una versión más natural."},
            {"id": "chat_say", "label": "Cómo se dice…", "prompt": f"¿Cómo se dice en {lt} de forma natural: "},
        ]
    if module == "projects":
        tag = f" ({proj})" if proj else ""
        return [
            {"id": "proj_thesis", "label": f"Tesis{tag} en 3 frases", "prompt": f"Explícame en 3 frases directas en {lt} la tesis y riesgos visibles de este proyecto{tag}."},
            {"id": "proj_devil", "label": "Abogado del diablo", "prompt": "Hazme 2 preguntas incómodas que pondrían a prueba la tesis actual de este proyecto."},
            {"id": "proj_ibbex", "label": "Recado a @ibbex", "prompt": f"@ibbex revisar estado y gates del proyecto {proj or 'activo'}"},
        ]
    if module == "ideas":
        tag = f" ({idea})" if idea else ""
        return [
            {"id": "idea_task", "label": "Pasar a tarea", "prompt": f"Convierte esta idea{tag} en 3 pasos accionables pequeños y concretos."},
            {"id": "idea_counter", "label": "1 contraargumento", "prompt": f"Dame el contraargumento más fuerte contra esta idea{tag}, en 2 frases."},
            {"id": "idea_lila", "label": "Enviar a @lila", "prompt": f"@lila revisar idea{tag}: "},
        ]
    if module == "dictionary":
        tag = f" ({lst})" if lst else ""
        return [
            {"id": "dict_quiz", "label": "Mini-quiz (3)", "prompt": f"Hazme un mini-quiz rápido de 3 preguntas de uso real en {lt} para practicar vocabulario{tag}."},
            {"id": "dict_ex", "label": "Ejemplo real", "prompt": f"Dame un ejemplo natural y corto en {lt} usando vocabulario práctico de finanzas o tech."},
            {"id": "dict_eco", "label": "Ver mi memoria", "prompt": "/memoria"},
        ]
    if module == "story":
        tag = f" ({scene})" if scene else ""
        return [
            {"id": "story_next", "label": "Continuar 2 líneas", "prompt": f"Continúa esta escena{tag} con 2 líneas de diálogo en {lt}, espíritu retro aventura espacial."},
            {"id": "story_fix", "label": "Revisar tono", "prompt": f"Revisa el tono y naturalidad de un diálogo en {lt} para una escena retro sci-fi."},
            {"id": "story_vocab", "label": "Vocab de escena", "prompt": f"Sugiere 3 expresiones coloquiales en {lt} que queden genial en una historia estilo Space Quest."},
        ]
    if module == "charts":
        label_sym = sym or "este gráfico"
        return [
            {"id": "charts_read", "label": f"Leer {label_sym} en {lt}", "prompt": f"Descríbeme brevemente {label_sym} en {lt} usando 2–3 términos bursátiles reales (y tradúcelos al final)."},
            {"id": "charts_move", "label": "Explicar movimiento", "prompt": f"Explica en 2 frases qué mirar ahora en {label_sym} (soporte, tendencia, volumen)."},
            {"id": "charts_ibbex", "label": "Nota a @ibbex", "prompt": f"@ibbex anotar observación técnica sobre {label_sym}: "},
        ]
    if module == "mail":
        return [
            {"id": "mail_sum", "label": "Resumir correo", "prompt": "Resume en 2 frases el correo que te adjunté (si no adjunté ninguno, dime que pulse «Usar este correo»)."},
            {"id": "mail_reply", "label": f"Borrador en {lt}", "prompt": f"Ayúdame a redactar una respuesta corta y profesional en {lt}."},
            {"id": "mail_expr", "label": "Extraer frases", "prompt": f"Dame 3 frases útiles en {lt} para responder un correo profesional sin sonar robótico."},
        ]
    if module == "calendar":
        return [
            {"id": "cal_brief", "label": "Briefing de hoy", "prompt": "Hazme un briefing rápido de mis próximos compromisos y cómo prepararlos."},
            {"id": "cal_vocab", "label": f"Vocab reunión ({lt})", "prompt": f"Dame 3 frases clave en {lt} para abrir o resumir una reunión corta."},
            {"id": "cal_hermes", "label": "Recordar a @hermes", "prompt": "@hermes recordar preparar el próximo evento del calendario"},
        ]
    return [
        {"id": "gen_practice", "label": f"Práctica rápida ({lt})", "prompt": f"Lánzame un reto de idioma de 15 segundos en {lt}."},
        {"id": "gen_help", "label": "Comandos /", "prompt": "/ayuda"},
        {"id": "gen_inbox", "label": "Ver recados", "prompt": "/recados"},
    ]


def _read_recent_notices(limit: int = 3) -> List[str]:
    if not NOTICES_FILE.exists():
        return []
    try:
        lines = [ln.strip() for ln in NOTICES_FILE.read_text(encoding="utf-8").splitlines() if ln.strip()]
        out = []
        for ln in lines[-limit:]:
            obj = json.loads(ln)
            txt = obj.get("title") or obj.get("message") or obj.get("summary") or ""
            if txt:
                out.append(str(txt)[:140])
        return out
    except Exception:
        return []


def _read_chart_snapshot(symbol: str) -> str:
    if not symbol or not CHARTS_CACHE_FILE.exists():
        return ""
    try:
        disk = json.loads(CHARTS_CACHE_FILE.read_text(encoding="utf-8"))
        matches = {k: v for k, v in disk.items() if k.startswith(f"{symbol}|") and isinstance(v, dict) and v.get("close")}
        if not matches:
            return ""
        key = max(matches, key=lambda k: len(matches[k].get("close") or []))
        parts_k = key.split("|")
        rng = parts_k[1] if len(parts_k) > 1 else "?"
        itv = parts_k[2] if len(parts_k) > 2 else "?"
        rng_labels = {
            "1d": "1 día", "5d": "5 días", "1mo": "1 mes", "3mo": "3 meses",
            "6mo": "6 meses", "1y": "1 año", "5y": "5 años", "max": "histórico máximo",
        }
        rng_txt = rng_labels.get(rng, rng)
        d = matches[key]
        closes = d.get("close") or []
        if not closes:
            return ""
        last = float(closes[-1])
        first = float(closes[0])
        pct = ((last - first) / first * 100.0) if first else 0.0
        return (
            f"Chart {symbol} (periodo TOTAL del gráfico: {rng_txt}, velas de {itv}): "
            f"inicio {first:.2f}, último cierre {last:.2f}, variación acumulada en {rng_txt}: {pct:+.2f}%, "
            f"{len(closes)} velas."
        )
    except Exception:
        return ""


def _read_project_snapshot(project_id: str, idea_id: str = "") -> str:
    if not IDEAS_FILE.exists():
        return ""
    try:
        data = json.loads(IDEAS_FILE.read_text(encoding="utf-8"))
        if project_id:
            for p in data.get("projects") or []:
                if p.get("id") == project_id:
                    subs = [s.get("name") or s.get("id") for s in (p.get("subprojects") or [])[:6]]
                    return f"Proyecto: {p.get('name')} ({project_id}). Subproyectos: {', '.join(subs) or '(ninguno)'}."
        if idea_id:
            for i in data.get("ideas") or []:
                if i.get("id") == idea_id:
                    return f"Idea: {i.get('title') or idea_id} · estado: {i.get('status') or '?'}"
        projs = [p.get("name") for p in (data.get("projects") or [])[:5]]
        return f"Proyectos activos: {', '.join(projs)}" if projs else ""
    except Exception:
        return ""


def _read_briefing_snapshot(state: Dict[str, Any], uid: str, max_items: int = 8) -> str:
    user = (state.get("users") or {}).get(uid) or {}
    lb = ((user.get("news_conversation") or {}).get("last_briefing")) or {}
    arts = lb.get("articles") or []
    if not arts:
        return "(sin briefing IBBEX todavía)"
    lines = [f"Briefing IBBEX ({lb.get('generated_at') or lb.get('date') or '?'}, {len(arts)} noticias):"]
    for a in arts[:max_items]:
        title = str(a.get("title") or "").strip()
        src = str(a.get("source") or "").strip()
        lines.append(f"- [{src}] {title[:120]}")
    return "\n".join(lines)


def _read_chat_snapshot(state: Dict[str, Any], uid: str, limit: int = 8) -> str:
    try:
        from state_manager import get_active_session
        from chat_context import session_transcript

        sess = get_active_session(state, uid)
        if not sess:
            return "(sin sesión de Discord activa)"
        msgs = session_transcript(sess, limit=limit)
        if not msgs:
            return f"(sesión `{sess.get('id')}` vacía)"
        return f"Chat Discord (sesión `{sess.get('id')}`):\n" + "\n".join(
            f"{m['author']}: {m['content'][:220]}" for m in msgs
        )
    except Exception:
        return ""


def _build_mission(module: str, query_dict: Dict[str, str], prefs: Dict[str, Any]) -> Optional[Dict[str, str]]:
    if prefs.get("mode") == "silencio" or prefs.get("quiet_missions"):
        return None
    lt = _lang_tag(prefs)
    sym = (query_dict.get("symbol") or "IBM").upper()
    missions = {
        "home": f"Misión 15s: di en {lt} qué es lo único que quieres cerrar hoy.",
        "news": f"Misión 15s: explica un titular del briefing en 1 frase en {lt}.",
        "charts": f"Misión 15s: ¿{sym} está subiendo, lateral o cayendo? Dilo en {lt}.",
        "projects": f"Misión 15s: resume el mayor riesgo de este proyecto en 1 frase ({lt}).",
        "ideas": f"Misión 15s: vende esta idea en 12 palabras en {lt}.",
        "story": f"Misión 15s: inventa una réplica retro de loro androide en {lt}.",
        "dictionary": f"Misión 15s: usa una palabra marcada en una frase real en {lt}.",
        "mail": f"Misión 15s: escribe el saludo + primera frase de un correo formal en {lt}.",
        "calendar": f"Misión 15s: practica cómo abrirías tu próxima reunión en {lt}.",
    }
    text = missions.get(module)
    if not text:
        return None
    return {"id": f"mis_{module}", "text": text, "prompt": f"Lánzame la micro-misión de {module} en {lt}."}


def build_page_context(
    uid: str,
    path: str = "/",
    query: str = "",
    page_meta: Optional[Dict[str, Any]] = None,
    prefs: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    module = resolve_module(path)
    q = _parse_query(query)
    meta = page_meta or {}
    chips = build_chips(module, q, prefs)

    parts: List[str] = [f"Página actual: {module} ({path or '/'}{query or ''})"]
    summary = f"Módulo: {module}"

    try:
        from state_manager import load_state
        state = load_state()
    except Exception:
        state = {}

    if module == "home":
        notices = _read_recent_notices(3)
        if notices:
            parts.append("Avisos IBBEX recientes:\n- " + "\n- ".join(notices))
        brief = _read_briefing_snapshot(state, uid, max_items=4)
        if brief:
            parts.append(brief)
        summary = "Inicio · Resumen de nave"

    elif module == "news":
        parts.append(_read_briefing_snapshot(state, uid, max_items=10))
        summary = "Briefing de noticias IBBEX"

    elif module == "chat":
        parts.append(_read_chat_snapshot(state, uid, limit=10))
        summary = "Chat de práctica (solo lectura desde KRK-9)"

    elif module == "charts":
        symbol = (meta.get("symbol") or q.get("symbol") or "IBM").upper()
        snap = _read_chart_snapshot(symbol)
        if snap:
            parts.append(snap)
        summary = f"Charts · {symbol}"

    elif module == "projects":
        pid = meta.get("project") or q.get("project") or ""
        snap = _read_project_snapshot(project_id=pid)
        if snap:
            parts.append(snap)
        notices = _read_recent_notices(2)
        if notices:
            parts.append("Avisos IBBEX: " + " | ".join(notices))
        summary = f"Proyectos · {pid or 'general'}"

    elif module == "ideas":
        iid = meta.get("idea") or q.get("idea") or ""
        snap = _read_project_snapshot(project_id="", idea_id=iid)
        if snap:
            parts.append(snap)
        summary = f"Ideas · {iid or 'general'}"

    elif module == "mail":
        # Privacidad estricta: jamás leer cuerpo automáticamente.
        mb = str(meta.get("mailbox") or q.get("mailbox") or "inbox")
        subj = str(meta.get("subject") or "").strip()
        parts.append(f"Buzón: {mb}")
        if subj:
            parts.append(f"Asunto seleccionado: {subj[:180]}")
        if meta.get("body_explicit") is True and meta.get("selected_body"):
            parts.append("Cuerpo adjuntado explícitamente por el usuario:\n" + str(meta["selected_body"])[:800])
            summary = f"Correos · {mb} (correo adjunto)"
        else:
            parts.append("(Cuerpo del correo NO enviado por privacidad; solo metadatos.)")
            summary = f"Correos · {mb} (privado)"

    elif module == "dictionary":
        lst = meta.get("list") or q.get("list") or "default"
        parts.append(f"Lista activa del diccionario: {lst}")
        summary = f"Diccionario · {lst}"

    elif module == "story":
        scene = meta.get("scene") or q.get("scene") or ""
        if scene:
            parts.append(f"Escena activa: {scene}")
        summary = f"Story · {scene or 'escenas'}"

    elif module == "calendar":
        summary = "Calendario"

    elif module == "assistant":
        parts.append(_read_briefing_snapshot(state, uid, max_items=6))
        summary = "The Command Roost"

    # Selección manual opcional del usuario (si subrayó un fragmento)
    sel = str(meta.get("selection") or "").strip()
    if sel and module != "mail":
        parts.append("Texto seleccionado por el usuario:\n" + sel[:500])

    prompt_context = "\n\n".join(parts)[:MAX_CONTEXT_CHARS]
    return {
        "module": module,
        "summary": summary,
        "chips": chips,
        "mission": _build_mission(module, q, prefs or {}),
        "prompt_context": prompt_context,
    }
