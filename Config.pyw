import tkinter as tk
from tkinter import colorchooser, font, ttk

from glass_apariencia import (
    ALTERNAR_TONOS, BOTON, BOTON_ACTIVO, COLORES, LIMITES, MOSTRAR_TITULOS,
    RUTA, SIEMPRE_ENCIMA, TINTA_BOTON, TITULOS_PANELES, TRADUCCIONES_EN_CURSIVA,
    VENTANA, TooltipTimestamp, aplicar_estilo,
    aplicar_titulo, bloque_bajo_raton, etiqueta_tono, guardar_apariencia,
    leer_apariencia, leer_ventana, migrar_ajustes, ordenes_paneles, prefijo_traduccion,
)


VISTAS = ("F1 · Chat", "F2 · Dos paneles", "F3 · Cuatro paneles")
MUESTRAS = (
    ("en", 0, "09:41:02", "The meeting starts in five minutes.", "La reunión empieza en cinco minutos."),
    ("es", 0, "09:41:08", "¿Puedes compartir el documento que mencionaste al principio de la reunión?",
     "Can you share the document you mentioned at the beginning of the meeting?"),
    ("en", 1, "09:41:15", "I’ll send it right away.", "Lo envío enseguida."),
)


class Configuracion:
    def __init__(self, root):
        self.root = root
        root.title("Ajustes de Glass")
        root.minsize(500, 700)
        root.configure(bg=VENTANA)
        root.option_add("*TCombobox*Listbox.background", BOTON)
        root.option_add("*TCombobox*Listbox.foreground", TINTA_BOTON)
        root.option_add("*TCombobox*Listbox.selectBackground", BOTON_ACTIVO)
        estilo = ttk.Style(root)
        estilo.theme_use("clam")
        estilo.configure(".", background=VENTANA, foreground=TINTA_BOTON)
        estilo.configure("TButton", background=BOTON, bordercolor=BOTON)
        estilo.map("TButton", background=[("active", BOTON_ACTIVO)])
        estilo.configure("TCheckbutton", indicatorbackground=BOTON, indicatorforeground=TINTA_BOTON)
        estilo.map("TCheckbutton", background=[("active", VENTANA)])
        estilo.configure("TCombobox", arrowcolor=TINTA_BOTON, bordercolor=BOTON,
                         selectbackground=BOTON, selectforeground=TINTA_BOTON)
        estilo.map("TCombobox", fieldbackground=[("readonly", BOTON)],
                   foreground=[("readonly", TINTA_BOTON)], background=[("readonly", BOTON)])
        icono = RUTA.with_name("Glass.ico")
        if icono.is_file():
            root.iconbitmap(str(icono))
        migrar_ajustes()
        self.ajustes = leer_apariencia()
        self.cambios = {}
        self.pendiente = None
        self.colores = {}
        self.controles = {}
        cuerpo = ttk.Frame(root, padding=16)
        cuerpo.pack(fill="both", expand=True)
        cuerpo.columnconfigure(1, weight=1)

        for fila, (clave, titulo) in enumerate(zip(COLORES, (
            "Fondo", "Transcripción en inglés", "Transcripción en español",
            "Traducciones", "Fondo de selección", "Texto seleccionado",
        ))):
            ttk.Label(cuerpo, text=titulo).grid(row=fila, column=0, sticky="w", pady=3)
            boton = tk.Button(cuerpo, width=12, command=lambda k=clave: self.elegir_color(k))
            boton.grid(row=fila, column=1, sticky="w")
            self.colores[clave] = boton

        fila = len(COLORES)
        self.alternar = tk.BooleanVar(value=self.ajustes["alternar_tonos"])
        ttk.Checkbutton(
            cuerpo, text="Alternar tonos por bloque", variable=self.alternar,
            command=lambda: self.cambiar("alternar_tonos", self.alternar.get()),
        ).grid(row=fila, column=0, sticky="w", pady=4)
        self.mostrar_titulos = tk.BooleanVar(value=self.ajustes["mostrar_titulos"])
        ttk.Checkbutton(
            cuerpo, text="Mostrar títulos", variable=self.mostrar_titulos,
            command=lambda: self.cambiar("mostrar_titulos", self.mostrar_titulos.get()),
        ).grid(row=fila, column=1, sticky="w", pady=4)
        fila += 1
        ttk.Label(cuerpo, text="Tipo de letra").grid(row=fila, column=0, sticky="w")
        self.fuente = tk.StringVar(value=self.ajustes["fuente"])
        fuentes = sorted({f for f in font.families(root) if not f.startswith("@")}, key=str.casefold)
        lista = ttk.Combobox(cuerpo, textvariable=self.fuente, values=fuentes, state="readonly")
        lista.grid(row=fila, column=1, sticky="ew", pady=4)
        lista.bind("<<ComboboxSelected>>", lambda e: self.cambiar("fuente", self.fuente.get()))

        titulos = (
            "Tamaño de letra (pt)", "Interlineado general (px)",
            "Interlineado entre transcripción y traducción (px)",
            "Reducción de traducción (pt)", "Sticky slider",
        )
        for fila, (clave, titulo) in enumerate(zip(LIMITES, titulos), start=fila + 1):
            minimo, maximo, _ = LIMITES[clave]
            ttk.Label(cuerpo, text=titulo).grid(row=fila, column=0, sticky="w", padx=(0, 12))
            variable = tk.IntVar(value=self.ajustes[clave])
            control = tk.Scale(
                cuerpo, from_=minimo, to=maximo, orient="horizontal", variable=variable,
                command=lambda valor, k=clave: self.cambiar(k, int(float(valor))),
                highlightthickness=0, background=VENTANA, foreground=TINTA_BOTON,
                troughcolor=BOTON, activebackground=BOTON_ACTIVO,
            )
            control.grid(row=fila, column=1, sticky="ew")
            self.controles[clave] = variable

        fila += 1
        ttk.Label(cuerpo, text="Vista de Glass").grid(row=fila, column=0, sticky="w")
        self.selector_vista = ttk.Combobox(cuerpo, values=VISTAS, state="readonly")
        self.selector_vista.current(leer_ventana()["view_mode"] - 1)
        self.selector_vista.grid(row=fila, column=1, sticky="ew", pady=4)
        self.selector_vista.bind("<<ComboboxSelected>>", self.cambiar_vista)

        fila += 1
        self.siempre_encima = tk.BooleanVar(value=self.ajustes["siempre_encima"])
        ttk.Checkbutton(
            cuerpo, text="Siempre encima", variable=self.siempre_encima,
            command=lambda: self.cambiar("siempre_encima", self.siempre_encima.get()),
        ).grid(row=fila, column=0, sticky="w", pady=4)
        self.traducciones_en_cursiva = tk.BooleanVar(value=self.ajustes["traducciones_en_cursiva"])
        ttk.Checkbutton(
            cuerpo, text="Traducciones en cursiva", variable=self.traducciones_en_cursiva,
            command=lambda: self.cambiar("traducciones_en_cursiva", self.traducciones_en_cursiva.get()),
        ).grid(row=fila, column=1, sticky="w", pady=4)
        self.vigilancia = root.after(250, self.actualizar_selector)

        fila += 1
        ttk.Label(cuerpo, text="Vista previa").grid(row=fila, column=0, sticky="w", pady=(12, 4))
        ttk.Button(cuerpo, text="Restablecer", command=self.restablecer).grid(row=fila, column=1, sticky="e")
        self.vista = tk.Frame(cuerpo, bg=VENTANA, height=160)
        self.vista.grid(row=fila + 1, column=0, columnspan=2, sticky="nsew")
        self.vista.pack_propagate(False)
        cuerpo.rowconfigure(fila + 1, weight=1)
        self.tooltip = TooltipTimestamp(root)
        self.paneles = {}
        self.disposicion = None
        self.estado = ttk.Label(cuerpo)
        self.estado.grid(row=fila + 2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        root.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.refrescar()

    def elegir_color(self, clave):
        _, color = colorchooser.askcolor(self.ajustes[clave], parent=self.root)
        if color:
            self.cambiar(clave, color)

    def cambiar(self, clave, valor):
        if self.ajustes[clave] != valor:
            self.ajustes[clave] = valor
            self.cambios[clave] = valor
            self.actualizar()

    def cambiar_vista(self, event):
        self.cambios["view_mode"] = self.selector_vista.current() + 1
        self.actualizar()

    def actualizar_selector(self):
        if "view_mode" not in self.cambios:
            vista = leer_ventana()["view_mode"] - 1
            if self.selector_vista.current() != vista:
                self.selector_vista.current(vista)
        if "interlineado" not in self.cambios:
            interlineado = leer_apariencia()["interlineado"]
            if self.ajustes["interlineado"] != interlineado:
                self.ajustes["interlineado"] = interlineado
                self.controles["interlineado"].set(interlineado)
                self.refrescar_vista()
        self.refrescar_vista(solo_disposicion=True)
        self.vigilancia = self.root.after(250, self.actualizar_selector)

    def refrescar_vista(self, solo_disposicion=False):
        modo = self.selector_vista.current() + 1
        ventana = leer_ventana()
        claves = ordenes_paneles(ventana)[modo]
        lado = "top" if modo == 3 and ventana["width"] < ventana["height"] else "left"
        disposicion = (tuple(claves), lado)
        if disposicion != self.disposicion:
            self.tooltip.ocultar()
            for panel in self.vista.winfo_children():
                panel.destroy()
            self.paneles.clear()
            self.disposicion = disposicion
            for clave in claves:
                self.crear_panel(clave, lado)
        elif solo_disposicion:
            return
        for clave, (titulo, texto) in self.paneles.items():
            aplicar_estilo(texto, self.ajustes)
            aplicar_titulo(titulo, texto, clave, self.ajustes)

    def crear_panel(self, clave, lado):
        marco = tk.Frame(self.vista, bg=VENTANA, width=1, height=1)
        marco.pack(side=lado, fill="both", expand=True, padx=1, pady=1)
        marco.pack_propagate(False)
        titulo = tk.Label(marco, text=TITULOS_PANELES[clave], bg=VENTANA, anchor="w", padx=6, pady=2)
        texto = tk.Text(marco, wrap="word", padx=6, pady=5, bd=0, highlightthickness=0)
        texto.pack(fill="both", expand=True)
        self.paneles[clave] = (titulo, texto)

        rangos = []
        for idioma, bloque, hora, original, traduccion in MUESTRAS:
            destino = "es" if idioma == "en" else "en"
            combinado = clave in ("chat", f"{idioma}_chat")
            if not combinado and clave not in (f"{idioma}_original", f"{idioma}_{destino}"):
                continue
            if rangos:
                texto.insert("end", "\n\n" if combinado else "\n")
            inicio = texto.index("end-1c")
            if combinado or clave.endswith("_original"):
                texto.insert("end", original, etiqueta_tono(idioma, False, bloque))
            if combinado or clave == f"{idioma}_{destino}":
                if combinado:
                    texto.insert("end", "\n")
                etiquetas = ("traduccion", etiqueta_tono(idioma, True, bloque))
                if combinado:
                    etiquetas += ("separacion",)
                texto.insert("end", prefijo_traduccion(clave, idioma) + traduccion, etiquetas)
            rangos.append((inicio, texto.index("end-1c"), f"[{hora}]"))

        texto.bind("<Motion>", lambda e: self.tooltip.seguir(e, bloque_bajo_raton(e, rangos)))
        texto.bind("<Leave>", lambda e: self.tooltip.ocultar())
        texto.configure(state="disabled")

    def refrescar(self):
        self.refrescar_vista()
        for clave, boton in self.colores.items():
            color = self.ajustes[clave]
            r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
            tinta = "black" if 299 * r + 587 * g + 114 * b > 140000 else "white"
            boton.configure(text=color.upper(), background=color, foreground=tinta,
                            activebackground=color, activeforeground=tinta)

    def actualizar(self):
        self.refrescar()
        if self.pendiente is None:
            self.pendiente = self.root.after(90, self.guardar)

    def guardar(self):
        self.pendiente = None
        try:
            ruta = guardar_apariencia(self.cambios)
        except OSError as error:
            self.estado.configure(text=f"No se pudieron guardar los ajustes. {error.strerror or error}")
            return False
        self.cambios.clear()
        self.estado.configure(text="Ajustes guardados" if ruta == RUTA
                              else "Ajustes guardados en tu perfil de Windows")
        return True

    def restablecer(self):
        self.ajustes = {
            "fuente": "Segoe UI", "alternar_tonos": ALTERNAR_TONOS,
            "mostrar_titulos": MOSTRAR_TITULOS, "siempre_encima": SIEMPRE_ENCIMA,
            "traducciones_en_cursiva": TRADUCCIONES_EN_CURSIVA, **COLORES,
        }
        self.alternar.set(ALTERNAR_TONOS)
        self.mostrar_titulos.set(MOSTRAR_TITULOS)
        self.siempre_encima.set(SIEMPRE_ENCIMA)
        self.traducciones_en_cursiva.set(TRADUCCIONES_EN_CURSIVA)
        self.ajustes.update({clave: base for clave, (_, _, base) in LIMITES.items()})
        self.cambios.update(self.ajustes)
        self.fuente.set(self.ajustes["fuente"])
        for clave, variable in self.controles.items():
            variable.set(self.ajustes[clave])
        self.actualizar()

    def cerrar(self):
        if self.pendiente is not None:
            self.root.after_cancel(self.pendiente)
        if self.cambios and not self.guardar():
            return
        self.root.after_cancel(self.vigilancia)
        self.root.destroy()


if __name__ == "__main__":
    ventana = tk.Tk()
    Configuracion(ventana)
    ventana.mainloop()
