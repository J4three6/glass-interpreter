import ctypes
import json
import os
import re
import queue
import threading
import time
import unicodedata
import tkinter as tk
import urllib.request
import urllib.error

import libretranslate_manager as lt
from glass_apariencia import (
    BOTON, BOTON_ACTIVO, LIMITES, TINTA_BOTON, TITULOS_PANELES, VENTANA, aplicar_estilo, etiqueta_tono,
    TooltipTimestamp, bloque_bajo_raton, guardar_apariencia, leer_apariencia,
    leer_ventana, migrar_ajustes, ordenes_paneles, aplicar_titulo,
)

try:
    import comtypes
    import uiautomation as auto
    UIA_DISPONIBLE = True
except Exception:
    UIA_DISPONIBLE = False


# ============================================================
# GLASS INTERPRETER — transcripción y traducción bidireccional
# ============================================================

APP_NAME = "Glass Interpreter"
VERSION = "2.6"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

URL_TRADUCCION = f"http://{lt.HOST}:{lt.PORT}/translate"
HTTP_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))
INTERVALO_LECTURA = 0.08
REINTENTO_SIN_TEXTO = 7.0
LIMITE_CARACTERES = 4500
MAX_PROFUNDIDAD_UIA = 12
MAX_CONTROLES_UIA = 250
TIMEOUT_TRADUCCION = 5

COLOR_FONDO = VENTANA
COLOR_TEXTO = "#FFFFFF"
COLOR_HEADER = VENTANA
COLOR_HEADER_TEXTO = TINTA_BOTON
COLOR_SELECCION_FONDO = "#dcdc00"   # fondo del texto seleccionado
COLOR_SELECCION_TEXTO = "#000000"   # color del texto seleccionado
FUENTE = "Segoe UI"
FONT_MIN = 6
FONT_MAX = 40
MIN_ANCHO = 400
MIN_ALTO = 154
BORDE = 6

# ============================================================
# ▼▼▼  CONFIGURACIÓN DEL TOOLTIP DE TIMESTAMP  ▼▼▼
# ============================================================
INTERVALO_TIMESTAMP = 30            # Segundos entre marcas visibles
PAUSA_SELLADO = 1.8                 # Silencio para cerrar un bloque interno
MAX_PALABRAS_BLOQUE = 45            # Fuerza cierre si el bloque crece demasiado
MIN_CARACTERES_BLOQUE = 25          # No sella bloques más cortos (excepto por .!?)

# ============================================================
# ▲▲▲  FIN DE CONFIGURACIÓN  ▲▲▲
# ============================================================

PISTAS_WLC = (
    "live captions", "live caption", "captions", "caption",
    "subtítulos en vivo", "subtitulos en vivo",
    "subtítulos en directo", "subtitulos en directo",
    "subtítulos", "subtitulos",
)

PISTAS_CHROME = (
    "live caption", "chrome captions", "chrome caption",
    "subtítulos automáticos", "subtitulos automaticos",
    "subtitulado instantáneo", "subtitulado instantaneo",
)

EXCLUIR_CHROME = (
    "windows live captions", "live captions", "subtítulos en vivo",
    "subtitulos en vivo", "subtítulos en directo", "subtitulos en directo",
)

MENSAJES_ESTADO = (
    "el subtitulado instantaneo esta visible",
    "utiliza el boton de cambio de ventana para enfocar",
    "el subtitulado instantaneo no esta disponible en este momento",
    "subtitulos automaticos no esta disponible en estos momentos",
    "subtitulos automaticos no estan disponibles en estos momentos",
    "subtítulos automáticos",
    "subtitulos automaticos",
    "automatic subtitles",
    "translating",
    "traduciendo",
)

cola_ui = queue.Queue()
correcciones = {}  # (canal, inicio) -> (texto capturado, texto corregido)
detener = threading.Event()
estado_lock = threading.Lock()

estado = {
    "en_original": {"bloques": [], "texto_actual": "", "ultimo_cambio": 0.0},
    "es_original": {"bloques": [], "texto_actual": "", "ultimo_cambio": 0.0},
}


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in texto if not unicodedata.combining(c)).casefold().strip()


def parece_estado(texto):
    n = normalizar(texto)
    return any(normalizar(fragmento) in n for fragmento in MENSAJES_ESTADO)


def limpiar_texto_captura(texto_crudo):
    if not texto_crudo:
        return ""
    lineas_filtradas = []
    for linea in texto_crudo.splitlines():
        linea_limpia = linea.strip()
        if linea_limpia and not parece_estado(linea_limpia):
            lineas_filtradas.append(linea_limpia)
    return "\n".join(lineas_filtradas).strip()


def limpiar_para_traduccion(texto):
    """Convierte saltos de renglón en espacios y normaliza el texto continuo
    para que LibreTranslate reciba oraciones completas con contexto."""
    if not texto:
        return ""
    texto_continuo = re.sub(r'[\r\n]+', ' ', texto)
    return re.sub(r'\s+', ' ', texto_continuo).strip()


def recortar(texto):
    return texto[-LIMITE_CARACTERES:] if texto else ""


def recortar_bloques(bloques):
    total = sum(len(b["texto"]) for b in bloques)
    while total > LIMITE_CARACTERES and bloques:
        sobrante = total - LIMITE_CARACTERES
        primero = bloques[0]
        if len(primero["texto"]) <= sobrante:
            total -= len(primero["texto"])
            bloques.pop(0)
        else:
            primero["texto"] = primero["texto"][sobrante:]
            total -= sobrante
    return bloques


def termina_frase_fuerte(texto):
    t = texto.rstrip()
    if not t:
        return False
    return t[-1] in ".!?…" or t.endswith("...") or t.endswith("?!") or t.endswith("!?")


def contar_palabras(texto):
    return len(texto.split())


