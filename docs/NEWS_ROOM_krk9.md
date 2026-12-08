# News Room de IBBEX y krk9

Guía completa de qué es el News Room y cómo funciona: arquitectura, scoring,
deduplicación, ranking, preferencias, contrato del JSON, prosa, secciones de
descubrimiento, rutas HTTP, puente krk9 → IBBEX, configuración del briefing,
persistencia, operación y límites conocidos.

Es autocontenida: cualquier LLM externo puede leerla sin contexto previo.

Documento canónico: `~/artur-projects/ibbex/docs/NEWS_ROOM.md` (en el repo del
núcleo). Esta copia se mantiene para tenerla al alcance desde krk9; si hay
divergencia, manda la del repo de IBBEX.

## Resumen en una frase

IBBEX tiene el núcleo determinista (`newsroom/`) que recoge, puntúa, deduplica
y rankea noticias de infraestructura de IA; krk9 es la interfaz que las
muestra, las lee en voz alta y las comenta con 4 agentes, y desde la que se
configuran los canales de YouTube, los videos de referencia y el paquete de
fuentes que se inyectan en cada edición.

## Puntos de entrada por tema

- Qué es y flujo de datos: §1-3 de `NEWS_ROOM.md`.
- Scoring y descarte: §5. Preferencias y like/dislike: §6.
- Topes y diversificación: §7. Contrato del JSON: §8.
- Prosa y descubrimiento (YouTube/GitHub/HF): §9-10.
- Rutas HTTP y puente krk9: §11-12.
- Configuración del briefing y persistencia: §13-14.
- Operación: §15.
- Manual de operación para un agente (recetas, comandos, comprobaciones): §16.
- Decisiones de diseño y límites: §17.
