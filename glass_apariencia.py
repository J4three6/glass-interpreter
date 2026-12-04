from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from colorsys import hls_to_rgb, rgb_to_hls
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import tkinter as tk

RUTA = Path(__file__).with_name("apariencia_glass.json")
VENTANA_BASE = {"x": 100, "y": 100, "width": 1280, "height": 320, "view_mode": 3}
CLAVES_VENTANA = (*VENTANA_BASE, "order", "order_two")


def carpeta_usuario():
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "Glass Interpreter" if local else RUTA.parent


def ruta_alternativa():
    return carpeta_usuario() / RUTA.name


# Paleta efectiva de Terpi con el modo de vista cansada activado.
VENTANA = "#0d0d0f"
BOTON = "#1e2a3a"
TINTA_BOTON = "#c8d8e8"
BOTON_ACTIVO = "#2a3a50"
PARCIAL = "#AAAAAA"
COLORES = {
    "fondo": "#2A2A2A",
    "ingles": "#8ab4f8",
    "espanol": "#f9ab76",
    "traduccion": "#CCCCCC",
    "seleccion": "#dcdc00",
    "texto_seleccion": "#000000",
}
ALTERNAR_TONOS = True
MOSTRAR_TITULOS = True
SIEMPRE_ENCIMA = True
TRADUCCIONES_EN_CURSIVA = True

CANALES = [
    ("en_es", "1. EN → ES (Traducción)"),
    ("en_original", "2. EN Original (Windows)"),
    ("es_original", "3. ES Original (Chrome)"),
    ("es_en", "4. ES → EN (Traducción)"),
]

TITULOS_PANELES = dict(
    CANALES, chat="Conversación", en_chat="Inglés → Español", es_chat="Español → Inglés",
)

LIMITES = {
    "tamano": (6, 40, 13),
    "interlineado": (0, 30, 0),
    "separacion": (0, 36, 4),
    "diferencia": (0, 10, 1),
    "sticky": (0, 150, 24),
}


def _leer_json(ruta):
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else None
    except (OSError, ValueError):
        return None


def _leer_datos():
    alternativa = _leer_json(ruta_alternativa())
    if alternativa is not None:
        return alternativa
    return _leer_json(RUTA) or {}


def leer_ventana():
    datos = _leer_datos()
    ventana = {clave: datos.get(clave, base) if type(datos.get(clave)) is int else base
               for clave, base in VENTANA_BASE.items()}
    ventana["width"] = max(400, ventana["width"])
    ventana["height"] = max(144, ventana["height"])
    if ventana["view_mode"] not in (1, 2, 3):
        ventana["view_mode"] = 3
    for clave in ("order", "order_two"):
        if isinstance(datos.get(clave), list):
            ventana[clave] = datos[clave]
    return ventana


def ordenes_paneles(ventana):
    orden_cuatro = []
    claves = [clave for clave, _ in CANALES]
    for clave in ventana.get("order", []) + claves:
        if clave in claves and clave not in orden_cuatro:
            orden_cuatro.append(clave)
    orden_dos = ventana.get("order_two")
    if orden_dos not in (["en_chat", "es_chat"], ["es_chat", "en_chat"]):
        orden_dos = ["en_chat", "es_chat"]
    return {1: ["chat"], 2: orden_dos, 3: orden_cuatro}


def migrar_ajustes():
    if _leer_datos().get("ventana_migrada"):
        return
    with _bloqueo_ajustes():
        datos = _leer_datos()
        if datos.get("ventana_migrada"):
            return
        anterior = _leer_json(RUTA.with_name("config_glass_interpreter.json")) or {}
        for clave in CLAVES_VENTANA:
            if clave in anterior:
                datos.setdefault(clave, anterior[clave])
        if type(anterior.get("font_size")) is int:
            datos.setdefault("tamano", anterior["font_size"])
        datos["ventana_migrada"] = True
        _guardar_datos(datos)