def actualizar_bloques(bloques, texto_nuevo, ahora):
    texto_previo = "".join(b["texto"] for b in bloques)

    i = 0
    n = min(len(texto_previo), len(texto_nuevo))
    while i < n and texto_previo[i] == texto_nuevo[i]:
        i += 1

    marcas_previas = {}
    desplazamiento = 0
    for b in bloques:
        texto_bloque = b["texto"]
        marcas_bloque = b.get("marcas", [])
        for m in re.finditer(r"\S+", texto_bloque):
            marca = b.get("t", ahora)
            for mb in marcas_bloque:
                if mb.get("start", -1) <= m.start() and mb.get("end", -1) >= m.end():
                    marca = mb.get("t", marca)
                    break
            marcas_previas[desplazamiento + m.start()] = marca
        desplazamiento += len(texto_bloque)

    conservado = []
    acumulado = 0
    for b in bloques:
        if acumulado + len(b["texto"]) <= i:
            conservado.append(dict(b))
            acumulado += len(b["texto"])
        else:
            resto = i - acumulado
            if resto > 0:
                conservado.append({
                    "t": b["t"],
                    "t_inicio": b.get("t_inicio", b["t"]),
                    "texto": b["texto"][:resto],
                    "sellado": b["sellado"],
                })
            break

    parte_nueva = texto_nuevo[i:]
    if parte_nueva:
        if conservado and not conservado[-1]["sellado"]:
            conservado[-1]["texto"] += parte_nueva
            conservado[-1]["t"] = ahora
        else:
            conservado.append({
                "t": ahora, "t_inicio": ahora, "texto": parte_nueva, "sellado": False,
            })
    elif not conservado:
        return conservado

    pos_global = 0
    for b in conservado:
        b.pop("marcas", None)
        b["marcas"] = []
        inicio_bloque = pos_global
        fin_bloque = inicio_bloque + len(b["texto"])
        for m in re.finditer(r"\S+", b["texto"]):
            inicio_palabra = inicio_bloque + m.start()
            fin_palabra = inicio_bloque + m.end()
            if fin_palabra <= i and inicio_palabra in marcas_previas:
                marca = marcas_previas[inicio_palabra]
            else:
                marca = ahora
            b["marcas"].append({
                "start": m.start(),
                "end": m.end(),
                "t": marca,
            })
        pos_global = fin_bloque

    for idx, b in enumerate(conservado):
        if b["sellado"]:
            continue
        if idx == len(conservado) - 1:
            if termina_frase_fuerte(b["texto"]) and len(b["texto"].strip()) >= MIN_CARACTERES_BLOQUE:
                b["sellado"] = True
            elif contar_palabras(b["texto"]) >= MAX_PALABRAS_BLOQUE:
                b["sellado"] = True
        else:
            b["sellado"] = True

    return conservado


def sellar_por_pausa(clave, ahora_monotonic):
    with estado_lock:
        info = estado[clave]
        bloques = info["bloques"]
        if not bloques:
            return False
        ultimo = bloques[-1]
        if ultimo["sellado"]:
            return False
        if ahora_monotonic - info.get("ultimo_cambio", 0) < PAUSA_SELLADO:
            return False
        if len(ultimo["texto"].strip()) < MIN_CARACTERES_BLOQUE:
            if ahora_monotonic - info.get("ultimo_cambio", 0) < PAUSA_SELLADO * 2:
                return False
        ultimo["sellado"] = True
        return True


def grupo_temporal(t):
    return int(t // INTERVALO_TIMESTAMP) if INTERVALO_TIMESTAMP > 0 else 0


def agrupar_por_minuto(bloques):
    grupos = []
    for indice, b in enumerate(bloques):
        texto_original = b["texto"]
        texto = texto_original.strip()
        if not texto:
            continue
        recorte = len(texto_original) - len(texto_original.lstrip())
        marcas = []
        for marca in b.get("marcas", []):
            inicio = marca["start"] - recorte
            fin = marca["end"] - recorte
            if inicio >= 0 and fin <= len(texto) and fin > inicio:
                marcas.append({
                    "start": inicio,
                    "end": fin,
                    "t": marca.get("t", b["t"]),
                })
        grupos.append({
            "grupo": indice,
            "t_inicio": b.get("t_inicio", b["t"]),
            "texto": texto,
            "sellado": b["sellado"],
            "marcas": marcas,
        })
    return grupos


def texto_corregido(original, correccion):
    if correccion is None:
        return original
    base, corregido = correccion
    if original.startswith(base) and len(original) > len(base):
        sufijo = original[len(base):]
        return corregido + sufijo
    return corregido


def grupos_para_traducir(canal):
    with estado_lock:
        bloques = [dict(b) for b in estado[canal]["bloques"]]
        cambios = {inicio: correcciones.get((canal, inicio))
                   for inicio in (b.get("t_inicio", b["t"]) for b in bloques)}
    grupos = agrupar_por_minuto(bloques)
    for grupo in grupos:
        correccion = cambios[grupo["t_inicio"]]
        if correccion is not None:
            grupo["texto"] = texto_corregido(grupo["texto"], correccion)
            grupo["marcas"] = []
    return grupos


def encontrar_ventana(pistas, excluir=()):
    try:
        raiz = auto.GetRootControl()
        candidatas = []
        excluir_n = tuple(normalizar(x) for x in excluir)
        pistas_n = tuple(normalizar(x) for x in pistas)
        for ventana in raiz.GetChildren():
            try:
                if ventana.ControlTypeName != "WindowControl":
                    continue
                nombre = (ventana.Name or "").strip()
                n = normalizar(nombre)
                if not nombre or any(p in n for p in excluir_n):
                    continue
                coincidencias = [p for p in pistas_n if p in n]
                if coincidencias:
                    candidatas.append((max(map(len, coincidencias)), ventana))
            except Exception:
                pass
        if candidatas:
            candidatas.sort(key=lambda x: x[0], reverse=True)
            return candidatas[0][1]
    except Exception:
        pass
    return None


def leer_texto_wlc(ventana):
    encontrado = ""
    errores = 0

    def buscar(control, profundidad=0):
        nonlocal encontrado, errores
        if profundidad > MAX_PROFUNDIDAD_UIA:
            return
        try:
            if control.ControlTypeName == "TextControl":
                nombre = (control.Name or "").strip()
                if nombre and len(nombre) > len(encontrado):
                    encontrado = nombre
            for hijo in control.GetChildren():
                buscar(hijo, profundidad + 1)
        except Exception:
            errores += 1

    buscar(ventana)
    return limpiar_texto_captura(encontrado), errores


def leer_texto_chrome(ventana):
    textos = []
    errores = 0

    def buscar(control, profundidad=0):
        nonlocal errores
        if profundidad > MAX_PROFUNDIDAD_UIA or len(textos) >= MAX_CONTROLES_UIA:
            return
        try:
            tipo = control.ControlTypeName
            nombre = (control.Name or "").strip()
            if tipo == "TextControl" and nombre and not parece_estado(nombre):
                if nombre not in textos:
                    textos.append(nombre)
            for hijo in control.GetChildren():
                buscar(hijo, profundidad + 1)
        except Exception:
            errores += 1

    buscar(ventana)
    texto_combinado = "\n".join(textos)
    return limpiar_texto_captura(texto_combinado), errores


def publicar_texto(clave, texto):
    texto = recortar(texto.strip())
    with estado_lock:
        prev = estado[clave]
        if prev["texto_actual"] == texto:
            return
        ahora = time.time()
        prev["bloques"] = actualizar_bloques(prev["bloques"], texto, ahora)
        recortar_bloques(prev["bloques"])
        prev["texto_actual"] = "".join(b["texto"] for b in prev["bloques"])
        prev["ultimo_cambio"] = time.monotonic()
        bloques = [dict(b) for b in prev["bloques"]]
    cola_ui.put((clave, bloques))


def hilo_transcripcion(clave, tipo):
    if not UIA_DISPONIBLE:
        cola_ui.put((clave + "_estado", "Falta comtypes/uiautomation"))
        return
    inicializado = False
    try:
        comtypes.CoInitialize()
        inicializado = True
        ventana = None
        ultimo_texto = None
        ultimo_texto_no_vacio = time.monotonic()
        ultimo_estado = ""
        while not detener.is_set():
            try:
                valida = ventana is not None and ventana.Exists(0)
            except Exception:
                valida = False
            if not valida:
                estado_ui = "Buscando Live Captions…" if tipo == "wlc" else "Buscando Chrome Caption…"
                if estado_ui != ultimo_estado:
                    cola_ui.put((clave + "_estado", estado_ui))
                    ultimo_estado = estado_ui
                if tipo == "wlc":
                    ventana = encontrar_ventana(PISTAS_WLC)
                else:
                    ventana = encontrar_ventana(PISTAS_CHROME, EXCLUIR_CHROME)
                if ventana is None:
                    time.sleep(0.8)
                    continue
                cola_ui.put((clave + "_estado", "Conectado"))
                ultimo_estado = "Conectado"
                ultimo_texto_no_vacio = time.monotonic()

            if tipo == "wlc":
                texto, _ = leer_texto_wlc(ventana)
            else:
                texto, _ = leer_texto_chrome(ventana)
            ahora = time.monotonic()
            if not texto:
                if ahora - ultimo_texto_no_vacio >= REINTENTO_SIN_TEXTO:
                    ventana = None
                    ultimo_texto_no_vacio = ahora
                time.sleep(INTERVALO_LECTURA)
                continue

            ultimo_texto_no_vacio = ahora
            texto = recortar(texto)
            if texto != ultimo_texto:
                ultimo_texto = texto
                publicar_texto(clave, texto)
            time.sleep(INTERVALO_LECTURA)
    except Exception as exc:
        cola_ui.put((clave + "_estado", f"Error de lectura: {exc}"))
    finally:
        if inicializado:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass


def traducir(texto, origen, destino):
    texto_limpio = limpiar_para_traduccion(texto)
    if not texto_limpio:
        return ""

    datos_json = {
        "q": texto_limpio,
        "source": origen,
        "target": destino,
        "format": "text",
    }
    payload = json.dumps(datos_json, ensure_ascii=False).encode("utf-8")
    
    req = urllib.request.Request(
        URL_TRADUCCION,
        data=payload,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json"
        },
        method="POST",
    )
    with HTTP_LOCAL.open(req, timeout=TIMEOUT_TRADUCCION) as respuesta:
        datos = json.loads(respuesta.read().decode("utf-8", errors="replace"))
        
    traduccion = datos.get("translatedText", "")
    if not isinstance(traduccion, str):
        raise ValueError("Respuesta inesperada de LibreTranslate")
    return traduccion.strip()


