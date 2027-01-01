"""mixed-cage: niveles que se desbloquean y progreso que sobrevive al reinicio.

El estado vive en la sala (study_rooms.json), no en memoria: al cargar, resume()
deja abierto el primer nivel no hecho y el alumno sigue donde lo dejó.
La puerta es determinista: un nivel solo pasa si su patrón `comprueba` casa
con la salida real del terminal o con la respuesta del alumno.
"""
import json
import os
import pathlib
import re

LOCKED, OPEN, DONE = "locked", "abierto", "hecho"


def new_lesson(title, levels):
    """levels: [{cage, titulo, tarea, pista, revela, comprueba}] -> con estado."""
    out = []
    for n, lv in enumerate(levels, 1):
        lv = dict(lv)
        lv.update({"n": n, "estado": OPEN if n == 1 else LOCKED,
                   "intentos": 0, "nota_padre": None})
        out.append(lv)
    return {"title": title, "levels": out}


def resume(room):
    """Reanudación tras reinicio: el primer nivel no hecho queda abierto, los
    no hechos que vienen después locked (los hechos no se tocan). Devuelve el
    nivel abierto, o None si la lección terminó."""
    abierto = None
    for lv in room.get("lesson", {}).get("levels", []):
        if lv.get("estado") == DONE:
            continue
        if abierto is None:
            lv["estado"] = OPEN
            abierto = lv
        else:
            lv["estado"] = LOCKED
    return abierto


def open_level(room):
    for lv in room.get("lesson", {}).get("levels", []):
        if lv.get("estado") == OPEN:
            return lv
    return None


def pass_level(room, output, note=None):
    """Intento sobre el nivel abierto con la salida real. Devuelve (ok, mensaje)."""
    lv = open_level(room)
    if lv is None:
        return False, ("sin curso todavía" if not room.get("lesson", {}).get("levels")
                       else "lección terminada")
    lv["intentos"] = lv.get("intentos", 0) + 1
    pat = lv.get("comprueba") or ""
    if not pat:
        return False, "nivel sin comprueba: no se puede pasar"
    if not re.search(pat, output or "", re.MULTILINE | re.DOTALL):
        return False, "nivel %d sigue abierto: la salida no casa" % lv["n"]
    lv["estado"] = DONE
    lv["nota_padre"] = note
    niveles = room["lesson"]["levels"]
    sig = next((x for x in niveles[lv["n"]:] if x.get("estado") != DONE), None)
    if sig is None:
        return True, "nivel %d hecho; lección terminada" % lv["n"]
    sig["estado"] = OPEN
    return True, "nivel %d hecho; abierto el %d" % (lv["n"], sig["n"])


def digest(room):
    """Estado de la lección para inyectar en el contexto de cada asistente."""
    niveles = room.get("lesson", {}).get("levels", [])
    if not niveles:
        return "sin curso todavía (lo crea el arquitecto de la sala)"
    lv = open_level(room)
    hechos = [x["n"] for x in niveles if x.get("estado") == DONE]
    if lv is None:
        return "lección terminada"
    return "nivel %d/%d · jaula %s · hechos %s" % (
        lv["n"], len(niveles), lv.get("cage", "?"), hechos or "ninguno")


def set_lesson(room, levels, title=None):
    """El arquitecto fija el guion: niveles nuevos, primero abierto."""
    if title:
        room["lesson_title"] = str(title)[:120]
    room["lesson"] = new_lesson(room.get("lesson_title") or "lección", levels)
    return room["lesson"]


# Primera lección de la Shared cage (03.2 El bus): las tres lentes en 6 niveles.
# El arquitecto puede reemplazarla con set_lesson(); las rutas son las del repo
# cgAlpha en esta máquina.
_CG = "/home/vaclav/cgalpha-transform"