def leer_apariencia(tamano=13):
    datos = _leer_datos()
    fuente = datos.get("fuente")
    ajustes = {"fuente": fuente if isinstance(fuente, str) and fuente else "Segoe UI"}
    ajustes["alternar_tonos"] = datos.get("alternar_tonos", ALTERNAR_TONOS) is True
    ajustes["mostrar_titulos"] = datos.get("mostrar_titulos", MOSTRAR_TITULOS) is True
    ajustes["siempre_encima"] = datos.get("siempre_encima", SIEMPRE_ENCIMA) is True
    ajustes["traducciones_en_cursiva"] = datos.get(
        "traducciones_en_cursiva", TRADUCCIONES_EN_CURSIVA,
    ) is True
    for clave, base in COLORES.items():
        anterior = datos.get("transcripcion") if clave in ("ingles", "espanol") else None
        valor = datos.get(clave, anterior)
        ajustes[clave] = valor if isinstance(valor, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", valor) else base
    for clave, (minimo, maximo, base) in LIMITES.items():
        valor = datos.get(clave, tamano if clave == "tamano" else base)
        ajustes[clave] = max(minimo, min(maximo, valor)) if type(valor) is int else base
    return ajustes


@contextmanager
def _bloqueo_ajustes():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    id_ruta = hashlib.sha256(os.path.normcase(str(RUTA.resolve())).encode()).hexdigest()
    mutex = kernel.CreateMutexW(None, False, "Local\\GlassAjustes-" + id_ruta)
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        resultado = kernel.WaitForSingleObject(mutex, 1000)
        if resultado not in (0, 0x80):
            raise OSError("Los ajustes de Glass están en uso.")
        try:
            yield
        finally:
            kernel.ReleaseMutex(mutex)
    finally:
        kernel.CloseHandle(mutex)


def guardar_apariencia(ajustes):
    with _bloqueo_ajustes():
        datos = _leer_datos()
        datos.update(ajustes)
        return _guardar_datos(datos)


def _guardar_datos(ajustes):
    alternativa = ruta_alternativa()
    if alternativa != RUTA and alternativa.is_file():
        _escribir_apariencia(alternativa, ajustes)
        return alternativa
    try:
        _escribir_apariencia(RUTA, ajustes)
        return RUTA
    except PermissionError:
        if alternativa == RUTA:
            raise
        alternativa.parent.mkdir(parents=True, exist_ok=True)
        _escribir_apariencia(alternativa, ajustes)
        return alternativa


def _escribir_apariencia(ruta, ajustes):
    temporal = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=ruta.parent, delete=False
        ) as archivo:
            temporal = Path(archivo.name)
            json.dump(ajustes, archivo, ensure_ascii=False, indent=2)
        for intento in range(4):
            try:
                os.replace(temporal, ruta)
                break
            except PermissionError:
                if intento == 3:
                    raise
                time.sleep(0.025)
    finally:
        if temporal is not None:
            temporal.unlink(missing_ok=True)


def etiqueta_tono(idioma, traducido, bloque):
    return f"tono_{idioma}_{int(traducido)}_{bloque % 2}"


def tono_bloque(color, traducido, alterno):
    rgb = tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    tono, luz, saturacion = rgb_to_hls(*rgb)
    giro = 28 / 360 if traducido else 0
    luz = max(0.09, min(0.91, luz)) + (0.075 if alterno else 0)
    return "#" + "".join(f"{round(c * 255):02x}" for c in hls_to_rgb(
        (tono + giro) % 1, luz, saturacion
    ))


def aplicar_titulo(titulo, cuerpo, clave, ajustes):
    if not ajustes["mostrar_titulos"]:
        titulo.pack_forget()
        return
    color = TINTA_BOTON
    if ajustes["alternar_tonos"] and clave in ("en_es", "es_en"):
        idioma = "ingles" if clave == "en_es" else "espanol"
        color = tono_bloque(ajustes[idioma], True, False)
    titulo.configure(fg=color, font=(ajustes["fuente"], max(6, ajustes["tamano"] - 6), "bold"))
    if not titulo.winfo_manager():
        titulo.pack(fill="x", side="top", before=cuerpo)


def prefijo_traduccion(panel, idioma):
    if panel != "chat":
        return ""
    destino = "ES" if idioma == "en" else "EN"
    return f"    {destino}: "