def hilo_traductor(origen_clave, destino_clave, idioma_origen, idioma_destino):
    cache_grupos = {}
    ultima_firma = None
    reintentar_en = None

    while not detener.is_set():
        ahora_mono = time.monotonic()
        sellar_por_pausa(origen_clave, ahora_mono)

        grupos = grupos_para_traducir(origen_clave)
        if not grupos:
            if ultima_firma is not None:
                ultima_firma = None
                cache_grupos.clear()
                cola_ui.put((destino_clave, []))
            time.sleep(0.12)
            continue

        firma = tuple((g["grupo"], g["t_inicio"], g["texto"], g["sellado"], tuple((m["start"], m["end"], m["t"]) for m in g.get("marcas", []))) for g in grupos)
        fallo_anterior = reintentar_en is not None
        if fallo_anterior and ahora_mono < reintentar_en:
            detener.wait(min(0.2, reintentar_en - ahora_mono))
            continue
        if firma == ultima_firma and not fallo_anterior:
            time.sleep(0.08)
            continue

        error = None
        salida = []
        for g in grupos:
            inicio = g["t_inicio"]
            entrada = cache_grupos.get(inicio)

            if entrada is None or entrada["texto_origen"] != g["texto"]:
                if not g["sellado"]:
                    instante = time.monotonic()
                    actual = g
                    while not detener.is_set() and time.monotonic() - instante < 0.4:
                        time.sleep(0.04)
                        actual = next(
                            (ag for ag in grupos_para_traducir(origen_clave)
                             if ag["t_inicio"] == inicio), None
                        )
                        if actual is None:
                            break
                        if actual["texto"] != g["texto"]:
                            g = actual
                            instante = time.monotonic()
                    if actual is None:
                        continue

                if error is not None:
                    continue
                try:
                    trad = traducir(g["texto"], idioma_origen, idioma_destino)
                except (urllib.error.URLError, TimeoutError):
                    iniciado = False if detener.is_set() else lt.iniciar()
                    error = ("Esperando a LibreTranslate…" if iniciado
                             else "No se pudo iniciar LibreTranslate. Reintentando…")
                    continue
                except Exception as exc:
                    error = f"Error de LibreTranslate: {exc}"
                    continue
                cache_grupos[inicio] = {"texto_origen": g["texto"], "traduccion": trad}
            else:
                trad = entrada["traduccion"]

            palabras_traducidas = list(re.finditer(r"\S+", trad))
            marcas_origen = g.get("marcas", [])
            marcas_traducidas = []
            if palabras_traducidas and marcas_origen:
                for wi, palabra in enumerate(palabras_traducidas):
                    origen_idx = min(
                        len(marcas_origen) - 1,
                        int(wi * len(marcas_origen) / len(palabras_traducidas)),
                    )
                    marcas_traducidas.append({
                        "start": palabra.start(),
                        "end": palabra.end(),
                        "t": marcas_origen[origen_idx].get("t", g["t_inicio"]),
                    })

            salida.append({
                "t": g["t_inicio"],
                "texto": trad,
                "grupo": g["grupo"],
                "texto_origen": g["texto"],
                "sellado": g["sellado"],
                "marcas": marcas_traducidas,
            })

        vigentes = {grupo["t_inicio"] for grupo in grupos}
        cache_grupos = {k: v for k, v in cache_grupos.items() if k in vigentes}
        ultima_firma = firma
        reintentar_en = time.monotonic() + 2 if error else None
        cola_ui.put((destino_clave + "_estado", error or "OK"))
        cola_ui.put((destino_clave, salida))
        time.sleep(0.1)


