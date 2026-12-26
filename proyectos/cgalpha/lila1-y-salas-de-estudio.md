# lila1 y las salas de estudio: puente entre cgAlpha y el aprendizaje

Estado: DISEÑO (conversación de 2026-12-25). Aún no hay código; este documento es
la decisión acordada antes de empezar.

## 1. El problema

Las salas de estudio de KRK-9 explican cgAlpha (el estado actual y su
transformación a NAF) a un alumno concreto. El asistente de cada sala sabe
adaptar el nivel, pero no es un experto profundo en el programa cgAlpha. Lila,
en cambio, es quien mejor conoce cgAlpha: ya tiene su lugar en la propia GUI del
programa y su Design Session Host (design-session/) en
/home/vaclav/cgalpha-transform/.

La idea: que el asistente de cada sala converse con un experto lila1 que
entiende el contexto (prompt + constitución) de esa sala y le dé información
concreta y técnica; el asistente de la sala la traduce a un lenguaje menos
complejo para el alumno.

lila1 también es el eslabón entre las secciones de cgAlpha (que queremos que
sean módulos independientes unos de otros, para que los apagones de una no
tumben las demás) y los temas concretos de las salas de estudio.

## 2. Decisión de arquitectura

NO se lanza `hermes --profile cgalpha --lila1` por cada consulta.

Motivos:
- Hoy no existe un agente lila1 en ese perfil (Lila es el Design Session Host,
  no una sesión de Hermes). Habría que crearlo.
- Una sesión de Hermes solo la puede usar un proceso a la vez
  (SESSION_NOT_OWNED, visto con `voz` el 2026-12-25). Si varias salas llaman a
  la misma sesión en paralelo, todas menos una fallan.

Se acordó: **una sesión por sala** (`lila1-<sala>`), y solo si una sala se parte
por ramas con contenido distinto, `lila1-<sala>-<rama>`. Nunca una lila1 global
compartida.

## 3. El endpoint (núcleo del diseño)

Un endpoint en el servidor de KRK-9 (audio_server.py / study_routes.py) o un
pequeño servicio aparte:

    POST /api/study/lila
    recibe:  {sala, rama, pregunta, contexto}
    devuelve: {respuesta, fuentes}

- `sala`: id de la sala (p. ej. "python", "cgalpha", "sr-82dcf2ef").
- `rama`: índice de la rama de la sala (0 = la primera).
- `pregunta`: lo que el asistente de la sala quiere saber, en técnico.
- `contexto`: prompt de la sala + constitución de la sala (+ las fuentes que
  el asistente quiera adjuntar).
- `respuesta`: texto técnico de lila1.
- `fuentes`: lista de citas verificables (ruta:línea, capítulo del libro,
  entrada de state.db, documento de NAF).

**Cola interna**: si hay varias salas pidiendo a la vez, las peticiones se
encolan y se atienden de una en una (por sesión; salas distintas pueden ir en
paralelo). Cada entrada de la cola lleva su sala, para que una sala que habla
mucho no deje sin turno a las demás (turnos por sala, no una cola única FIFO).

## 4. Flujo de una pregunta

1. El asistente de la sala arma el contexto: pregunta + constitución + fuentes
   que lila1 debe consultar.
2. lila1 responde en técnico, con fuentes.
3. El asistente de la sala lo traduce a lenguaje sencillo y se lo da al alumno.
4. El alumno solo ve la versión adaptada; si la pide, ve también la técnica.

La traducción la hace el asistente de la sala, no lila1: así se ajusta a cada
alumno sin tocar a lila1.

## 4.1 La calidad de lila1 está en lo que consulta, no en su «personalidad»

Un experto que cita se puede verificar; uno que improvisa no. Por eso:

- lila1 responde con fuentes del repo cgalpha-transform (ruta:línea),
  state.db y los documentos de NAF. No responde de memoria.
- Toda respuesta termina con un reporte de fuentes: cada cita y qué afirma.
- Si algo no está en las fuentes que puede leer, lo dice («esto no está en
  AGENTS.md, no lo voy a inventar») en vez de rellenarlo.
- El asistente de la sala cita a lila1 como su fuente principal y no la
  contradice al traducir.

