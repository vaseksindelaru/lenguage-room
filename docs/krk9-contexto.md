# Contexto de KRK-9 (traspaso)

Documento generado el 2026-12-20 para el proyecto krk9 del propio KRK-9.

## Qué es
KRK-9 es la app personal de Vaclav: un dashboard de salas con barra de navegación común,
hecha con Python (aiohttp) + HTML/JS sin bundler. Es la antesala de wiki-llm
(wiki-llm se creará a partir de ella); Library comparte almacén y estructura con wiki-llm.

## Dónde vive
- Código: /home/vaclav/discord-english-room (git, origin lenguage-room.git)
- Servidor: ./venv/bin/python audio_server.py en http://localhost:8081
- Datos: ~/.english-bot/ (state.json, ideas_store.json, radio.json, charts_cache.json,
  assistant_state.json, ibbex-news/, gcalendar/, gdrive/, krk9_challenges.json,
  krk9_decisions.jsonl, harness/)
- Library / wiki-llm: /home/vaclav/wiki-llm (raw/ sources/ concepts/ ideas/ themes/ book/
  index.jsonl cross-wiki-links.jsonl)
- IBBEX: ~/artur-projects/ibbex (constitution v0.3, decisions/journal.md, docs/cases/)

## Arquitectura
- audio_server.py registra las rutas de cada módulo.
- Páginas HTML + JS: entry_page.html (inicio/workspaces), assistant_page.html (Puente),
  projects_page.html, news_page.html, charts_page.html, radio_page.html,
  library_page.html, calendar_page.html, mail_page.html, widgets_page.html.
- static/nav.js (barra y dock: campana, corneta, ocultar) y static/nav_submenu.js.
- Stores JSON por módulo: assistant_store, library_store, radio_store, ideas_store, state_manager.
- Workspaces: inicio (localStorage) y noticias (~/.english-bot/ibbex-news/workspaces/<room_id>/).
- Widgets de escritorio en static/krk9_widgets.js (radio, mercado, notificaciones, loro),
  movibles, configurables en /widgets.

## El asistente (loro KRK-9)
- /assistant: chat, reunión, memoria, recados, ajustes.
- Motor LLM (llm_client.py): ahora subq-savant-1.4 primero; respaldo Cerebras/Groq/OpenRouter/Ollama.
- Memoria duradera: hechos [[MEM: ...]] (máx. 30), compartidos entre sesiones.
- Varias sesiones de chat por usuario (barra de sesiones en el Puente).
- Reunión: section_agents.py (agentes ligeros por sección que reportan estado real),
  agents_routes.py (/api/agents/*), diario de decisiones, retos con fecha límite
  espejados a Google Calendar.
- Puente a Hermes (/hermes <texto>): hermes_bridge.py, perfil muse, modelo subq-savant-1.4,
  solo web/skills/todo/memory/session_search, SIN terminal ni edición de archivos.

## Convenciones
- Commits por fase y verificación con salida real.
- Sin bundler: HTML+JS directo, comprobado en el navegador.
- Nunca pegar secretos en el chat; claves en ficheros 600.

## Pendientes / límites
- Widgets y audio no sobreviven al cambio de página; el fondo musical sin cortes usa la
  ventana permanente /radio-bg (BroadcastChannel) y depende de que esté abierta.
- Sin canal de entrega de avisos (Telegram sin token; IBBEX en dry_run).
- Yahoo Finance limita peticiones por script (caché y cabeceras de navegador).
- OAuth en modo Testing: solo cuentas añadidas como usuarios de prueba.
- La barra de navegación desborda y necesita scroll horizontal.
- Los retos vencidos aún no avisan solos.

## Apps y material del usuario (para reconocerlos al nombrarlos)
- **estudio-cgalpha cap.03.2** = la app web de estudio del libro CGAlpha hecha por Hermes:
  /home/vaclav/dossiers/03.2/estudio.html (abrir con #capitulo si se pide un capítulo).
  Repasa el libro capítulo a capítulo; las consultas se hacen con
  `hermes --profile cgalpha --continue lila1`.
- **Cualquier capítulo**: «abre estudio-cgalpha cap.NN.N» abre dossiers/NN.N/estudio.html si existe;
  «repasa cgalpha-transform» resume el libro (32 capítulos en wiki_llm/book/chapters).
- **Generar la app de un capítulo que falta**: «genera la app de estudio para el capítulo NN.N»
  ejecuta el método (METODO-ESTUDIO.md en ~/dossiers/): `dossier-cgalpha NN.N` (si no hay dossier)
  y `estudiar-cgalpha --build NN.N`. El generador compone con lo que hay; GUIA.md, enlaces.md,
  diagrama.svg y python.md se escriben a mano con evidencia del capítulo, nunca se inventan.
- **lila1** = sesión larga de Hermes (perfil cgalpha, DeepSeek) para la revisión del libro
  CGAlpha y el puesto de trabajo. Su historial está en
  ~/.hermes/profiles/cgalpha/state.db (tablas sessions y messages); se puede leer, no se
  duplica aquí. Material del capítulo: INDICE.md, GUIA.md, enlaces.md, extractos/, python.md.
- **Libro CGAlpha → NAF**: /home/vaclav/cgalpha-transform/wiki_llm/book/chapters (33 capítulos).
- **el puente** = el Puente de mando (/assistant) y, al hablar de código, el puente de
  desarrollo (/dev → Hermes dentro de una jaula bwrap que solo puede escribir en el repo).

## Próxima etapa
El asistente pasa de mecánico a orquestador: conoce cada sección, propone decisiones y
retos, y ejecuta solo lo reversible con permiso.