class CuadroTexto(tk.Frame):
    def __init__(self, master, clave, titulo, font_size, on_escape, on_editar):
        super().__init__(master, bg=COLOR_FONDO, bd=0, highlightthickness=0)
        self.clave = clave
        self.titulo_base = titulo
        self._on_escape = on_escape
        self._on_editar = on_editar
        self._primer_clic = None
        self._segundo_clic = None
        self._intervalo_doble_clic = ctypes.windll.user32.GetDoubleClickTime()

        self._rangos_grupos = []
        self._rangos_edicion = []

        self._tooltip = TooltipTimestamp(self.winfo_toplevel())

        self.header = tk.Label(
            self, text=titulo, bg=COLOR_HEADER, fg=COLOR_HEADER_TEXTO,
            font=(FUENTE, max(6, font_size - 6), "bold"),
            anchor="w", padx=6, pady=2,
        )
        self.header.pack(fill="x", side="top")

        cuerpo = tk.Frame(self, bg=COLOR_FONDO, bd=0, highlightthickness=0)
        cuerpo.pack(fill="both", expand=True)

        self._renderizando = False
        self.scrollbar = tk.Scrollbar(
            cuerpo, orient="vertical", width=8, bd=0,
            highlightthickness=0, troughcolor=COLOR_FONDO,
            bg="#333333", activebackground="#555555",
        )
        self.texto = tk.Text(
            cuerpo, wrap="word", bg=COLOR_FONDO, fg=COLOR_TEXTO,
            insertbackground=COLOR_TEXTO,
            selectbackground=COLOR_SELECCION_FONDO,
            selectforeground=COLOR_SELECCION_TEXTO,
            relief="flat", bd=0,
            highlightthickness=0, padx=8, pady=6,
            font=(FUENTE, font_size), undo=False, cursor="xterm",
            yscrollcommand=self._on_scroll,
        )
        self.texto.pack(side="left", fill="both", expand=True)
        self.scrollbar.configure(command=self._desplazar_barra)

        self.texto.bind("<KeyPress>", self._bloquear_edicion)
        self.texto.bind("<<Paste>>", lambda e: "break")
        self.texto.bind("<<Cut>>", lambda e: "break")
        self.texto.bind("<MouseWheel>", self._scroll_rueda, add="+")
        self.texto.bind("<Escape>", self._escape)
        self.texto.bind("<Button-1>", self._clic_copiar_y_marcar, add="+")
        self.texto.bind("<Button-3>", self._copiar_con_clic_derecho)
        self.texto.bind("<B1-Motion>", self._medir_movimiento, add="+")
        self.texto.bind("<ButtonRelease-1>", self._soltar_clic, add="+")
        for tecla in ("Up", "Down", "Prior", "Next", "Home"):
            self.texto.bind(f"<KeyPress-{tecla}>", self._marcar_manual, add="+")
        self.texto.bind("<KeyPress-End>", self._ir_al_final, add="+")

        self.texto.bind("<Motion>", self._al_mover_raton, add="+")
        self.texto.bind("<Leave>", self._al_salir_raton, add="+")

        self._auto_scroll = True
        self._distancia_sticky = 24
        self._volver = tk.Button(
            cuerpo, text="Volver al final", command=self._ir_al_final,
            bg=BOTON, fg=TINTA_BOTON, activebackground=BOTON_ACTIVO,
            activeforeground=TINTA_BOTON, relief="flat", padx=6, takefocus=False,
        )
        self._ultima_firma = None
        self.texto.bind("<Configure>", self._al_redimensionar_texto, add="+")

    def _al_mover_raton(self, event):
        grupo = bloque_bajo_raton(event, self._rangos_grupos)
        self._tooltip.seguir(event, grupo["t"] if grupo else None)

    def _al_salir_raton(self, event=None):
        self._tooltip.ocultar()

    def _clic_copiar_y_marcar(self, event):
        try:
            seleccion = self.texto.get("sel.first", "sel.last")
            if seleccion.strip():
                self.master.clipboard_clear()
                self.master.clipboard_append(seleccion)
        except tk.TclError:
            pass
        self._marcar_manual(event)
        grupo = self._entrada_al_pulsar(event)
        previo = self._primer_clic
        if (not event.state & 0x000C and previo is not None
                and (event.time - previo[2]) % (2 ** 32) <= self._intervalo_doble_clic
                and self._dentro_de_tolerancia(event, previo)):
            self._segundo_clic = previo
            return "break"
        self._segundo_clic = None
        self._primer_clic = (
            (event.x_root, event.y_root, event.time, (grupo["canal"], grupo["t"]))
            if grupo is not None and not event.state & 0x000C else None
        )

    @staticmethod
    def _dentro_de_tolerancia(event, origen):
        return (event.x_root - origen[0]) ** 2 + (event.y_root - origen[1]) ** 2 <= 25

    def _entrada_al_pulsar(self, event):
        return bloque_bajo_raton(event, self._rangos_edicion)

    def _medir_movimiento(self, event):
        clic = self._primer_clic
        if clic is not None and not self._dentro_de_tolerancia(event, clic):
            self._primer_clic = self._segundo_clic = None

    def _soltar_clic(self, event):
        self._medir_movimiento(event)
        candidato = self._segundo_clic
        self._segundo_clic = None
        if candidato is None:
            return
        self._primer_clic = None
        clave = candidato[3]
        for _, _, grupo in self._rangos_edicion:
            if (grupo["canal"], grupo["t"]) == clave:
                self._tooltip.ocultar()
                self.texto.tag_remove("sel", "1.0", "end")
                self._on_editar(grupo)
                return "break"

    def _copiar_con_clic_derecho(self, event):
        try:
            seleccion = self.texto.get("sel.first", "sel.last")
            if seleccion:
                self.master.clipboard_clear()
                self.master.clipboard_append(seleccion)
        except tk.TclError:
            pass
        return "break"

    def _escape(self, event=None):
        self._tooltip.ocultar()
        self._on_escape()
        return "break"

    def _on_scroll(self, primero, ultimo):
        self.scrollbar.set(primero, ultimo)
        if float(primero) <= 0.0 and float(ultimo) >= 1.0:
            self.scrollbar.pack_forget()
        elif not self.scrollbar.winfo_ismapped():
            self.scrollbar.pack(side="right", fill="y")

    def _desplazar_barra(self, *args):
        self.texto.yview(*args)
        self.after_idle(self._actualizar_auto_scroll)

    def _scroll_rueda(self, event):
        self.texto.yview_scroll(int(-1 * (event.delta / 120)), "units")
        self.after_idle(self._actualizar_auto_scroll)
        self._tooltip.ocultar()
        return "break"

    def _actualizar_auto_scroll(self):
        if self.texto.yview()[1] >= 1:
            restante = 0
        else:
            altura = self.texto.tk.call(
                self.texto._w, "count", "-update", "-ypixels", "1.0", "end"
            )
            restante = (1 - self.texto.yview()[1]) * int(altura)
        self._auto_scroll = restante <= self._distancia_sticky + 0.01
        self._mostrar_boton_final()

    def _mostrar_boton_final(self):
        if self._auto_scroll:
            self._volver.place_forget()
        else:
            self._volver.place(relx=1, rely=1, x=-12, y=-5, anchor="se")


    def _marcar_manual(self, event=None):
        self.after_idle(self._actualizar_auto_scroll)

    def _ir_al_final(self, event=None):
        self._auto_scroll = True
        self.texto.see("end")
        self._mostrar_boton_final()
        self.after_idle(self._seguir_final_si_corresponde)
        return "break"

    def _bloquear_edicion(self, event):
        ctrl = bool(event.state & 0x0004)
        permitidas = {
            "Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next",
            "Shift_L", "Shift_R", "Control_L", "Control_R", "Escape", "F1", "F2", "F3",
        }
        if ctrl and event.keysym.lower() in ("c", "a"):
            return None
        if event.keysym in permitidas:
            return None
        return "break"

    def _al_redimensionar_texto(self, event=None):
        self.after_idle(self._seguir_final_si_corresponde)

    def _separador(self, grupo):
        return "\n\n" if grupo.get("nuevo_bloque") else "\n"

    @staticmethod
    def _prefijo(grupo):
        if grupo.get("traduccion"):
            destino = "ES" if grupo["idioma"] == "en" else "EN"
            return "" if grupo.get("parcial") else f"    {destino}: "
        return ""

    def _linea(self, grupo):
        return self._prefijo(grupo) + grupo["texto"].strip()

    def _renderizar(self, grupos):
        firma = tuple(
            (
                g.get("t", g.get("t_inicio")),
                g["texto"],
                g.get("traduccion"),
                g.get("nuevo_bloque"),
                g.get("canal"),
                g.get("texto_capturado"),
                g.get("grupo"),
                g.get("parcial"),
                tuple(
                    (m.get("start"), m.get("end"), m.get("t"))
                    for m in g.get("marcas", [])
                ),
            )
            for g in grupos
        )
        if firma == self._ultima_firma:
            return
        self._ultima_firma = firma
        self._tooltip.ocultar()

        visibles = [g for g in grupos if g["texto"].strip()]
        texto_nuevo = "".join(
            (self._separador(g) if i else "") + self._linea(g)
            for i, g in enumerate(visibles)
        )

        texto_anterior = self.texto.get("1.0", "end-1c")
        limite = min(len(texto_anterior), len(texto_nuevo))
        prefijo = 0
        while prefijo < limite and texto_anterior[prefijo] == texto_nuevo[prefijo]:
            prefijo += 1

        seguir_final = self._auto_scroll
        try:
            indice_superior = self.texto.index("@0,0")
            offset_superior = int(
                self.texto.count("1.0", indice_superior, "chars")[0]
            )
        except (tk.TclError, TypeError, IndexError):
            indice_superior = "1.0"
            offset_superior = 0

        seleccion = None
        try:
            sel_inicio = self.texto.index("sel.first")
            sel_fin = self.texto.index("sel.last")
            sel_inicio_offset = int(self.texto.count("1.0", sel_inicio, "chars")[0])
            sel_fin_offset = int(self.texto.count("1.0", sel_fin, "chars")[0])
            if sel_fin_offset <= prefijo:
                seleccion = (sel_inicio_offset, sel_fin_offset)
        except (tk.TclError, TypeError, IndexError):
            pass

        self._renderizando = True
        try:
            self.texto.configure(state="normal")
            indice_cambio = f"1.0 + {prefijo} chars"
            self.texto.delete(indice_cambio, "end-1c")
            if len(texto_nuevo) > prefijo:
                self.texto.insert(indice_cambio, texto_nuevo[prefijo:])
            self.texto.configure(state="disabled")

            for etiqueta in self.texto.tag_names():
                if etiqueta != "sel":
                    self.texto.tag_remove(etiqueta, "1.0", "end")
            self._rangos_edicion = []
            self._rangos_grupos = []
            offset = 0
            for i, grupo in enumerate(visibles):
                if i:
                    offset += len(self._separador(grupo))
                fin = offset + len(self._linea(grupo))
                indices = tuple(self.texto.index(f"1.0 + {pos} chars") for pos in (offset, fin))
                self._rangos_grupos.append((*indices, grupo))
                traducido = grupo.get("traduccion", False)
                idioma = grupo.get("idioma", "en")
                tono = etiqueta_tono(idioma, traducido, grupo.get("grupo", 0))
                self.texto.tag_add(tono, *indices)
                if traducido:
                    self.texto.tag_add("traduccion", *indices)
                    if i and not grupo.get("nuevo_bloque"):
                        self.texto.tag_add("separacion", *indices)
                    if grupo.get("parcial"):
                        self.texto.tag_add("parcial", *indices)
                elif grupo.get("canal"):
                    self._rangos_edicion.append((*indices, grupo))
                offset = fin

            if seleccion:
                try:
                    inicio_sel = f"1.0 + {seleccion[0]} chars"
                    fin_sel = f"1.0 + {seleccion[1]} chars"
                    self.texto.tag_add("sel", inicio_sel, fin_sel)
                except tk.TclError:
                    pass

            if seguir_final:
                self.after_idle(self._seguir_final_si_corresponde)
            elif prefijo <= offset_superior:
                self.texto.yview(f"1.0 + {offset_superior} chars")
        finally:
            self._renderizando = False

    def _seguir_final_si_corresponde(self):
        if self._auto_scroll:
            self.texto.yview_moveto(1)

    def cambiar_apariencia(self, ajustes):
        fondo = ajustes["fondo"]
        self._distancia_sticky = ajustes["sticky"]
        aplicar_estilo(self.texto, ajustes)
        self.configure(bg=fondo)
        self.texto.master.configure(bg=fondo)
        self.scrollbar.configure(troughcolor=fondo)
        aplicar_titulo(self.header, self.texto.master, self.clave, ajustes)
        self.after_idle(self._seguir_final_si_corresponde)
        if not self._auto_scroll and self.winfo_ismapped():
            self.after_idle(self._actualizar_auto_scroll)


    def mostrar_estado(self, estado_texto):
        sufijo = f"  —  {estado_texto}" if estado_texto else ""
        self.header.configure(text=self.titulo_base + sufijo)


