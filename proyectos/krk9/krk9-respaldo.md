# Respaldo de KRK-9

## Cómo está asegurada la información (dentro de KRK-9)

- Todos los estados se guardan en /home/vaclav/.english-bot/*.json y se escriben
  con fichero temporal + os.replace (state_manager.py, library_store.py,
  krk9_notify.py, ideas_store...): escritura atómica, un apagón no deja un JSON a
  medias.
- El código y los documentos viven en git (vaseksindelaru/lenguage-room).
- Las sesiones de Hermes están en /home/vaclav/.hermes/profiles/*/sessions/.
- Un apagón no pierde nada ya escrito, pero hasta hoy no había ninguna copia
  fuera de pc1: si el disco falla, se pierde todo. Eso lo arregla este respaldo.

## Respaldo automático a pcB

- Máquina: pcB en 192.168.0.164 (usuario vaclav), encendida 24x7, con 58 GB
  libres y Hermes instalado.
- Script: /home/vaclav/bin/krk9-backup.sh
- Cuándo: cron de pc1 a las 03:00 (`crontab -l`).
- Qué: el repo (sin venv/node_modules/cachés), ~/.english-bot (sin
  study_videos, que ya vive en pcB) y sesiones y memorias de los perfiles muse y
  cgalpha de Hermes.
- Dónde: pcB:~/backups/krk9/snap-AAAAmmdd-HHMM, con un enlace
  `current` al último bueno y rotación de 7 snapshots.
- Cómo: rsync con --link-dest. Lo que no cambió no ocupa espacio: solo enlaces
  duros al snapshot anterior.
- Log: /home/vaclav/.local/state/krk9-backup.log

## Aviso si falla

Si pcB no responde, si rsync falla o si se prueba un fallo a mano
(`KRK9_BACKUP_DRY_FAIL=1`), el script escribe una alerta en el canal de
mensajes de KRK-9 (~/.english-bot/krk9/messages/cgalpha.jsonl), con el mismo
formato que los manifiestos, así que aparece en la campanita y en «🦜 Canal
cgAlpha»:

    [respaldo] no se pudo respaldar: <motivo>
    El respaldo automático de KRK-9 a vaclav@192.168.0.164 falló el <fecha>.
    Motivo: <motivo>
    Log: /home/vaclav/.local/state/krk9-backup.log

## Comprobado (2026-12-26)

- Primer respaldo real: 339 MB en 44 s (el primer snapshot ocupa todo; los
  siguientes solo lo nuevo por --link-dest).
- study_page.html de pcB con el mismo sha256 que el de pc1
  (7a6184f5…): el contenido llega íntegro.
- Aviso de fallo probado con KRK9_BACKUP_DRY_FAIL=1: la alerta aparece en el
  canal.

## Pendiente

- Un botón del dashboard dedicado solo al backend de KRK-9, con su propio
  asistente (idea anotada, no implementada).
- Restaurar: `rsync -a pc2:backups/krk9/current/repo/ <destino>/` (o `ssh
  vaclav@192.168.0.164` y copiar a mano).
