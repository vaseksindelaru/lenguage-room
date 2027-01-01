# Fronteras entre las jaulas (enrutador de tareas)

Regla que usa el arquitecto de la Shared cage al repartir los niveles de una lección.
Cada nivel va a UNA jaula: la que enseña el por qué de la tarea.

- jessy's cage (Python · Jenny): buscar en los vídeos de Jenny la parte que muestra la
  problemática y añadir ejemplos y explicaciones con sabor a cgAlpha.
- alice's cage (cgAlpha · Lila): el estado actual que realmente corre. Se abraza el
  programa que funciona y se estrangula poco a poco sin que deje de respirar.
- lara's cage (material propio · AR49): los capítulos del libro que describen lo que YA
  se ha aplicado dentro de cgalpha-transform.

Enrutador:

1. ¿La tarea trata del problema tal como se cuenta en un vídeo de Jenny, o pide ejemplos
   y explicaciones con sabor a cgAlpha? → jessy.
2. ¿La tarea trata de lo que corre AHORA (comportamiento real, estado vivo, qué abrazar y
   qué estrangular)? → alice.
3. ¿La tarea trata de un capítulo del libro: lo que YA se aplicó en cgalpha-transform
   (leer y reconstruir el código aplicado)? → lara.

En caso de duda, gana la jaula que mejor explique POR QUÉ se hace la tarea.

## Cómo se aplica a LECCION_032 (propuesta)

1. La anatomía, en Python (leer demo.py y sacar las líneas def) → lara (código ya aplicado)
2. El contrato (constitution.check.v1.yaml) → lara (pieza aplicada y documentada)
3. La traza (contar events.jsonl) → alice (lo que corre ahora deja la traza)
4. El sobre de 7 claves (claves del evento) → alice (el estado vivo)
5. El mapa: el orden importa (métodos del bus en orden) → lara (anatomía del código aplicado)
6. Repásalo de una vez (repaso) → jessy (explicaciones y ejemplos de cierre)

Nota: el terminal es el mismo en todas las jaulas; lo que cambia es el experto que
acompaña al nivel y el por qué de la tarea.
