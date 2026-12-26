# KRK-9: por qué existe y hacia dónde va

## 1. Qué es

KRK-9 (discord-english-room/, servido en http://localhost:8081) empezó siendo
un bot de Discord para practicar inglés con asistentes de conversación. Hoy es
una aplicación web propia con: salas de estudio, biblioteca, radio, noticias,
correo, proyectos, ideas, gráficas, un asistente por sección y varios puentes
hacia Hermes.

## 2. Por qué existe

- **Aprender inglés y alemán con más facilidad.** Las conversaciones con los
  asistentes ya lo cumplen. Es el único propósito real de KRK-9 además del
  siguiente.
- **Ser la antesala de cgAlpha.** KRK-9 es antesala de la GUI de cgAlpha y de
  wiki-cgAlpha, y sirve como plan de diseño de wiki-llm (aprende idioma,
  recolecta tus datos, crea tu harness con wiki-llm).
- **Más adelante: comercializarse.** Objetivo actual número 1 es el proyecto
  cgAlpha; la comercialización queda para después y no debe dictar las
  decisiones de hoy (interfaces limpias ahora = vendible después).

## 3. Qué tiene dentro (mapa)

- Salas de estudio (study_routes.py, study_page.html): especialidades que
  combinan ramas (cgAlpha, Python, material propio, sandbox), con curso,
  asistente, arquitecto con constitución propia, terminal, vídeo, progreso.
- Asistentes por sección (section_agents.py, agents_routes.py) y el asistente
  de KRK-9 (krk9_assistant.py).
- Puentes a Hermes (hermes_bridge.py, ibbex_bridge.py): KRK-9 llama a una sesión
  concreta de Hermes y espera su respuesta.
- Biblioteca (library_store.py, library_routes.py): comparte estructura con
  wiki-llm (/home/vaclav/wiki-llm): raw, sources, concepts, ideas, themes, book
  + index.jsonl + cross-wiki-links.jsonl.
- Ideas y proyectos (ideas_store.py, ideas_routes.py), gráficas
  (charts_routes.py), radio (radio_store.py, radio_routes.py), noticias
  (news_room.py), correo (mail_routes.py), y las dos listas de mensajes con sus
  avisos (krk9_notify.py).
- Estado y memoria: state_manager.py (state.json) y assistant_store.py.

## 4. Dónde vive la información

- Estado de la app: /home/vaclav/.english-bot/*.json (state.json,
  study_rooms.json, study_builtin.json, study_constitutions.json, ideas_store.json,
  radio.json, notify.json ...). Se escriben con fichero temporal + os.replace
  (escritura atómica): un apagón no deja un JSON a medias.
- Avisos y mensajes: /home/vaclav/.english-bot/krk9/messages/cgalpha.jsonl y
  notify.json.
- Sesiones de Hermes: /home/vaclav/.hermes/profiles/*/sessions/.
- Código y documentos: /home/vaclav/discord-english-room (git: vaseksindelaru/lenguage-room).
- Vídeos de estudio: /home/vaclav/.english-bot/study_videos (montado desde pcB).
- Documentos de proyecto: proyectos/ (este árbol), con una carpeta por proyecto.

Ver krk9-respaldo.md para el respaldo automático.

## 5. Hacia dónde va

- Casi todas las salas dedicadas a entender cgAlpha: el estado actual y su
  transformación a NAF, con lila1 como eslabón entre las secciones de cgAlpha y
  los temas de cada sala (ver ../cgalpha/lila1-y-salas-de-estudio.md).
- Un pequeño porcentaje de salas para otras materias e idiomas.
- Reconstruir programas complejos hechos con vibe-coding sección por sección,
  cada una independiente de los apagones de las demás.
- Un botón del dashboard dedicado solo al backend de KRK-9, con su propio
  asistente.

## 6. Los dos libros

La redacción va en dos libros: el de cgAlpha -> NAF
(/home/vaclav/cgalpha-transform/wiki_llm/book) y el de KRK-9. La lógica de
comunicación entre agentes (lila1 <-> asistente de la sala X) se documentará en
ellos después de que se aplique y se compruebe.