LECCION_032 = [
    {"cage": "lara", "titulo": "La anatomía, en Python",
     "tarea": "Abre %s/orchestration_bus/demo.py desde Python y muestra cada línea que "
              "define un método con su número delante (una por línea: número, espacio, línea)." % _CG,
     "pista": "enumerate(open(ruta).read().splitlines(), 1) te da número y texto; filtra las que contienen 'def '.",
     "explica": "demo.py es el bus de orquestación de cgAlpha: carga esquemas, deja que otros se "
                "suscriban y publica eventos. Saber en qué línea se define cada método es el índice "
                "del capítulo: lo primero para reconstruirlo sin perderse.",
     "comandos": ["open(ruta).read(): el archivo entero como texto.",
                  "splitlines(): una línea por elemento.",
                  "enumerate(texto, 1): cada línea con su número, empezando en 1.",
                  "if 'def ' in l: solo las que definen un método.",
                  "print(n, l): número, espacio, línea."],
     "revela": "for n, l in enumerate(open(ruta).read().splitlines(), 1):\n    if 'def ' in l: print(n, l)",
     "videos": [
         {"titulo": "Classes and Objects in Python | OOP in Python | Python for Beginners #lec85",
          "url": "https://www.youtube.com/watch?v=Gvm2Sg1rZek"},
         {"titulo": "Self and __init__() method in Python | Python Tutorials for Beginners #lec86",
          "url": "https://www.youtube.com/watch?v=G6Bd6tJ9ft0"},
         {"titulo": "Coding Exercise for Beginners in Python with solution | Exercise 26 | Python for Beginners #lec88",
          "url": "https://www.youtube.com/watch?v=cezNT43xmAY"},
         {"titulo": "Process, Analyze, and Transform Python Code with ASTs [PyCon DE & PyData 2026]",
          "url": "https://www.youtube.com/watch?v=f9ZWG9PT9pQ"},
     ],
     "comprueba": r"(?m)^40\b.*def publish"},
    {"cage": "lara", "titulo": "El contrato",
     "tarea": "Lee %s/contracts/meta/constitution.check.v1.yaml y muestra el valor de x-event-type." % _CG,
     "pista": "Busca la línea que contiene x-event-type y enseña lo que hay tras los dos puntos.",
     "explica": "El contrato es el pacto entre quien publica un evento y quien lo escucha: dice qué "
                "forma debe tener. x-event-type es su nombre interno, el que viaja dentro del evento.",
     "comandos": ["for l in open(ruta): recorre el YAML línea a línea.",
                  "if 'x-event-type' in l: se queda con esa línea.",
                  "l.split(':', 1)[1]: lo que va tras los dos puntos.",
                  ".strip(): sin espacios ni salto de línea."],
     "revela": "for l in open(ruta):\n    if 'x-event-type' in l: print(l.split(':', 1)[1].strip())",
     "comprueba": r"constitution\.check\.v1"},
    {"cage": "alice", "titulo": "La traza",
     "tarea": "Cuenta las líneas de %s/orchestration_bus/events.jsonl y escríbelo exactamente "
              "así: eventos: N" % _CG,
     "pista": "len(open(ruta).read().splitlines()) y un print con formato.",
     "explica": "Lo que corre deja huella: cada evento publicado se anota en events.jsonl. Contar "
                "sus líneas es medir lo que de verdad pasó, no lo que creemos que pasa.",
     "comandos": ["open(ruta).read(): todo el archivo.",
                  "splitlines(): una línea por evento.",
                  "len(...): cuántas son.",
                  "print('eventos:', n): el formato exacto que pide la tarea."],
     "revela": "print('eventos:', len(open(ruta).read().splitlines()))",
     "comprueba": r"(?m)^eventos: 3$"},
    {"cage": "alice", "titulo": "El sobre de 7 claves",
     "tarea": "Del primer evento de events.jsonl (cada línea es un JSON) imprime sus claves "
              "separadas por comas, en el orden del archivo.",
     "pista": "json.loads de la primera línea y ','.join(claves).",
     "explica": "Cada evento es un sobre con las mismas 7 claves: ese formato común es lo que "
                "permite validarlo y, más tarde, estrangular una pieza sin que el resto deje de hablar.",
     "comandos": ["readline(): solo la primera línea.",
                  "json.loads(l): texto JSON → diccionario.",
                  "list(d): sus claves, en el orden del archivo.",
                  "','.join(claves): unidas por comas."],
     "revela": "import json\ncl = list(json.loads(open(ruta).readline()))\nprint(','.join(cl))",
     "comprueba": r"event_id.*event_type.*schema_version.*ts_utc.*source_agent.*correlation_id.*payload"},
    {"cage": "lara", "titulo": "El mapa: el orden importa",
     "tarea": "Muestra, en el orden en que aparecen en demo.py, los nombres de los métodos "
              "de OrchestrationBus (solo el nombre).",
     "pista": "Recorre el archivo y guarda el nombre tras 'def ' hasta el paréntesis.",
     "explica": "El orden de los métodos cuenta la historia de la clase: primero se arranca, luego "
                "se cargan los datos, se conecta y al final se publica. Ese mapa es el índice del capítulo.",
     "comandos": ["re.findall(r'def (\\w+)', texto): todos los nombres de método.",
                  "' '.join(...): en una sola línea, en orden."],
     "revela": "import re\nprint(' '.join(re.findall(r'def (\\w+)', open(ruta).read())))",
     "comprueba": r"__init__.*_load_schemas.*subscribe.*publish"},
    {"cage": "jessy", "titulo": "Repásalo de una vez",
     "tarea": "Cierra el repaso en una línea, en este orden: el número de publish, el "
              "event-type del contrato y el recuento de eventos (40, constitution.check.v1, eventos: 3).",
     "pista": "Junta las tres respuestas con print.",
     "explica": "Cierre: tres hallazgos en una línea. Si sale, el capítulo entero está entendido; "
                "si no, vuelve al nivel que falla.",
     "comandos": ["print(a, b, c): muestra los tres valores separados por espacio."],
     "revela": "print(40, 'constitution.check.v1', 'eventos: 3')",
     "comprueba": r"40.*constitution\.check\.v1.*eventos: 3"},
]