class GlassInterpreterApp:
    def __init__(self):
        migrar_ajustes()
        self.cfg = leer_ventana()
        self.apariencia = leer_apariencia()
        self._modo_archivo = self.cfg["view_mode"]
        self._apariencia_archivo = self.apariencia
        self.font_size = self.apariencia["tamano"]
        self._grupos = {}
        self._estados = {}
        self._editor = None
        self._ordenes = ordenes_paneles(self.cfg)
        self.modo = self.cfg["view_mode"]
        self.arrastre = None
        self.arrastre_cuadro = None
        self._desfase_arrastre = (0, 0)
        self._tamano_arrastre = None
        self._orientacion = None
        self._animacion_reorden = None
        self._token_animacion_reorden = 0
        self._acomodo_pendiente = None
        self.resize = None
        self.activo = True
        self.x, self.y = self.cfg["x"], self.cfg["y"]
        self.w, self.h = self.cfg["width"], self.cfg["height"]

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.configure(bg=COLOR_FONDO)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", self.apariencia["siempre_encima"])
        self.root.minsize(MIN_ANCHO, MIN_ALTO)
        self.root.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")

        self._crear_interfaz()
        self._crear_grips()
        self._vincular_eventos()
        self.root.bind("<Configure>", self._al_cambiar_tamano, add="+")
        self.root.protocol("WM_DELETE_WINDOW", self.cerrar)

        lt.iniciar()

        threading.Thread(target=hilo_transcripcion, args=("en_original", "wlc"),
                         daemon=True, name="WLC-English").start()
        threading.Thread(target=hilo_transcripcion, args=("es_original", "chrome"),
                         daemon=True, name="Chrome-Spanish").start()
        threading.Thread(target=hilo_traductor,
                         args=("en_original", "en_es", "en", "es"),
                         daemon=True, name="Translate-EN-ES").start()
        threading.Thread(target=hilo_traductor,
                         args=("es_original", "es_en", "es", "en"),
                         daemon=True, name="Translate-ES-EN").start()
        self._cola_pendiente = self.root.after(30, self._procesar_cola)
        self._apariencia_pendiente = self.root.after(120, self._vigilar_apariencia)

    def _crear_interfaz(self):
        self.contenedor = tk.Frame(
            self.root, bg=COLOR_FONDO, bd=0, highlightthickness=0
        )
        self.contenedor.pack(fill="both", expand=True)

        self._todos_cuadros = {}
        for clave, titulo in TITULOS_PANELES.items():
            cuadro = CuadroTexto(
                self.contenedor,
                clave,
                titulo,
                self.font_size,
                self.cerrar,
                self._abrir_editor,
            )
            self._todos_cuadros[clave] = cuadro

            for widget in self._widgets_del_cuadro(cuadro):
                widget.bind(
                    "<Control-ButtonPress-1>",
                    lambda e, k=clave: self._inicio_reordenar(e, k),
                    add="+",
                )
                widget.bind("<B1-Motion>", self._mover_reordenar, add="+")
                widget.bind("<ButtonRelease-1>", self._fin_reordenar, add="+")

        self.contenedor.bind("<Configure>", self._al_cambiar_tamano_contenedor, add="+")
        self._aplicar_apariencia()
        self._cambiar_vista(self.modo)

    def _cambiar_vista(self, modo):
        self.arrastre_cuadro = None
        for cuadro in self._todos_cuadros.values():
            cuadro._tooltip.ocultar()
            cuadro.place_forget()
        self.modo = modo
        self.orden = self._ordenes[modo]
        self.cuadros = {clave: self._todos_cuadros[clave] for clave in self.orden}
        self._mostrar_capturas()
        self._acomodar_cuadros(forzar=True)
        self.root.after_idle(self._acomodar_cuadros)
        return "break"

    def _aplicar_apariencia(self):
        encima = self.apariencia["siempre_encima"]
        self.root.attributes("-topmost", encima)
        if self._editor is not None:
            self._editor.attributes("-topmost", encima)
        self.root.configure(bg=VENTANA)
        self.contenedor.configure(bg=VENTANA)
        for cuadro in self._todos_cuadros.values():
            cuadro.cambiar_apariencia(self.apariencia)

    def _vigilar_apariencia(self):
        ajustes = leer_apariencia()
        modo = leer_ventana()["view_mode"]
        if modo != self._modo_archivo:
            self._modo_archivo = modo
            if modo != self.modo:
                self._cambiar_vista(modo)
        if ajustes != self._apariencia_archivo:
            self._apariencia_archivo = ajustes
            self.apariencia = ajustes
            self.font_size = ajustes["tamano"]
            self._aplicar_apariencia()
        self._apariencia_pendiente = self.root.after(120, self._vigilar_apariencia)

    def _widgets_del_cuadro(self, widget):
        widgets = [widget]
        for hijo in widget.winfo_children():
            widgets.extend(self._widgets_del_cuadro(hijo))
        return widgets

    def _al_cambiar_tamano(self, event):
        if event.widget is self.root:
            self._programar_acomodo_cuadros()

    def _al_cambiar_tamano_contenedor(self, event):
        self._programar_acomodo_cuadros()

    def _programar_acomodo_cuadros(self):
        if not self.activo or not hasattr(self, "cuadros"):
            return
        if self._acomodo_pendiente is not None:
            try:
                self.root.after_cancel(self._acomodo_pendiente)
            except tk.TclError:
                pass
        self._acomodo_pendiente = self.root.after(12, self._aplicar_acomodo_pendiente)

    def _aplicar_acomodo_pendiente(self):
        self._acomodo_pendiente = None
        if self.activo:
            self._acomodar_cuadros()

    def _calcular_posiciones(self):
        ancho = max(1, self.contenedor.winfo_width())
        alto = max(1, self.contenedor.winfo_height())
        orientacion = "horizontal" if self.modo == 2 or ancho >= alto else "vertical"
        posiciones = {}
        if orientacion == "horizontal":
            celda = ancho / len(self.orden)
            for indice, clave in enumerate(self.orden):
                x0 = round(indice * celda)
                x1 = round((indice + 1) * celda)
                posiciones[clave] = (x0 + 1, 1, max(1, x1 - x0 - 2), max(1, alto - 2))
        else:
            celda = alto / len(self.orden)
            for indice, clave in enumerate(self.orden):
                y0 = round(indice * celda)
                y1 = round((indice + 1) * celda)
                posiciones[clave] = (1, y0 + 1, max(1, ancho - 2), max(1, y1 - y0 - 2))
        return orientacion, posiciones

    def _acomodar_cuadros(self, forzar=False):
        if not hasattr(self, "cuadros") or not self.cuadros:
            return
        orientacion, posiciones = self._calcular_posiciones()
        self._orientacion = orientacion

        if self._animacion_reorden is not None:
            try:
                self.root.after_cancel(self._animacion_reorden)
            except tk.TclError:
                pass
            self._animacion_reorden = None
            self._token_animacion_reorden += 1

        for clave, cuadro in self.cuadros.items():
            x, y, w, h = posiciones[clave]
            if not cuadro.winfo_manager():
                cuadro.place(x=x, y=y, width=w, height=h)
            else:
                cuadro.place_configure(x=x, y=y, width=w, height=h)

    def _inicio_reordenar(self, event, clave):
        self.root.focus_set()
        cuadro = self._todos_cuadros[clave]
        cuadro._primer_clic = cuadro._segundo_clic = None
        if len(self.orden) < 2:
            return "break"
        self.arrastre_cuadro = clave
        self._desfase_arrastre = (
            event.x_root - cuadro.winfo_rootx(),
            event.y_root - cuadro.winfo_rooty(),
        )
        self._tamano_arrastre = (
            max(1, cuadro.winfo_width()),
            max(1, cuadro.winfo_height()),
        )

        if self._animacion_reorden is not None:
            try:
                self.root.after_cancel(self._animacion_reorden)
            except tk.TclError:
                pass
            self._animacion_reorden = None
            self._token_animacion_reorden += 1

        cuadro.lift()
        return "break"

    def _mover_reordenar(self, event):
        if not self.arrastre_cuadro:
            return
        if not (event.state & 0x0004):
            return

        clave_origen = self.arrastre_cuadro
        cuadro_origen = self.cuadros[clave_origen]
        ancho, alto = self._tamano_arrastre or (
            cuadro_origen.winfo_width(), cuadro_origen.winfo_height()
        )
        offset_x, offset_y = self._desfase_arrastre
        x = event.x_root - self.contenedor.winfo_rootx() - offset_x
        y = event.y_root - self.contenedor.winfo_rooty() - offset_y
        x = max(0, min(max(0, self.contenedor.winfo_width() - ancho), x))
        y = max(0, min(max(0, self.contenedor.winfo_height() - alto), y))
        cuadro_origen.place_configure(x=round(x), y=round(y), width=ancho, height=alto)
        cuadro_origen.lift()

        horizontal = self._orientacion == "horizontal"
        dimension = self.contenedor.winfo_width() if horizontal else self.contenedor.winfo_height()
        centro = x + ancho / 2 if horizontal else y + alto / 2
        destino = min(len(self.orden) - 1, int(centro * len(self.orden) / max(1, dimension)))
        if self.orden.index(clave_origen) != destino:
            self.orden.remove(clave_origen)
            self.orden.insert(destino, clave_origen)
            self._animar_reordenamiento(excluir=clave_origen)
        return "break"

    def _animar_reordenamiento(self, excluir=None):
        if not self.cuadros:
            return
        if self._animacion_reorden is not None:
            try:
                self.root.after_cancel(self._animacion_reorden)
            except tk.TclError:
                pass
            self._animacion_reorden = None
        self._token_animacion_reorden += 1
        token = self._token_animacion_reorden
        self.root.update_idletasks()
        orientacion, destino = self._calcular_posiciones()
        self._orientacion = orientacion
        inicio = {}
        for clave, cuadro in self.cuadros.items():
            inicio[clave] = (
                cuadro.winfo_x(), cuadro.winfo_y(),
                max(1, cuadro.winfo_width()), max(1, cuadro.winfo_height()),
            )
        duracion_ms = 210
        intervalo_ms = 16
        inicio_tiempo = time.perf_counter()

        def paso_animacion():
            if not self.activo or token != self._token_animacion_reorden:
                return
            transcurrido = (time.perf_counter() - inicio_tiempo) * 1000
            t = min(1.0, transcurrido / duracion_ms)
            progreso = t * t * (3 - 2 * t)
            for clave, cuadro in self.cuadros.items():
                if clave == excluir:
                    continue
                x0, y0, w0, h0 = inicio[clave]
                x1, y1, w1, h1 = destino[clave]
                cuadro.place_configure(
                    x=round(x0 + (x1 - x0) * progreso),
                    y=round(y0 + (y1 - y0) * progreso),
                    width=max(1, round(w0 + (w1 - w0) * progreso)),
                    height=max(1, round(h0 + (h1 - h0) * progreso)),
                )
            if t < 1.0:
                self._animacion_reorden = self.root.after(intervalo_ms, paso_animacion)
            else:
                self._animacion_reorden = None
                for clave, cuadro in self.cuadros.items():
                    if clave == excluir:
                        continue
                    x, y, w, h = destino[clave]
                    cuadro.place_configure(x=x, y=y, width=w, height=h)
        paso_animacion()

    def _fin_reordenar(self, event):
        if self.arrastre_cuadro:
            self.arrastre_cuadro = None
            self._tamano_arrastre = None
            self._animar_reordenamiento()
            return "break"

    def _crear_grips(self):
        b = BORDE
        definiciones = {
            "n":  dict(relx=0, rely=0, relwidth=1, height=b, cursor="top_side"),
            "s":  dict(relx=0, rely=1, relwidth=1, height=b, y=-b, cursor="bottom_side"),
            "w":  dict(relx=0, rely=0, width=b, relheight=1, cursor="left_side"),
            "e":  dict(relx=1, rely=0, width=b, relheight=1, x=-b, cursor="right_side"),
            "nw": dict(relx=0, rely=0, width=b, height=b, cursor="top_left_corner"),
            "ne": dict(relx=1, rely=0, width=b, height=b, x=-b, cursor="top_right_corner"),
            "sw": dict(relx=0, rely=1, width=b, height=b, y=-b, cursor="bottom_left_corner"),
            "se": dict(relx=1, rely=1, width=b, height=b, x=-b, y=-b, cursor="bottom_right_corner"),
        }
        self._grips = []
        for direccion, opciones in definiciones.items():
            cursor = opciones.pop("cursor")
            grip = tk.Frame(self.root, bg=COLOR_FONDO, cursor=cursor)
            grip.place(**opciones)
            grip.lift()
            grip.bind("<ButtonPress-1>", lambda e, d=direccion: self._inicio_resize(e, d))
            grip.bind("<B1-Motion>", self._hacer_resize)
            self._grips.append(grip)

    def _vincular_eventos(self):
        self.root.bind("<Alt-ButtonPress-1>", self._inicio_arrastre)
        self.root.bind("<Alt-B1-Motion>", self._hacer_arrastre)
        for modo in self._ordenes:
            self.root.bind(f"<F{modo}>", lambda e, m=modo: self._elegir_vista(m))
        for cuadro in self._todos_cuadros.values():
            cuadro.texto.bind("<Control-MouseWheel>", self._zoom, add="+")
            cuadro.texto.bind("<Alt-MouseWheel>", self._ajustar_interlineado, add="+")
            cuadro.header.bind("<Button-1>", lambda e: self.root.focus_set())
        self.root.bind("<Control-MouseWheel>", self._zoom, add="+")
        self.root.bind("<Alt-MouseWheel>", self._ajustar_interlineado, add="+")
        self.root.bind_all("<Escape>", self._escape_global, add="+")

    def _elegir_vista(self, modo):
        self._guardar_ajustes({"view_mode": modo})
        self._modo_archivo = modo
        return self._cambiar_vista(modo)

    @staticmethod
    def _guardar_ajustes(cambios):
        try:
            guardar_apariencia(cambios)
        except OSError:
            pass

    def _escape_global(self, event=None):
        self.cerrar()
        return "break"

    def _inicio_arrastre(self, event):
        self.arrastre = (event.x_root, event.y_root,
                         self.root.winfo_x(), self.root.winfo_y())

    def _hacer_arrastre(self, event):
        if not self.arrastre:
            return
        sx, sy, wx, wy = self.arrastre
        self.x = wx + event.x_root - sx
        self.y = wy + event.y_root - sy
        self.root.geometry(f"+{self.x}+{self.y}")

    def _inicio_resize(self, event, direccion):
        self.resize = (direccion, event.x_root, event.y_root,
                       self.root.winfo_x(), self.root.winfo_y(),
                       self.root.winfo_width(), self.root.winfo_height())

    def _hacer_resize(self, event):
        if not self.resize:
            return
        d, sx, sy, x, y, w, h = self.resize
        dx, dy = event.x_root - sx, event.y_root - sy
        nx, ny, nw, nh = x, y, w, h
        if "e" in d:
            nw = max(MIN_ANCHO, w + dx)
        if "s" in d:
            nh = max(MIN_ALTO, h + dy)
        if "w" in d:
            nw = max(MIN_ANCHO, w - dx)
            nx = x + w - nw
        if "n" in d:
            nh = max(MIN_ALTO, h - dy)
            ny = y + h - nh
        self.x, self.y, self.w, self.h = nx, ny, nw, nh
        self.root.geometry(f"{nw}x{nh}+{nx}+{ny}")

    def _zoom(self, event):
        delta = 1 if event.delta > 0 else -1
        nuevo = max(FONT_MIN, min(FONT_MAX, self.font_size + delta))
        if nuevo != self.font_size:
            self.font_size = nuevo
            self.apariencia = dict(self.apariencia, tamano=nuevo)
            self._guardar_ajustes({"tamano": nuevo})
            self._aplicar_apariencia()
        return "break"

    def _ajustar_interlineado(self, event):
        if event.delta:
            minimo, maximo, _ = LIMITES["interlineado"]
            actual = self.apariencia["interlineado"]
            paso = max(1, abs(event.delta) // 120)
            nuevo = max(minimo, min(maximo, actual + (paso if event.delta > 0 else -paso)))
            if nuevo != actual:
                self.apariencia = dict(self.apariencia, interlineado=nuevo)
                self._guardar_ajustes({"interlineado": nuevo})
                self._aplicar_apariencia()
        return "break"

    def _abrir_editor(self, grupo):
        if self._editor is not None:
            self._editor.lift()
            return
        canal, inicio = grupo["canal"], grupo["t"]
        editor = tk.Toplevel(self.root)
        self._editor = editor
        editor.title("Editar transcripción")
        editor.withdraw()
        editor.attributes("-topmost", self.apariencia["siempre_encima"])
        editor.configure(bg=VENTANA, padx=12, pady=12)
        campo = tk.Text(editor, width=52, height=5, wrap="word", relief="flat", padx=6, pady=6)
        aplicar_estilo(campo, self.apariencia)
        color = self.apariencia["ingles" if canal == "en_original" else "espanol"]
        campo.configure(fg=color, insertbackground=color, undo=True)
        campo.pack(fill="both", expand=True)
        valor_inicial = grupo["texto"]
        campo.insert("1.0", valor_inicial)
        botones = tk.Frame(editor, bg=VENTANA)
        botones.pack(fill="x", pady=(8, 0))
        aviso = tk.Label(editor, bg=VENTANA, fg=TINTA_BOTON, anchor="w")
        aviso.pack(fill="x")

        def cerrar(guardar=False):
            texto = " ".join(campo.get("1.0", "end-1c").split())
            if guardar and not texto:
                campo.bell()
                return "break"
            if guardar and texto != valor_inicial:
                actual = next((g for g in self._grupos.get(canal, []) if g["t"] == inicio), None)
                if actual is None:
                    aviso.configure(text="Este bloque salió del historial de Glass.")
                    return "break"
                with estado_lock:
                    correcciones[canal, inicio] = (grupo["texto_capturado"], texto)
                self._mostrar_capturas()
            self._editor = None
            editor.destroy()
            self.root.focus_set()
            return "break"

        for titulo, guardar in (("Guardar · Ctrl+Enter", True), ("Cancelar", False)):
            tk.Button(
                botones, text=titulo, command=lambda aplicar=guardar: cerrar(aplicar),
                bg=BOTON, fg=TINTA_BOTON, activebackground=BOTON_ACTIVO,
                activeforeground=TINTA_BOTON, relief="flat", padx=8, pady=4,
            ).pack(side="right", padx=(6, 0))
        editor.bind("<Control-Return>", lambda e: cerrar(True))
        editor.bind("<Escape>", lambda e: cerrar())
        editor.protocol("WM_DELETE_WINDOW", cerrar)
        editor.update_idletasks()
        x = max(0, self.root.winfo_rootx() + (self.root.winfo_width() - editor.winfo_reqwidth()) // 2)
        y = max(0, self.root.winfo_rooty() + (self.root.winfo_height() - editor.winfo_reqheight()) // 2)
        editor.geometry(f"+{x}+{y}")
        editor.deiconify()
        editor.lift()
        campo.focus_force()

    def _canales_visibles(self):
        canales = {}
        with estado_lock:
            cambios = dict(correcciones)
        for idioma, destino in (("en", "en_es"), ("es", "es_en")):
            canal = idioma + "_original"
            originales = []
            traducidos = {g["t"]: g for g in self._grupos.get(destino, [])}
            for grupo in self._grupos.get(canal, []):
                inicio = grupo["t"]
                cambio = cambios.get((canal, inicio))
                texto = texto_corregido(grupo["texto"], cambio)
                originales.append(dict(
                    grupo, canal=canal, idioma=idioma, texto=texto,
                    texto_capturado=grupo["texto"], marcas=[] if cambio else grupo["marcas"],
                ))
                traduccion = traducidos.get(inicio)
                if cambio and (traduccion is None or traduccion.get("texto_origen") != texto):
                    traducidos[inicio] = dict(t=inicio, texto="Actualizando traducción…", parcial=True,
                                               grupo=grupo["grupo"])
            canales[canal] = originales
            canales[destino] = [
                dict(grupo, idioma=idioma, traduccion=True)
                for _, grupo in sorted(traducidos.items())
            ]
        return canales

    def _mostrar_capturas(self):
        canales = self._canales_visibles()
        for clave, cuadro in self.cuadros.items():
            if self.modo == 3:
                cuadro._renderizar(canales[clave])
                cuadro.mostrar_estado(self._estados.get(clave))
                continue

            idiomas = ("en", "es") if clave == "chat" else (clave[:2],)
            bloques = []
            estados = []
            for idioma in idiomas:
                original = idioma + "_original"
                traduccion = "en_es" if idioma == "en" else "es_en"
                parejas = {}
                for canal in (original, traduccion):
                    for grupo in canales[canal]:
                        parejas.setdefault(grupo["t"], []).append(grupo)
                    nota = self._estados.get(canal)
                    if nota and nota != "OK":
                        estados.append(nota)
                bloques.extend(parejas.items())
            grupos = [
                dict(grupo, nuevo_bloque=(i == 0))
                for _, pareja in sorted(bloques, key=lambda bloque: bloque[0])
                for i, grupo in enumerate(pareja)
            ]
            cuadro._renderizar(grupos)
            cuadro.mostrar_estado(" · ".join(dict.fromkeys(estados)))

    def _procesar_cola(self):
        cambios = False
        try:
            while True:
                clave, valor = cola_ui.get_nowait()
                cambios = True
                if clave.endswith("_estado"):
                    self._estados[clave[:-7]] = valor
                elif isinstance(valor, list):
                    if clave.endswith("_original"):
                        valor = [
                            dict(grupo, t=grupo["t_inicio"])
                            for grupo in agrupar_por_minuto(valor)
                        ]
                        vigentes = {grupo["t"] for grupo in valor}
                        with estado_lock:
                            for canal, inicio in list(correcciones):
                                if canal == clave and inicio not in vigentes:
                                    del correcciones[canal, inicio]
                    self._grupos[clave] = valor
                else:
                    self._estados[clave] = valor
        except queue.Empty:
            pass
        if cambios:
            self._mostrar_capturas()
        if self.activo:
            self._cola_pendiente = self.root.after(30, self._procesar_cola)


    def cerrar(self):
        if not self.activo:
            return
        self.activo = False
        for pendiente in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.tk.call("after", "cancel", pendiente)
        detener.set()
        self._guardar_ajustes({
            "x": self.root.winfo_x(), "y": self.root.winfo_y(),
            "width": self.root.winfo_width(), "height": self.root.winfo_height(),
            "order": self._ordenes[3],
            "order_two": self._ordenes[2],
        })
        self.root.destroy()
        lt.detener()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    GlassInterpreterApp().run()