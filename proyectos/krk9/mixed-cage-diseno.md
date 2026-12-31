# mixed-cage · diseño (Shared cage)

Estado: implementado (2026-12-31): `mixed_cage.py` + API + mapa en la UI; ver
`HISTORIAL-FASES.md` (fase 50) y `propuesta-constitucion-mixed-cage.md`.
Sala: «Shared cage» 🐦 (se distingue de las jaulas individuales 🎓) · clave interna: mixed-cage.

## 1. Idea

Una sola sala de estudio donde la lección salta de jaula en jaula
(lara · alice · jessy), con un mapa de niveles que se van desbloqueando
como en un videojuego: solo el nivel ABIERTO está visible; el siguiente
se abre cuando el anterior se pasa de verdad.

En cada nivel el alumno cumple una tarea en la jaula que le toca, con las
herramientas de esa jaula (terminal python, guía de lectura, cgAlpha por
terminal, el bus, curso CTF) y el padre LLM de esa jaula evalúa.

## 2. Datos de la sala

    {
      "id": "sr-xxxxxxxx",
      "name": "Shared cage",
      "type": "mixed-cage",              // nuevo tipo: cage compartida
      "cages": ["lara", "alice", "jessy"],
      "lesson": {
        "title": "03.2 · El bus, de jaula en jaula",
        "levels": [ ...ver 3... ]
      }
    }

`cages` fija el reparto: cada nivel declara qué jaula lo atiende.
El mapeo de lentes no se repite: lara = reconstrucción (ar48),
alice = estado real (lila), jessy = python (jenny).

## 3. Nivel

    {
      "n": 3,
      "cage": "jessy",
      "titulo": "Publicar en Python",
      "tarea": "Escribe un evento y publícalo en el bus.",
      "pista": "Mira publish() en demo.py: qué recibe.",
      "revela": "bus.publish({...}) con los campos required del contrato.",
      "comprueba": "event_type.*oracle.signal.detected",
      "estado": "locked",               // locked | abierto | hecho
      "nota_padre": null,               // la escribe el padre al evaluar
      "intentos": 0
    }

- `comprueba` es una comprobación determinista (patrón sobre la salida
  del terminal o la respuesta del alumno). Es la PUERTA: ningún LLM la
  puede saltar.
- `revela` solo se enseña si el alumno insiste o se rinde.

## 4. Desbloqueo (regla de juego)

- Al empezar: nivel 1 = abierto, resto = locked.
- Un nivel pasa a `hecho` SOLO cuando casa `comprueba`.
- Al pasar: el siguiente pasa a `abierto`. Uno a uno, en orden.
- Repetir un nivel hecho está permitido (practicar de nuevo) pero no
  desbloquea nada extra.
- No hay desbloqueo manual, ni por verdicto del asistente, ni por el
  arquitecto en caliente.
- El mapa muestra: ✓ hecho · ▶ abierto · 🔒 locked.

## 5. Evaluación del alumno

Dos registros, nunca uno solo:

1. Nivel por materia (lento): lo siguen llevando los TRES padres en
   sus jaulas. Vive en el perfil global (/api/study/profile). La
   mixed-cage no lo escribe.
2. Progreso de lección (rápido): estado de niveles, intentos, último
   error. Vive en el store de la sala.

Por nivel, dos capas:

- Puerta determinista: marca `hecho` (ver 4).
- Nota del padre: al pasar, el padre de esa jaula escribe una nota
  corta (qué hiciste bien, qué falló) → cuaderno de dudas/errores e
  historial del perfil, como hoy.

Marcador: se reusan racha, aciertos/intentos y última nota. Al cerrar
la lección: informe final por materia (niveles practicados, notas,
nivel antes/después).

## 6. Contexto entre jaulas (lo que evita el laberinto)

Cada chat recuerda solo sus últimos 12 mensajes, así que la mixed-cage
inyecta en el contexto de cada asistente:

- el digest del estado: "nivel 3/7 · jessy · anterior: alice comprobó
  3 líneas en events.jsonl · error abierto: ValidationError",
- SOLO el nivel abierto (título, tarea, pista) - nada del siguiente,
  para no spoilear,
- el perfil del alumno (_learner_context) como siempre.

El arquitecto de la sala puede editar el digest y el guion de niveles.

## 7. UI

- Franja-mapa de niveles en la sala (chips ✓ ▶ 🔒, el abierto resaltado).
- Botón de redirección SIEMPRE visible: "ir a la jaula de este nivel"
  → abre study_page de esa jaula con el nivel en contexto.
- En cada jaula: el nivel abierto arriba (tarea + terminal).
- Cerrar nivel → vuelta al mapa con el siguiente abierto.
- Cerrar lección → informe final.

## 8. Reglas duras

- Sin patrón, sin avance. Ni el asistente ni el arquitecto saltan la puerta.
- La mixed-cage no escribe niveles: solo progreso de lección y notas.
- Las jaulas que no atienden un nivel no opinan de ese nivel.
- Repetir no penaliza el nivel, solo queda registrado.
- Un solo perfil: el Perfil de cualquier cage es el mismo.

