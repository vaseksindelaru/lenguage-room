"""Worker del puente de desarrollo: ejecuta un build en un proceso aparte.

Se lanza desde dev_bridge.request_change() con:
    venv/bin/python dev_bridge_worker.py <build_id> <uid> <session_id>

Como corre fuera del servidor (start_new_session), el reinicio de KRK-9
que hace el propio build no lo mata: puede comprobar el servidor nuevo y
escribir el resultado.
"""
import sys

import dev_bridge

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("uso: dev_bridge_worker.py <build_id> <uid> [session_id]")
        sys.exit(2)
    build_id, uid = sys.argv[1], sys.argv[2]
    session_id = sys.argv[3] if len(sys.argv) > 3 else ""
    data = dev_bridge.get_build(build_id) or {}
    text = data.get("request") or ""
    dev_bridge._run_build(build_id, text, uid, session_id)
