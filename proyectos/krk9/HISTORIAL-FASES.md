# KRK-9 · la Sala de estudio · historial de fases

Fecha del documento: 2026-12-29 · repo `discord-english-room` · rama `main` · HEAD `ab18980`
(507 commits desde el principio).

## Qué es

La Sala de estudio es una app web local (http://localhost:8081/studying-room) con cuatro
"jaulas": lara's cage (AR49), alice's cage (Lila/cgalpha), jessy's cage (Jenny/python) y la
sala propia de lila1. Cada una tiene su constitución: el texto donde está escrito qué es,
qué sabe hacer y qué se le puede pedir. El alumno lee el curso, practica en el terminal,
recibe notas y se le mueve el nivel; el loro (`~/bin/krk9`) es la misma sala desde el
terminal.

## Cómo se hace una fase

Una fase es una capacidad real, no un plan:

1. Se elige un hueco de verdad (algo que la sala aún no sabe hacer).
2. Se implementa y se prueba de verdad (curl / python / node sobre datos reales o
   temporales; nunca los datos del alumno).
3. Se documenta como una sección numerada nueva en las cuatro constituciones
   (`~/.english-bot/study_constitutions.json`).
4. Se reinicia el servidor si toca backend y se sincroniza el respaldo.
5. Se pushea cuando el Operador dice «sí».

Casi todo se puede apagar con una variable `KRK9_...`; ninguna fase depende de otra pieza
encendida a la fuerza.

## Lo que la sala sabe hacer hoy (las 43 secciones de la constitución)

Las constituciones de lara's cage tienen 43 secciones; las otras salas, la misma
lista (lila1 va una sección por detrás: le faltan las 1-5, que son de otra clase).

| nº | sección |
|---|---|
| 1 | Por qué existe esta sala |
| 2 | Qué hay dentro (estado actual) |
| 3 | Cómo funciona la sala |
| 4 | Mi propósito como arquitecto |
| 5 | Mis limitaciones |
| 6 | El mecanismo compartido de consulta a los expertos |
| 7 | Las tareas del terminal |
| 8 | Las lecciones de repaso (tercera sala) |
| 9 | El Aula del dashboard |
| 10 | Repaso espaciado |
| 11 | Modo examen |
| 12 | Práctica oral multiidioma |
| 13 | Ajustes vivos |
| 14 | Interfaz multilingüe (ES · EN · DE) |
| 15 | Malla de expertos (un experto consulta a otro) |
| 16 | Apelación de notas |
| 17 | Reunión semanal |
| 18 | Arquitecto global y arquitecto de sala |
| 19 | Buzón de mensajes |
| 20 | Progreso (gamificación) |
| 21 | Nota ligera por tarea |
| 22 | Lecciones practicables |
| 23 | Diagnóstico |
| 24 | Versiones de una lección |
| 25 | El asistente mira la sala de estudio |
| 26 | Repetir después de mí (pronunciación) |
| 27 | Cuaderno de errores |
| 28 | Mi camino (historial) |
| 29 | Apuntar notas desde el terminal |
| 30 | La sesión de hoy |
| 31 | Buscar en la sala |
| 32 | Recolecta tus datos: exportar el perfil |
| 33 | Buscar desde el loro |
| 34 | El acta del día |
| 35 | Marcapáginas |
| 36 | Continuar donde lo dejaste |
| 37 | La palabra buscada, resaltada |
| 38 | Buscar varias palabras |
| 39 | El día y los marcapáginas desde el loro |
| 40 | El doctor mira el respaldo |
| 41 | De la búsqueda a la rama |
| 42 | Exportar también dudas y errores |
| 43 | Los interruptores a la vista |

## Las fases de esta serie

Las fases numeradas son las de la serie documentada (cada una se probó antes de decirlo).
La columna «sección» es la sección de la constitución que la describe; «-» quiere decir que
la fase no necesitó sección propia (o era consolidación). Los guiones en «commit» son fases
cuyos commits no se confirmaron en el registro de la sesión: están en `git log` con su
mensaje, pero no se citan hashes sin comprobarlos.

| fase | qué añadió | sección | commit |
|---|---|---|---|
| 21 | la nota ligera en la respuesta del loro + el help MCP del harnés | 21 | 3fdf83e, f9b4ea2 |
| 22 | el CLI `krk9` fusionado con la app (habla con ella por HTTP) | - | e055a42 |
| 23 | lecciones practicables: cada bloque de la lección se escribe como tarea | 22 | - |
| 24 | diagnóstico (/doctor): errores y avisos de los datos | 23 | - |
| 25 | versiones y diferencias de una lección | 24 | - |
| 26 | la fila de botones y las ventanas movibles (perfil, evaluar) | - | db1cc2d, fb34ff8 |
| 27 | repetir después de mí (pronunciación 0-100) | 26 | - |
| 28 | fase cerrada en 9255e8d (detalle perdido en una compactación) | - | 9255e8d |
| 29 | mi camino: el historial de notas con el nivel antes y después | 28 | f70ff88 |
| 30 | repetir cualquier párrafo del curso | - | e87b70e |
| 31 | la nota ligera a la vista, bajo la salida del terminal | - | 9d21508 |
| 32 | /nota <materia> [tema] <0-5> desde el terminal | 29 | 64c72e1 |
| 33 | repetir una línea del vídeo | - | 5304123 |
| 34 | consolidación: doctor + propuesta de la constitución de lila1 | - | (sin commit) |
| 35 | la sesión de hoy: qué estudiar ahora (/sesion) | 30 | 59ffbdb |
| 36 | buscar en la sala: lecciones, curso y dudas | 31 | 40ed722 |
| 37 | abrir una lección desde los resultados | (31) | 00c042f |
| 38 | recolecta tus datos: exportar el perfil (JSON y CSV) | 32 | 289e521 |
| 39 | /buscar desde el loro | 33 | a43db96 |
| 40 | el acta del día en el Aula | 34 | 6acf9e6 |
| 41 | marcapáginas por sala | 35 | c41840b |
| 42 | continuar donde lo dejaste | 36 | a522350 |
| 43 | la palabra buscada, resaltada | 37 | e8e2699 |
| 44 | buscar varias palabras (todas) o la frase entre comillas | 38 | f5ab74f |
| 45 | /hoy y /marcapaginas en el loro | 39 | 22610f4 |
| 46 | el doctor compara la app con su espejo de respaldo | 40 | 644971c |
| 47 | de la búsqueda a su rama | 41 | a12ffd0 |
| 48 | exportar también dudas y errores | 42 | 44cc748 |
| 49 | los interruptores a la vista | 43 | ab18980 |
| 50 | cage compartida (Shared cage): lección de niveles que se desbloquean entre las 3 jaulas, con progreso que sobrevive al reinicio | - | (sin commit) |

### Fase 50 · cage compartida (Shared cage) · 2026-12-31

Una sala nueva, tipo «cage compartida» (`type: mixed-cage`), donde la lección salta de jaula
en jaula (lara · alice · jessy) con niveles que se desbloquean de uno en uno, como un
videojuego. Piezas:

- `mixed_cage.py` (nuevo): niveles con estado (locked/abierto/hecho), la puerta determinista
  (`comprueba` contra la salida real; sin patrón que case no hay avance), `resume()` para
  seguir donde lo dejaste tras un reinicio, `digest()` para el contexto del asistente y la
  primera lección (03.2 El bus, 6 niveles). Autotest: `python3 mixed_cage.py`.
- `study_routes.py`: al crear la sala con `type: mixed-cage` se resuelven las jaulas y se
  carga la lección; GET/POST `/api/study/rooms/{id}/lesson` (mapa / guion del arquitecto),
  POST `.../lesson/attempt`; el terminal de la sala cuenta como intento; el digest y el
  nivel abierto van en el contexto del asistente; los niveles locked no se sirven (sin
  spoilers).
- `study_page.html`: mapa de niveles (✓ ▶ 🔒) + nivel abierto con su tarea y el botón de
  redirección a la jaula del nivel; se refresca al ejecutar en el terminal.
- `study_create_page.html`: el tipo de sala «🐦 Cage compartida» en el formulario.

Probado de verdad: selftest con 3 reinicios simulados; los 6 patrones de la primera lección
contra la salida real; API con una sala de prueba (creada y borrada después); y el terminal
desde la interfaz pasó el nivel 1 (✓ 1 ▶ 2). Falta documentarlo en las constituciones
(hay propuesta en `proyectos/krk9/propuesta-constitucion-mixed-cage.md`).

## Registro real (git log, los últimos 40 commits)

```
ab18980 2026-12-29 feat(study): los interruptores a la vista
44cc748 2026-12-29 feat(study): exportar tambien dudas y errores
a12ffd0 2026-12-29 feat(study): un resultado de curso lleva a su rama
644971c 2026-12-29 feat(doctor): el doctor compara la app con su espejo de respaldo
22610f4 2026-12-29 feat(study): /hoy y /marcapaginas en el loro
f5ab74f 2026-12-29 feat(study): buscar varias palabras - todas (AND) o la frase entre comillas
e8e2699 2026-12-29 feat(study): resaltar la palabra buscada en los resultados
a522350 2026-12-29 feat(study): continuar donde lo dejaste
c41840b 2026-12-29 feat(study): marcapaginas - donde te quedaste en el libro, por sala
6acf9e6 2026-12-29 feat(study): el acta del dia en el Aula
a43db96 2026-12-29 feat(study): buscar desde el loro - /buscar <palabra>
289e521 2026-12-29 feat(study): recolecta tus datos - exportar el perfil
00c042f 2026-12-28 feat(study): abrir una leccion desde los resultados de la busqueda
40ed722 2026-12-28 feat(study): buscar en la sala - lecciones, curso y dudas
e6abb3c 2026-12-28 feat(study): el icono de las salas pasa a 🎓
59ffbdb 2026-12-28 feat(study): la sesion de hoy - que estudiar ahora
5304123 2026-12-28 feat(study): repetir la linea de subtitulo desde el video
64c72e1 2026-12-28 feat(cli): /nota - apuntar una nota desde el terminal y mover el nivel
9d21508 2026-12-28 feat(study): la nota ligera a la vista en el terminal
e87b70e 2026-12-28 feat(study): repetir cualquier frase del curso
f70ff88 2026-12-28 feat(cage-classrooms): fase 29 - mi camino (historial)
9255e8d 2026-12-28 feat(cage-classrooms): fase 28 - cuaderno de errores
3ab706e 2026-12-28 feat(cage-classrooms): fase 27 - repetir despues de mi (pronunciacion)
fb34ff8 2026-12-28 feat(study): perfil y evaluar en la fila de botones; perfil como ventana movible
db1cc2d 2026-12-28 feat(assistant): fase 26 - el asistente mira la sala de estudio
06d81b7 2026-12-28 feat(cage-classrooms): fase 25 - versiones de una leccion
300880f 2026-12-28 feat(cage-classrooms): fase 24 - diagnostico
647863b 2026-12-28 feat(cage-classrooms): fase 23 - lecciones practicables
e055a42 2026-12-28 feat(cli): fase 22 - fusion del CLI krk9 con la app
f9b4ea2 2026-12-28 docs(harness): MCP en el help de KRK-9
3fdf83e 2026-12-28 feat(cage-classrooms): fase 21 - nota ligera por tarea
536b7fd 2026-12-28 feat(cage-classrooms): fase 20 - progreso (gamificacion)
e6c108b 2026-12-28 feat(cage-classrooms): fase 19 - buzon de mensajes
8673963 2026-12-28 feat(cage-classrooms): fase 18 - arquitecto global
677b16c 2026-12-28 feat(cage-classrooms): fase 17 - reunion semanal con agenda
a646de9 2026-12-28 feat(cage-classrooms): fase 16 - apelacion de notas
668fc9c 2026-12-28 feat(cage-classrooms): fase 15 - malla de expertos (un experto consulta a otro)
184806a 2026-12-28 feat(cage-classrooms): fase 14 - interfaz multilingue es/en/de
3b7d5c7 2026-12-28 feat(cage-classrooms): fase 13 - conversacion persistente del arquitecto
9996584 2026-12-28 feat(cage-classrooms): fase 12 - ajustes vivos del ecosistema
```

## Qué queda

- La comprobación visual de la interfaz (en esta sesión no hubo navegador: lo de las
  últimas fases está probado por API, sintaxis y HTTP 200, no por la pantalla).
- Las secciones 1-5 de la constitución de lila1: hay una propuesta escrita en
  `design-session/notes-inbox/propuesta-constitucion-lila1.md`, sin aplicar.
- Un examen generado desde el cuaderno de errores.
