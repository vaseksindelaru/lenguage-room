# Propuesta · sección para las 4 constituciones

No aplicada: los textos de las constituciones son del Operador. Esta sección (la 44, tras la 43
de «los interruptores a la vista») resume la fase 50 para pegar en las cuatro
(`~/.english-bot/study_constitutions.json`) cuando la revise.

---

## 44. Cage compartida (Shared cage) · una lección que salta entre las jaulas

Una sala puede ser de tipo «cage compartida» (`mixed-cage`): reúne las jaulas y una lección de
niveles que se desbloquean de uno en uno, como un videojuego.

- Cada nivel es de una jaula (lara · alice · jessy) y lleva su tarea, su pista y un `comprueba`
  determinista: el nivel solo se abre si la salida real del terminal casa con el patrón. Ningún
  asistente ni arquitecto lo salta.
- Solo el nivel abierto entra en el contexto del asistente: el siguiente no se spoilea.
- El estado vive en la sala: el alumno sigue donde lo dejó aunque el servidor se reinicie.
- El arquitecto de la sala fija el guion con `POST /api/study/rooms/{id}/lesson`; el terminal de
  la sala cuenta como intento (`POST .../lesson/attempt`); y el botón de redirección lleva
  siempre a la jaula del nivel abierto.
- La evaluación no se duplica: el nivel por materia lo siguen llevando los padres en cada jaula;
  la mixed-cage solo registra progreso de lección y recibe sus notas.