## 5. Documento fundacional de lila1

Cada lila1 lleva su propio documento fundacional (como el arquitecto de las
salas, en study_constitutions.json):

- qué materia cubre la sala,
- qué ramas tiene,
- de qué parte de cgAlpha habla,
- qué puede y qué no puede hacer: solo lectura y explicación; **sin
  reescritura de código**.
- qué fuentes debe citar.

## 6. Poder de escritura: mínimo

lila1 NO edita código. Su única vía de escritura, si algún día hace falta, será
a través de sandboxes o de puentes de los casos menos peligrosos, parecidos al
puente del asistente de KRK-9 (hermes_bridge.py). Herramientas de lila1: lectura
del repo cgalpha-transform, wiki_llm, state.db y los documentos de NAF.

## 7. Reparto de las salas

- Casi todas las salas: entendimiento de cgAlpha (estado actual y
  transformación a NAF).
- Un pequeño porcentaje: otras materias de estudio.
- KRK-9 es antesala de la GUI de cgAlpha y de wiki-cgAlpha; sirve como plan de
  diseño de wiki-llm.
- Los únicos propósitos reales de KRK-9 además de eso: aprender inglés y alemán
  más fácilmente (las conversaciones con asistentes ya lo cumplen) y, más
  adelante, poder comercializarse. Objetivo actual número 1: el proyecto
  cgAlpha.
- Una sala no mezcla propósitos: o enseña cgAlpha o enseña idiomas. lila1 solo
  aparece donde hay cgAlpha.

## 8. Coste y mantenimiento

Una sesión por sala crece con el tiempo. Hay que poder borrar o regenerar la
sesión de una sala desde su panel (como ya se hace con la constitución).

## 9. Primer paso verificable

1. Crear `lila1-python` con su documento fundacional.
2. Puente de solo lectura (endpoint con cola de un elemento).
3. Probar una pregunta de ida y vuelta: lila1 responde, el asistente traduce.
4. Si funciona, replicarlo al resto de salas.

Antes de tocar código: escribir el documento fundacional de lila1 y revisarlo
con el Operador.

## 11. Implementado (2026-12-26)

- Perfil lila: sesión `lila1-cgalpha` en el perfil `cgalpha` de Hermes
  (session_id 20261226_014612_200808).
- Documento fundacional: `study_constitutions.json` → `lila1__cgalpha`
  (fuente: proyectos/cgalpha/lila1-constitucion.md).
- Puente en el servidor (study_routes.py): `ask_lila(question, session_name)`
  con la cola interna (un lock por sesión; salas distintas en paralelo) y, en
  `/api/study/chat`, si la sala es `cgalpha` el asistente pregunta primero a
  lila1 y traduce su respuesta. La respuesta lleva `lila` (bool) y
  `lila_error`. Si lila1 falla, el asistente responde solo (nunca rompe el chat).
- Herramientas de lila1: `file,web` (lectura). Nunca `terminal`.
- Modelo: subq (subq-savant-1.4, proveedor custom) es el predeterminado del
  perfil cgalpha y también el de lila1 (`KRK9_LILA_MODEL`, por defecto "subq";
  vacío = el del perfil). Antes el perfil apuntaba a OpenRouter con
  baidu/ernie-5.5-flash-preview:free, que ya no existe.
- Verificado: chat de la sala cgalpha → `lila: true` con fuentes
  (AGENTS.md:35-36); dos peticiones simultáneas en la misma sala → ambas ok, sin
  SESSION_NOT_OWNED; sala python → `lila: false` (no le toca).
- `KRK9_LILA_ROOM`, `KRK9_LILA_PROFILE`, `KRK9_LILA_TIMEOUT` (240 s) ajustan.

## 12. Por qué esto sirve más allá de las salas

La misma lógica (experto con fuentes + traductor + algoritmo de comunicación
entre agentes) no es solo crear harnesses desde cero: también sirve para
reconstruir programas complejos hechos con vibe-coding, sección por sección,
con cada sección independiente de las demás.

La lógica de comunicación entre agentes (lila1 <-> asistente de la sala X) se
documentará en los dos libros (el de cgAlpha -> NAF y el de KRK-9) después de
que se aplique y se compruebe.
