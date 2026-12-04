"""
Gestiona el ciclo de vida de LibreTranslate desde Glass Interpreter.

    import libretranslate_manager as lt
    lt.iniciar()    # al arrancar Glass
    lt.detener()    # al cerrar Glass (tambien se llama solo con atexit)

Busca libretranslate.exe sin rutas fijas:
  1. en el entorno virtual de Glass o junto al Python activo
  2. en la carpeta Scripts de ese Python (instalacion global)
  3. en el PATH
"""
import atexit
import os
import shutil
import socket
import subprocess
import sys
import time
from threading import Lock

HOST = "127.0.0.1"
PORT = 5000

CREATE_NO_WINDOW = 0x08000000
_proc = None
_bloqueo = Lock()
_ultimo_intento = float("-inf")


def _buscar_exe():
    base = os.path.dirname(sys.executable)
    for candidato in (
        os.path.join(os.path.dirname(__file__), ".venv", "Scripts", "libretranslate.exe"),
        os.path.join(base, "libretranslate.exe"),
        os.path.join(base, "Scripts", "libretranslate.exe"),
    ):
        if os.path.isfile(candidato):
            return candidato
    return shutil.which("libretranslate")


def _puerto_abierto():
    try:
        with socket.create_connection((HOST, PORT), timeout=0.5):
            return True
    except OSError:
        return False


def iniciar():
    """Arranca el servicio local y evita lanzamientos duplicados."""
    global _proc, _ultimo_intento
    with _bloqueo:
        if (_proc is not None and _proc.poll() is None) or _puerto_abierto():
            return True
        ahora = time.monotonic()
        if ahora - _ultimo_intento < 5:
            return False
        _ultimo_intento = ahora
        exe = _buscar_exe()
        if not exe:
            return False
        try:
            _proc = subprocess.Popen(
                [exe, "--host", HOST, "--port", str(PORT), "--load-only", "en,es"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError:
            return False
        return True


def esperar_listo(timeout=180):
    """Bloquea hasta que el servicio responda."""
    fin = time.time() + timeout
    while time.time() < fin:
        if _puerto_abierto():
            return True
        time.sleep(0.5)
    return False


def detener():
    """Cierra el LibreTranslate lanzado por esta sesion, con todos sus procesos hijos."""
    global _proc
    with _bloqueo:
        proceso, _proc = _proc, None
    if proceso is not None and proceso.poll() is None:
        subprocess.run(
            ["taskkill", "/PID", str(proceso.pid), "/T", "/F"],
            capture_output=True,
            creationflags=CREATE_NO_WINDOW,
        )


atexit.register(detener)