## 9. Primera lección (ejemplo): 03.2 El bus

1. jessy · Leer la anatomía en Python - `grep -n 'def ' demo.py`
   comprueba: `40:    def publish`
2. jessy · El contrato - comprueba: `constitution.check.v1`
3. alice · El estado real de la traza - `wc -l events.jsonl`
   comprueba: `3 orchestration_bus/events.jsonl`
4. alice · Las 7 claves del sobre - comprueba: `event_id.*event_type.*payload`
5. lara · Reconstruir el mapa - comprueba: `_load_schemas.*subscribe.*publish`
6. lara · ¿Por qué este orden? - respuesta razonada, comprueba: `contrato.*antes|antes.*contrato`
7. final · Explicarlo de una vez - la atiende la jaula que elijas;
   comprueba: `valid.*persist`

Cada jaula usa sus herramientas: jessy el terminal python, alice el bus
real, lara la guía de lectura y el mapa del curso CTF.

## 10. Persistencia y reanudación (sobrevive al reinicio)

Implementado en `mixed_cage.py` (raíz del repo).

- El estado de la lección vive EN LA SALA (study_rooms.json), no en memoria:
  si el servidor se reinicia a mitad de lección, el alumno sigue donde lo dejó.
- Escritura como el resto de stores: archivo tmp + os.replace (nunca a medias).
- Al cargar se llama `resume(sala)`: el primer nivel no hecho queda abierto,
  los no hechos de después locked, y los hechos no se tocan. Un solo nivel
  abierto siempre.
- La puerta compara `comprueba` con la salida real usando
  re.MULTILINE | re.DOTALL: una respuesta en varias líneas también casa
  (el orden de las palabras clave importa, el salto de línea no).
- `digest(sala)` da la línea que se inyecta en el contexto de cada asistente
  ("nivel 2/3 · jaula alice · hechos [1]").
- Autocomprobación con store temporal (nunca los datos reales del alumno):

      python3 mixed_cage.py

  simula 3 reinicios: reanuda en el nivel correcto, rechaza saltos y salidas
  que no casan, y cierra la lección.

## 11. Qué no cambia

- Los padres y sus jaulas: siguen evaluando igual.
- El perfil del alumno: sigue siendo único.
- Los cursos CTF existentes: la mixed-cage puede citarlos, no los altera.

## 12. Instrucciones para el arquitecto de la mixed-cage

Las siguientes lecciones de Shared cage las diseña el arquitecto de esta sala.
Lo que puede decidir y lo que no:

### Qué decide
- El guion: cuántos niveles, qué jaula atiende cada uno, títulos, tareas,
  pistas, revela y comprueba.
- El orden y el reparto entre lara / alice / jessy.
- El digest de contexto que se inyecta a los asistentes.

### Qué NO puede romper
- La puerta determinista: todo nivel lleva `comprueba` y se pasa solo
  si casa. Nunca un nivel "a mano" o "por verdicto del asistente".
- Un nivel, una jaula. La jaula debe tener las herramientas para
  resolverlo (terminal python, guía, cgAlpha por terminal, el bus, CTF).
- Desbloqueo secuencial y sin spoilers: el siguiente nivel no entra
  en contexto hasta estar abierto.
- La mixed-cage no escribe niveles: solo progreso de lección y notas.
- No toca los cursos CTF existentes ni el perfil del alumno.

### Cómo escribir `comprueba`
- Patrón corto y anclado a la salida REAL del comando, probado antes
  en la jaula real.
- Preferir la línea que valida el curso (p.ej. `40:    def publish`)
  a algo genérico (`publish`).
- Que no case por accidente: si un eco de la pista ya casaría, el
  nivel se pasa solo - no vale.
- Escapar lo que sea regex (`.`, `(`, `[`).
- Si el nivel pide razonamiento (no comando), comprobar palabras
  clave obligatorias que solo aparecen si se ha razonado de verdad.

### Checklist antes de publicar una lección
- [ ] nivel 1 abierto y el resto locked al crear la sala
- [ ] cada nivel tiene `cage` válida de `cages`
- [ ] cada `comprueba` probado en su jaula con la salida real
- [ ] `revela` no contiene respuestas de niveles posteriores
- [ ] 5-7 niveles por lección (atención sostenible)
- [ ] el último nivel cierra la lección (sirve de repaso de las 3 lentes)
- [ ] el digest menciona jaula anterior, último error y pasos hechos

### Plantilla de nivel

    { "n": 1, "cage": "jessy", "titulo": "", "tarea": "",
      "pista": "", "revela": "", "comprueba": "", "estado": "abierto" }

## 13. Fases

1. Esquema + store de la sala mixed-cage (room, niveles, estados).
2. Mapa de niveles + botón de redirección en la UI.
3. Digest de estado en el contexto de los asistentes.
4. Primera lección (03.2) escrita como levels.
5. Informe final + pruebas con stores temporales.