def aplicar_estilo(texto, ajustes):
    fuente = ajustes["fuente"]
    tamano = ajustes["tamano"]
    estilo_traduccion = "italic" if ajustes["traducciones_en_cursiva"] else "roman"
    traduccion = (fuente, max(6, tamano - ajustes["diferencia"]), estilo_traduccion)
    texto.configure(
        bg=ajustes["fondo"], fg=ajustes["ingles"],
        font=(fuente, tamano), spacing2=ajustes["interlineado"],
        selectbackground=ajustes["seleccion"],
        selectforeground=ajustes["texto_seleccion"],
    )
    texto.tag_configure("traduccion", foreground=ajustes["traduccion"], font=traduccion)
    texto.tag_configure("separacion", spacing1=ajustes["separacion"])
    texto.tag_configure("parcial", foreground=PARCIAL)
    for idioma, clave in (("en", "ingles"), ("es", "espanol")):
        for traducido in (False, True):
            for alterno in (0, 1):
                color = ajustes[clave]
                if ajustes["alternar_tonos"]:
                    color = tono_bloque(color, traducido, alterno)
                elif traducido:
                    color = ajustes["traduccion"]
                etiqueta = etiqueta_tono(idioma, traducido, alterno)
                texto.tag_configure(etiqueta, foreground=color)
                texto.tag_lower(etiqueta, "sel")
                texto.tag_raise(etiqueta, "traduccion")
    texto.tag_raise("parcial")
    texto.tag_raise("sel")


TIMESTAMP_MOSTRAR = True            # False desactiva el tooltip
TIMESTAMP_COLOR = "#88CCFF"         # Color del texto del tooltip
TIMESTAMP_FONDO = "#1A1A1A"         # Fondo del tooltip
TIMESTAMP_BORDE = "#3A3A3A"         # Color del borde
TIMESTAMP_FUENTE = "Consolas"       # Fuente monoespaciada
TIMESTAMP_FORMATO = "[%H:%M:%S]"
TIMESTAMP_TAMANO = 9                # Tamaño de fuente del tooltip (px)
TIMESTAMP_OFFSET_X = 16             # Desplazamiento horizontal desde el cursor
TIMESTAMP_OFFSET_Y = 20             # Desplazamiento vertical desde el cursor
TIMESTAMP_PADDING_X = 8             # Padding horizontal del tooltip
TIMESTAMP_PADDING_Y = 3             # Padding vertical del tooltip


def bloque_bajo_raton(event, rangos):
    texto = event.widget
    indice = texto.index(f"@{event.x},{event.y}")
    linea = texto.dlineinfo(indice)
    if linea is None or not linea[1] <= event.y < linea[1] + linea[3]:
        return None
    inicio_linea = texto.index(f"{indice} display linestart")
    for inicio, fin, bloque in rangos:
        if texto.compare(inicio, "<=", indice) and texto.compare(inicio_linea, "<", fin):
            return bloque
    return None


class TooltipTimestamp:
    def __init__(self, maestro):
        self.maestro = maestro
        self.ventana = None
        self.etiqueta = None
        self.texto_actual = ""

    def _crear(self):
        if self.ventana is not None:
            return
        self.ventana = tk.Toplevel(self.maestro)
        self.ventana.overrideredirect(True)
        try:
            self.ventana.attributes("-topmost", True)
        except Exception:
            pass
        self.ventana.configure(bg=TIMESTAMP_BORDE)

        marco = tk.Frame(self.ventana, bg=TIMESTAMP_FONDO, bd=0)
        marco.pack(padx=1, pady=1)
        self.etiqueta = tk.Label(
            marco,
            text="",
            bg=TIMESTAMP_FONDO,
            fg=TIMESTAMP_COLOR,
            font=(TIMESTAMP_FUENTE, TIMESTAMP_TAMANO),
            padx=TIMESTAMP_PADDING_X,
            pady=TIMESTAMP_PADDING_Y,
        )
        self.etiqueta.pack()

    def seguir(self, event, inicio):
        if inicio is None:
            self.ocultar()
        else:
            hora = inicio if isinstance(inicio, str) else time.strftime(TIMESTAMP_FORMATO, time.localtime(inicio))
            self.mostrar(hora, event.x_root, event.y_root)

    def mostrar(self, hora, x_root, y_root):
        if not TIMESTAMP_MOSTRAR or not hora:
            self.ocultar()
            return
        self._crear()
        if hora != self.texto_actual:
            self.etiqueta.configure(text=hora)
            self.texto_actual = hora
        self.ventana.geometry(
            f"+{x_root + TIMESTAMP_OFFSET_X}+{y_root + TIMESTAMP_OFFSET_Y}"
        )
        try:
            self.ventana.deiconify()
            self.ventana.lift()
        except Exception:
            pass

    def ocultar(self):
        if self.ventana is not None:
            try:
                self.ventana.withdraw()
            except Exception:
                pass
            self.texto_actual = ""

    def destruir(self):
        if self.ventana is not None:
            try:
                self.ventana.destroy()
            except Exception:
                pass
            self.ventana = None
            self.etiqueta = None