# --- persistencia: misma convención que _save_rooms (tmp + replace) ---

def load(path):
    try:
        return json.loads(pathlib.Path(path).read_text())
    except (OSError, json.JSONDecodeError):
        return {"rooms": []}


def save(data, path):
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    os.replace(tmp, p)


# --- autocomprobación: simula un reinicio y reanuda ---

def _selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        store = pathlib.Path(td) / "study_rooms.json"
        levels = [
            {"cage": "jessy", "titulo": "anatomía", "comprueba": r"40:\s+def publish"},
            {"cage": "alice", "titulo": "traza", "comprueba": r"3 orchestration_bus/events.jsonl"},
            {"cage": "lara", "titulo": "mapa", "comprueba": r"_load_schemas.*subscribe.*publish"},
        ]
        sala = {"id": "sr-test", "name": "Shared cage", "type": "mixed-cage",
                "cages": ["lara", "alice", "jessy"], "lesson": new_lesson("03.2", levels)}
        save({"rooms": [sala]}, store)

        # reinicio 1: se recarga de disco y se reanuda
        sala = load(store)["rooms"][0]
        assert resume(sala)["n"] == 1
        # la puerta no deja saltar ni pasar con salida que no casa
        assert pass_level(sala, "39:    def subscribe")[0] is False
        assert pass_level(sala, "40:    def publish")[0] is True
        assert open_level(sala)["n"] == 2
        assert digest(sala).startswith("nivel 2/3")
        save({"rooms": [sala]}, store)

        # reinicio 2: sigue en el nivel 2, no vuelve al 1
        sala = load(store)["rooms"][0]
        assert resume(sala)["n"] == 2
        assert sala["lesson"]["levels"][0]["estado"] == DONE
        assert pass_level(sala, "4 orchestration_bus/events.jsonl")[0] is False
        assert pass_level(sala, "3 orchestration_bus/events.jsonl")[0] is True
        save({"rooms": [sala]}, store)

        # reinicio 3: nivel 3 abierto; cerrar la lección
        sala = load(store)["rooms"][0]
        assert resume(sala)["n"] == 3
        ok, msg = pass_level(sala, "class Bus:\n    _load_schemas()\n    subscribe()\n    publish()")
        assert ok and "terminada" in msg, msg
        save({"rooms": [sala]}, store)
        sala = load(store)["rooms"][0]
        assert resume(sala) is None
        assert digest(sala) == "lección terminada"
        print("selftest ok: 3 reinicios, reanuda donde terminó, la puerta no se salta")


if __name__ == "__main__":
    _selftest()
