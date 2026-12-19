"""Puente entre KRK-9 y el núcleo News Room de IBBEX.

No copia código: importa `newsroom` desde el repo IBBEX (por defecto
~/artur-projects/ibbex, o IBBEX_REPO). Si el repo no existe, la importación
falla con un mensaje claro y la página /news sigue con el flujo antiguo.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

IBBEX_REPO = Path(os.environ.get("IBBEX_REPO", Path.home() / "artur-projects" / "ibbex"))
PREFS_DIR = Path(os.environ.get("IBBEX_NEWS_PREFS",
                               Path.home() / ".english-bot" / "ibbex-news"))

_loaded = False
_import_error: str | None = None


def _load() -> bool:
    """Añade el repo IBBEX a sys.path. Devuelve True si `newsroom` es importable."""
    global _loaded, _import_error
    if _loaded:
        return True
    if not (IBBEX_REPO / "newsroom").is_dir():
        _import_error = f"IBBEX repo not found: {IBBEX_REPO}"
        return False
    if str(IBBEX_REPO) not in sys.path:
        sys.path.insert(0, str(IBBEX_REPO))
    try:
        import newsroom  # noqa: F401
    except Exception as e:  # noqa: BLE001
        _import_error = f"cannot import newsroom from {IBBEX_REPO}: {e}"
        return False
    _loaded = True
    return True


def available() -> bool:
    return _load()


def last_error() -> str | None:
    return _import_error


DEFAULT_RECO_PROMPT = (
    "Eres un tutor técnico del News Room IBBEX (infraestructura de IA, "
    "economía física del cómputo, sandboxes y runtimes de agentes). "
    "El usuario ya guardó las referencias que te paso: NO las repitas ni "
    "las resumas de vuelta. Da consejos NUEVOS y accionables de qué ver, "
    "leer o aprender a partir de ellas: un siguiente paso concreto por "
    "cada una, un tema que enlaza varias y un ejercicio corto. "
    "Responde en español, en 3-6 bullets cortos, cada uno empezando por "
    "'- '. Sin enlaces inventados."
)


def _recommend_llm(refs_text: str, topics: str, prefs_text: str = "",
                   custom_prompt: str = "") -> str:
    """Tips de un LLM para la sección de recomendaciones (no repite lo guardado)."""
    from llm_client import call_openrouter
    system = (custom_prompt or "").strip() or DEFAULT_RECO_PROMPT
    user = f"Referencias guardadas:\n{refs_text}\n\nTemas del seguimiento: {topics or 'generales'}"
    if prefs_text:
        user += f"\nPreferencias del usuario: {prefs_text}"
    try:
        import asyncio
        out = asyncio.run(call_openrouter([{"role": "user", "content": user}],
                                          system=system, temperature=0.7, max_tokens=1500))
    except Exception:
        return ""
    return out or ""


def _order_llm(prompt: str) -> str:
    """Orden del resumen decidido por el LLM: solo devuelve la lista de números."""
    from llm_client import call_openrouter
    system = (
        "Ordenas un resumen de noticias para un lector concreto. Recibes la "
        "lista numerada y sus preferencias. Devuelve SOLO los números en el "
        "orden pedido, separados por comas. Sin texto adicional."
    )
    try:
        import asyncio
        out = asyncio.run(call_openrouter([{"role": "user", "content": prompt}],
                                          system=system, temperature=0.2, max_tokens=600))
    except Exception:
        return ""
    return out or ""


def prefs_dir_for(room_id: str = "") -> Path:
    """Carpeta de datos de cada espacio de noticias.

    Cada espacio guarda su resumen (rankings/latest.json), su perfil y su
    feedback por separado, así varios resúmenes personalizados conviven.
    """
    if not room_id:
        return PREFS_DIR
    return PREFS_DIR / "workspaces" / room_id


def rank_news(**kwargs):
    if not _load():
        raise RuntimeError(_import_error)
    from newsroom.rank import rank_news as _rank
    room_id = kwargs.pop("room_id", "") or ""
    kwargs.setdefault("prefs_dir", prefs_dir_for(room_id))
    reco_cfg = {"prompt": "", "enabled": True}
    try:
        import state_manager
        st = state_manager.load_state()
        uid = kwargs.pop("user_id", None) or "legacy_vaclav"
        bi = (state_manager.get_news_config(st, uid, room_id).get("briefing_interests") or {})
        reco_cfg = {"prompt": bi.get("reco_prompt") or "",
                    "enabled": bi.get("reco_prompt_enabled") is not False}
        # El prompt personalizado solo se usa si está activado; si no, el de por defecto.
        reco_prompt = reco_cfg["prompt"] if (reco_cfg["enabled"] and reco_cfg["prompt"]) else ""
        kwargs.setdefault("recommend_llm_fn",
                          (lambda r, t, p="": _recommend_llm(r, t, p, custom_prompt=reco_prompt)))
        # Canales de YouTube a seguir: la lista vive en la config de krk9 y se
        # inyecta aquí para que IBBEX no dependa de reconectar el servidor.
        channels = state_manager.get_youtube_channels(st, uid)
        kwargs.setdefault("youtube_channels", channels)
        kwargs.setdefault("reference_videos", state_manager.get_interesting_videos(st, uid))
        kwargs.setdefault("source_pack", state_manager.get_source_pack(st, uid))
        order = state_manager.get_source_order(st, uid)
        # Sin modo guardado: aleatorio (los pins solo aplican en modo «Creado por mí»).
        order_mode = bi.get("order_mode") or "random"
        order_opts = {"source_order": order,
                      "order_mode": order_mode,
                      "llm_prefs": bi.get("llm_prefs") or "",
                      "order_llm_fn": _order_llm}
        kwargs.setdefault("order_opts", order_opts)
    except Exception:
        pass
    return _rank(IBBEX_REPO, **kwargs)


def validate_news_json(path):
    if not _load():
        raise RuntimeError(_import_error)
    import json
    from newsroom.schema import validate_report
    return validate_report(json.loads(Path(path).read_text(encoding="utf-8")))


def latest(room_id: str = ""):
    if not _load():
        raise RuntimeError(_import_error)
    from newsroom.rank import load_latest
    return load_latest(prefs_dir_for(room_id))


def apply_feedback(item_id: str, like: bool, reasons: list[str]) -> dict:
    if not _load():
        raise RuntimeError(_import_error)
    import json
    from newsroom.preferences import (
        apply_feedback as _apply, load_profile, log_feedback,
        profile_summary, save_profile,
    )
    from newsroom.rank import set_item_like

    latest_path = PREFS_DIR / "rankings" / "latest.json"
    item: dict = {}
    if latest_path.exists():
        data = json.loads(latest_path.read_text(encoding="utf-8"))
        item = next((i for i in data.get("items", []) if i.get("id") == item_id), {})

    profile = load_profile(PREFS_DIR)
    _apply(item, like, reasons, profile)
    save_profile(PREFS_DIR, profile)
    log_feedback(PREFS_DIR / "feedback.jsonl", item, like, reasons)
    set_item_like(PREFS_DIR, item_id, like)
    return {"ok": True, "item_id": item_id, "like": like,
            "profile_summary": profile_summary(profile)}


def profile():
    if not _load():
        raise RuntimeError(_import_error)
    from newsroom.preferences import load_profile, profile_summary
    return profile_summary(load_profile(PREFS_DIR))


def mirror_sources() -> list[dict]:
    """Catálogo de IBBEX en formato de fuente de krk9 (espejo, solo lectura).

    Se copia tal cual a la config de krk9 para que la GUI muestre las mismas
    fuentes que IBBEX. La edición real se hace en
    ~/artur-projects/ibbex/config/newsources.yaml.
    """
    if not _load():
        raise RuntimeError(_import_error)
    from newsroom.sources import load_sources
    cfg = load_sources(IBBEX_REPO)
    return [
        {
            "id": s.id,
            "name": s.name,
            "type": s.kind if s.kind in ("rss", "atom", "references") else "rss",
            "url": s.url,
            "enabled": True,
            "max_items_per_source": s.max_items_per_source,
            "keywords_filter": "",
            "exclude_keywords": "",
            "language": "en",
            "mirrored_from": "ibbex",
            "tier": s.tier,
            "topic": s.topic,
        }
        for s in cfg.sources
    ]


def briefing(max_items: int | None = None, rank: dict | None = None) -> dict:
    """Resumen legible del ranking IBBEX para la página de noticias de krk9.

    Usa el mismo ranking que IBBEX (no refetchea si se pasa `rank`).
    """
    if rank is None:
        rank = rank_news(max_items=max_items)
    sections: dict[str, list[dict]] = {}
    for it in rank.get("items", []):
        sections.setdefault(it.get("topic_branch") or "other", []).append({
            "id": it["id"],
            "title": it["title"],
            "url": it["url"],
            "source": it["source"],
            "kicker": it.get("kicker", ""),
            "dek": it.get("dek", ""),
            "body": it.get("body", []),
            "labels": it.get("labels", []),
            "verification_status": it.get("verification_status"),
            "score_total": sum(it.get("score", {}).values()),
            "like": it.get("like"),
        })
    return {
        "date": rank.get("date"),
        "generated_at": rank.get("generated_at"),
        "items": len(rank.get("items", [])),
        "sections": sections,
        "extra_sections": rank.get("extra_sections", []),
        "notes": rank.get("ranking_notes", []),
    }


_MONTHS_ES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
              "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def speak_date(iso: str | None) -> str:
    """'2026-12-08' → '8 de diciembre de 2026' (el TTS no lee bien ISO)."""
    try:
        from datetime import date
        d = date.fromisoformat(str(iso)[:10])
        return f"{d.day} de {_MONTHS_ES[d.month - 1]} de {d.year}"
    except Exception:
        return str(iso or "")


def tts_clean(text: str) -> str:
    """Quita de la prosa lo que suena mal leído en voz alta.

    - Paréntesis de fecha y origen repetido: '(NVIDIA Blog, 2026-12-07)',
      '(2026-12-07)'.
    - Paréntesis con SOLO una fuente: '(Google Developers Blog)'.
    - URLs y marcas de markdown.
    Los paréntesis con contenido propio ('(activo de la burbuja)') se quedan.
    """
    import re
    s = str(text or "")
    date = r"\d{4}-\d{2}-\d{2}"
    # (Fuente, fecha) y (fecha)
    s = re.sub(rf"\s*\([^()]{{1,60}},\s*{date}\)", "", s)
    s = re.sub(rf"\s*\(?\b{date}\)?", "", s)
    # (Fuente) sola: paréntesis corto sin frase (sin punto ni coma) → fuera.
    # Los que son una frase («activo de la burbuja») se quedan.
    s = re.sub(r"\s*\(([^().,;:!?]{1,50})\)",
               lambda m: "" if len(m.group(1).split()) <= 6 else m.group(0), s)
    # URLs y markdown
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"[*_`#>\[\]]", "", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip(" ,;·-")


def _strip_source_prefix(text: str, source: str) -> str:
    """Quita 'Según <fuente>:' del inicio para no repetir la fuente ya dicha."""
    import re
    if not text or not source:
        return text
    s = re.escape(source.strip())
    return re.sub(rf"^\s*(según|segun|according to|per)\s+{s}\s*[:,]?\s*", "", text,
                  flags=re.IGNORECASE).strip()


def speakable(text: str) -> str:
    """Texto corto listo para voz (título o frase)."""
    return tts_clean(text)


def markdown(rank: dict) -> str:
    """Resumen de la edición en Markdown, listo para compartir (chat, doc, email).

    Determinista y sin inventar: solo titulares, fuente, fecha, hechos citados,
    por qué importa, enlace y las notas del ranking.
    """
    lines = [f"# IBBEX News Room · {rank.get('date')}", ""]
    gen = rank.get("generated_at")
    if gen:
        lines.append(f"_Generado {gen} · {len(rank.get('items') or [])} noticias_")
    for note in rank.get("ranking_notes") or []:
        lines.append(f"> {note}")
    lines.append("")
    for n, it in enumerate(rank.get("items") or [], 1):
        lines.append(f"## {n}. {it.get('title')}")
        meta = [f"**{it.get('source')}**"]
        for key in ("source_tier", "verification_status"):
            if it.get(key):
                meta.append(str(it[key]))
        if it.get("published_at"):
            meta.append(it["published_at"][:10])
        lines.append(" · ".join(meta))
        for label in it.get("labels") or []:
            lines.append(f"`{label}`")
        for fact in it.get("summary_facts") or []:
            lines.append(f"- {fact}")
        if it.get("why_relevant"):
            lines.append(f"_Por qué importa:_ {it['why_relevant']}")
        if it.get("url"):
            lines.append(f"[{it['url']}]({it['url']})")
        lines.append("")
    extra = rank.get("extra_sections") or []
    if extra:
        lines.append("---")
        lines.extend(extra)
    try:
        import ibbex_lifecycle
        notices_md = ibbex_lifecycle.format_notices_markdown(limit=10)
        if notices_md:
            lines.append("")
            lines.append("---")
            lines.append(notices_md.rstrip())
    except Exception:
        pass
    return "\n".join(lines).rstrip() + "\n"


def speech_text(briefing_data: dict, max_items: int = 6) -> str:
    """Texto plano para TTS: prosa del portal, sin markdown ni URLs.

    Cada noticia es un bloque (separado por línea en blanco) para que el
    reproductor pueda saltar de noticia en noticia con ⏮/⏭.
    """
    parts = [f"IBBEX News Room, edición del {speak_date(briefing_data.get('date'))}."]
    n = 0
    for items in (briefing_data.get("sections") or {}).values():
        for it in items:
            if n >= max_items:
                break
            n += 1
            title = speakable(it.get("title", "")).rstrip(".")
            source = it.get("source") or ""
            block = [f"{title}."]
            for p in (it.get("body") or [])[:2]:
                p = _strip_source_prefix(tts_clean(p), source)
                if p:
                    block.append(p)
            # La fuente se dice UNA vez, al final del bloque.
            if source:
                block.append(f"Fuente: {source}.")
            parts.append(" ".join(x for x in block if x))
    if n == 0:
        parts.append("Sin noticias nuevas en esta edición.")
    # Secciones extra: solo las que tienen contenido leíble (las viñetas con URL
    # y los símbolos no se leen bien en voz alta).
    for block in briefing_data.get("extra_sections") or []:
        head = block.splitlines()[0] if block else ""
        if "🎥" in head:
            parts.append("Videos nuevos de YouTube: sin canales configurados por ahora."
                         if "No hay canales" in block else "Videos nuevos de YouTube.")
        elif "💡" in head:
            repos = [ln.split(" – ")[0][2:] for ln in block.splitlines() if ln.startswith("- ")]
            if repos:
                parts.append(f"Proyectos nuevos en GitHub: {', '.join(repos[:5])}.")
        elif "🤖" in head:
            models = [ln.split(" – ")[0][2:] for ln in block.splitlines() if ln.startswith("- ")]
            if models:
                parts.append(f"Modelos destacados en Hugging Face: {', '.join(models[:3])}.")
    return "\n\n".join(parts)


def sync_news_context(report: dict, uid: str = "legacy_vaclav") -> dict:
    """Actualiza el contexto que usan los agentes del chat con el último briefing.

    Guarda en state["users"][uid]["news_conversation"]["last_briefing"] los
    artículos del portal IBBEX (mismo ranking que IBBEX), para que Alex, Maya,
    Jordan y Sam conversen sobre las noticias reales y no sobre uno viejo.
    Cada refresco reemplaza el contexto anterior y resetea el hilo de preguntas.
    """
    from datetime import datetime
    from state_manager import load_state, save_state

    state = load_state()
    user = state.setdefault("users", {}).setdefault(uid, {})
    prev = (user.get("news_conversation") or {}).get("last_briefing") or {}

    articles = []
    for i, it in enumerate(report.get("items") or []):
        summary = " ".join([it.get("dek") or "", *(it.get("body") or []),
                            *(it.get("summary_facts") or [])]).strip()
        articles.append({
            "index": i,
            "title": it.get("title"),
            "link": it.get("url"),
            "summary": summary[:600],
            # Detalle completo para que los agentes puedan profundizar.
            "dek": it.get("dek") or "",
            "body": it.get("body") or [],
            "facts": it.get("summary_facts") or [],
            "why": it.get("why_relevant") or "",
            "topic": it.get("topic_branch"),
            "source_tier": it.get("source_tier"),
            "published_at": it.get("published_at"),
            "source": it.get("source"),
        })

    user["news_conversation"] = {
        "last_briefing": {
            "date": datetime.now().isoformat(),
            "style": "ibbex_portal",
            "generated_at": report.get("generated_at"),
            "markdown": "",          # el portal se lee desde latest.json
            "articles": articles,
        },
        "history": [],               # un briefing nuevo = hilo nuevo
    }
    save_state(state)
    return {"ok": True, "articles": len(articles),
            "previous_articles": len(prev.get("articles") or []),
            "date": user["news_conversation"]["last_briefing"]["date"]}


def main(argv=None):
    """CLI: usa el entrypoint del núcleo con --prefs-dir por defecto."""
    if not _load():
        print(_import_error, file=sys.stderr)
        return 2
    from newsroom.__main__ import main as _main
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--prefs-dir" not in argv:
        argv += ["--prefs-dir", str(PREFS_DIR)]
    return _main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
