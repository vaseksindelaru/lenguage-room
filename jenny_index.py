"""Índice tema→lección de las clases de Jenny, construido de sus subtítulos .vtt.

El corpus vive en ~/.english-bot/study_videos (jenny-NNN-<video>.en.vtt). El
índice guarda, por lección, los términos de cada minuto, y un índice inverso
término→(lección, minutos). Así una pregunta se busca por palabras y del disco
solo se leen los fragmentos que hacen falta.

Reconstruir: python3 build_jenny_index.py
"""
import json
import pathlib
import re
import time

VIDEOS = pathlib.Path.home() / ".english-bot" / "study_videos"
INDEX = pathlib.Path.home() / ".english-bot" / "jenny_index.json"

# Palabras vacías del inglés y muletillas de la transcripción automática.
STOP = set("""a about after again all also am an and any are as at be because been before being
but by can could did do does doing done down each even every few for from get gets go going got
had has have having he her here hers him his how i if in into is it its just know let like
make many may me more most much must my no not now of off on once one only or other our out
over own really right said same say see she should so some something such take than that the
their them then there these they thing think this those through to too up us use used very
want was way we well were what when where which while who why will with would yeah yes you
your ok okay gonna wanna kind sort lot little big good great nice actually basically exactly
mean means example examples first second next last line code""".split())


def parse_vtt(path):
    """Frases del .vtt como [(segundos, texto)]."""
    out, t = [], 0.0
    for line in pathlib.Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"(\d+):(\d+):(\d+)[.,](\d+)\s*-->", line)
        if m:
            h, mi, s, ms = m.groups()
            t = int(h) * 3600 + int(mi) * 60 + int(s) + int(ms) / 1000
            continue
        line = re.sub(r"<[^>]+>", "", line).strip()
        if line and not line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE", "STYLE")):
            # el vtt repite la misma frase en varias entradas seguidas
            if not out or out[-1][1] != line:
                out.append((t, line))
    return out


def tokens(text):
    """Palabras con contenido, en minúsculas (fuera las vacías y lo muy corto)."""
    return [w for w in re.findall(r"[a-z][a-z0-9_]*", text.lower())
            if len(w) >= 3 and w not in STOP]


def _lesson_vtts(store):
    """{lección: vtt} - se prefiere el .en.vtt al .en-orig."""
    best = {}
    for p in sorted(pathlib.Path(store).glob("jenny-*.vtt")):
        m = re.match(r"(jenny-\d+)", p.name)
        if not m:
            continue
        key = m.group(1)
        if p.name.endswith(".en.vtt") or key not in best:
            best[key] = p
    return best


def build(store=None, out=None):
    """Reconstruye el índice desde el corpus. Devuelve un resumen."""
    store, out = pathlib.Path(store or VIDEOS), pathlib.Path(out or INDEX)
    lessons, terms = {}, {}
    for key, vtt in _lesson_vtts(store).items():
        minutes = {}
        for sec, text in parse_vtt(vtt):
            minutes.setdefault(int(sec // 60), []).extend(tokens(text))
        minutes = {m: sorted(set(ts)) for m, ts in minutes.items() if ts}
        lessons[key] = {"vtt": vtt.name, "minutes": {str(m): ts for m, ts in minutes.items()}}
        for m, ts in minutes.items():
            for tok in ts:
                terms.setdefault(tok, {}).setdefault(key, []).append(m)
    data = {"built": time.strftime("%Y-%m-%dT%H:%M:%S"), "lessons": lessons, "terms": terms}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return {"lessons": len(lessons), "terms": len(terms), "bytes": out.stat().st_size}


def load(index=None):
    return json.loads(pathlib.Path(index or INDEX).read_text(encoding="utf-8"))


def lookup(question, k=5, data=None):
    """Mejores (lección, minuto) para la pregunta, por solapamiento de términos."""
    data = data or load()
    hits = {}
    for tok in set(tokens(question)):
        for lesson, minutes in ((data.get("terms") or {}).get(tok) or {}).items():
            for m in minutes:
                key = (lesson, m)
                hits[key] = hits.get(key, 0) + 1
    ranked = sorted(hits.items(), key=lambda kv: (-kv[1], kv[0]))[:max(1, k)]
    return [{"lesson": lesson, "minute": m, "score": s} for (lesson, m), s in ranked]


def lesson_text(lesson, minute, span=1, data=None):
    """Texto del minuto (± span) de una lección, leído del vtt real."""
    data = data or load()
    meta = (data.get("lessons") or {}).get(lesson)
    if not meta:
        return ""
    lo, hi = minute - span, minute + span
    parts = []
    for sec, text in parse_vtt(VIDEOS / meta["vtt"]):
        if lo * 60 <= sec < (hi + 1) * 60:
            parts.append(f"[{int(sec // 60)}:{int(sec % 60):02d}] {text}")
    return " ".join(parts)[:1200]
