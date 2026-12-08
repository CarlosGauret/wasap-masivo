"""Wasap Masivo - envío masivo de mensajes de WhatsApp con imágenes, videos y documentos."""
import base64
import io
import json
import os
import queue
import random
import sys
import threading
import time
import tkinter as tk
import traceback
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk
from PIL import Image, ImageOps

from contacts import (LOCAL_LEN, NO_COUNTRY, REPLY_BLOCK, Contact, classify_reply, code_from_label, country_from_phone, country_labels, export_report,
                      format_phone, has_country_code, normalize_phone, parse_text_detailed, read_file,
                      write_template)
from message import BUILTIN_VARS, VAR_RE, render
from wa_engine import EngineError, WhatsAppEngine, file_key, guess_kind, mime_of, resource_path
from ui_kit import (C, Dialog, F, ProblemDialog, bind_click, button, card, col, human_size, human_time, is_dark,
                    menu, page_header)
from crm import CRMPage, CRMStore, FollowPage, currency_for, is_example

APP_NAME = "Wasap Masivo"
VERSION = "1.0"
DATA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "WasapMasivo")
SESSION_FILE = os.path.join(DATA_DIR, "sesion.json")
LOG_FILE = os.path.join(DATA_DIR, "registro.txt")


STATUS_COLORS = {"Enviado": ("#12A150", "#25D366"), "Error": ("#D93036", "#E5484D"),
                 "No tiene WhatsApp": ("#C77700", "#F5A623"), "Tiene WhatsApp": ("#0A7CBF", "#53BDEB"),
                 "Enviando…": ("#A87A00", "#FFD54F"), "Pendiente": ("#111B21", "#E9EDEF"),
                 "Respondió SÍ": ("#0E8A5F", "#7CF5B5"), "Respondió": ("#1F6FB2", "#A5D8FF"),
                 "Pidió BAJA": ("#8B4FC9", "#C792EA"), "No molestar": ("#7C8A93", "#7C8A93")}
NO_SEND = ("Pidió BAJA", "No molestar")   # nunca se les envía
DND_FILE = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "WasapMasivo", "no_molestar.json")

EMOJIS = ["😀", "😁", "😂", "🤣", "😊", "😍", "😘", "😎", "🤩", "🥳", "😉", "🙂", "🤗", "🤔", "😮", "😢",
          "😭", "😡", "👍", "👎", "👏", "🙌", "🙏", "💪", "👋", "👉", "👇", "👆", "✌️", "🤝", "❤️", "🧡",
          "💛", "💚", "💙", "💜", "🖤", "💯", "🔥", "⭐", "✨", "🎉", "🎊", "🎁", "🎈", "📢", "📣", "🔔",
          "✅", "❌", "⚠️", "❗", "❓", "💰", "💵", "💳", "🛒", "🛍️", "🏷️", "📦", "🚚", "📞", "📱", "💬",
          "📍", "⏰", "📅", "🆕", "🆓", "🔝", "⚡", "🍕", "☕", "🎄", "🎅", "🌟", "💎", "🏆", "📸", "🎬"]

KEY_V = 86  # código de la tecla física V (Ctrl+V) en Windows, sin importar Mayúsculas ni el idioma del teclado

TYPE_LABELS = {"image": "Imagen", "video": "Video", "audio": "Audio", "document": "Documento"}
TYPE_ICONS = {"image": "🖼", "video": "🎬", "audio": "🎵", "document": "📄"}
LABEL_TO_TYPE = {v: k for k, v in TYPE_LABELS.items()}
TEXT_MODES = {"Como pie del 1er archivo": "caption", "En mensaje antes": "before", "En mensaje después": "after"}


FIX_NO_WHATSAPP = ("Revisa que el número esté bien escrito y con el país correcto. Si está bien, esa persona "
                   "no usa WhatsApp: quítalo de la lista.")

# (palabras clave del error técnico, motivo entendible, qué hacer)
ERROR_GUIDE = [
    (("no tiene whatsapp", "not on whatsapp", "isn't on whatsapp", "no está en whatsapp"),
     "El número no tiene WhatsApp", FIX_NO_WHATSAPP),
    (("navegador", "no such window", "invalid session", "target window already closed", "chrome not reachable",
      "disconnected: not connected to devtools", "session deleted"),
     "Se cerró el navegador",
     "No cierres la ventana de Chrome/Edge que abre el programa. Ve a «Conectar», vuelve a conectar y pulsa "
     "«Reintentar los que fallaron»."),
    (("not authenticated", "not logged", "logout", "unpaired", "conn.", "offline", "not connected", "desconect"),
     "WhatsApp se desconectó",
     "Revisa que tu teléfono tenga internet y WhatsApp abierto. Luego ve a «Conectar» y vuelve a conectar."),
    (("rate limit", "rate-limit", "ratelimit", "too many", "429", "spam", "banned"),
     "WhatsApp está limitando los envíos",
     "Detén el envío y espera unas horas. Después sube la «Espera entre mensajes» (30 s o más) y envía menos "
     "mensajes por día."),
    (("missing_file", "no such file", "filenotfound", "no se encontró un archivo"),
     "No se encontró un archivo adjunto",
     "El archivo se movió o se borró. Ve a «Mensaje», vuelve a agregarlo y pulsa «Reintentar los que fallaron»."),
    (("media", "upload", "too large", "file size", "filesize", "mimetype", "unsupported", "no se pudo preparar"),
     "No se pudo enviar el archivo",
     "El archivo es muy pesado o su formato no es compatible. Usa un video MP4 o una imagen JPG/PNG más "
     "liviana, o cambia su tipo a «Documento» en «Mensaje»."),
    (("chat", "wid", "invalid number", "invalid_number", "no se pudo abrir el chat"),
     "WhatsApp no pudo abrir el chat con este número",
     "Revisa que el número esté bien escrito y con el código de país correcto (en «Contactos», doble clic para "
     "editarlo)."),
    (("tiempo agotado", "timeout", "timed out"),
     "WhatsApp no respondió a tiempo",
     "Suele ser el internet lento. Revisa tu conexión y la del teléfono, y pulsa «Reintentar los que fallaron»."),
    (("botón", "selector", "element", "no such element", "stale"),
     "WhatsApp Web no terminó de cargar",
     "Espera a que WhatsApp Web cargue por completo y pulsa «Reintentar los que fallaron»."),
]


def friendly_error(e):
    """Convierte un error técnico en (qué pasó, qué hacer), en lenguaje simple."""
    text = (str(e) or type(e).__name__).replace("Message:", "").strip()
    msg = text.splitlines()[0] if text else type(e).__name__
    low = msg.lower()
    for keys, reason, fix in ERROR_GUIDE:
        if any(k in low for k in keys):
            return reason, fix
    return (f"Error inesperado: {msg[:120]}",
            "Pulsa «Reintentar los que fallaron». Si se repite, cierra y abre el programa y vuelve a conectar.")


def reports_dir():
    """Documentos\\Wasap Masivo\\Reportes (respeta la carpeta Documentos real, aunque esté en OneDrive)."""
    docs = None
    if sys.platform == "win32":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:
                docs = buf.value
        except Exception:  # noqa: BLE001
            docs = None
    folder = os.path.join(docs or os.path.expanduser("~"), "Wasap Masivo", "Reportes")
    os.makedirs(folder, exist_ok=True)
    return folder


# =============================================================================== Páginas
class ConnectPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self._qr_data = None
        page_header(self, "Conecta tu WhatsApp", "Vincula tu cuenta escaneando un código QR, igual que en WhatsApp Web.")
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=28, pady=(6, 24))
        body.grid_columnconfigure((0, 1), weight=1, uniform="c")
        body.grid_rowconfigure(0, weight=1)

        left = card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        ctk.CTkLabel(left, text="Cómo conectar", font=F(18, "bold")).pack(anchor="w", padx=24, pady=(22, 12))
        steps = ["Pulsa el botón verde «Conectar WhatsApp».",
                 "En tu teléfono abre WhatsApp ➜ menú ⋮ (o Configuración) ➜ Dispositivos vinculados.",
                 "Toca «Vincular un dispositivo» y escanea el código QR que aparece a la derecha.",
                 "¡Listo! La sesión queda guardada y la próxima vez se conecta solo."]
        for i, s in enumerate(steps, 1):
            row = ctk.CTkFrame(left, fg_color="transparent")
            row.pack(fill="x", padx=24, pady=5)
            ctk.CTkLabel(row, text=str(i), width=30, height=30, corner_radius=15, fg_color=C["teal"],
                         text_color="white", font=F(13, "bold")).pack(side="left", anchor="n")
            ctk.CTkLabel(row, text=s, font=F(13), wraplength=330, justify="left", anchor="w").pack(
                side="left", padx=12, fill="x")

        opt = ctk.CTkFrame(left, fg_color="transparent")
        opt.pack(fill="x", padx=24, pady=(18, 4))
        ctk.CTkLabel(opt, text="Navegador:", font=F(13), text_color=C["muted"]).pack(side="left")
        self.browser = ctk.CTkSegmentedButton(opt, values=["Automático", "Chrome", "Edge"], font=F(12),
                                              selected_color=C["teal"], selected_hover_color=C["teal_h"], unselected_color=C["card2"], unselected_hover_color=C["hover"], text_color=C["text"])
        self.browser.set(app.cfg.get("browser", "Automático"))
        self.browser.pack(side="left", padx=10)

        self.auto_hide = ctk.CTkSwitch(left, text="Ocultar el navegador cuando esté conectado", font=F(13),
                                       progress_color=C["teal"],
                                       command=lambda: setattr(app, "auto_hide_pref", bool(self.auto_hide.get())))
        if app.cfg.get("auto_hide", True):
            self.auto_hide.select()
        self.auto_hide.pack(anchor="w", padx=24, pady=8)

        self.connect_btn = button(left, "🔗  Conectar WhatsApp", app.connect, height=52, font=F(17, "bold"))
        self.connect_btn.pack(fill="x", padx=24, pady=(10, 8))

        tools = ctk.CTkFrame(left, fg_color="transparent")
        tools.pack(fill="x", padx=24, pady=(0, 20))
        tools.grid_columnconfigure((0, 1, 2), weight=1)
        self.view_btn = button(tools, "👁 Ver navegador", app.toggle_browser, "ghost", font=F(12))
        self.view_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        button(tools, "⏏ Desconectar", app.disconnect, "ghost", font=F(12)).grid(row=0, column=1, sticky="ew", padx=4)
        button(tools, "🚪 Cerrar sesión", app.logout, "ghost", font=F(12)).grid(row=0, column=2, sticky="ew", padx=(4, 0))

        right = card(body)
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        self.center = ctk.CTkFrame(right, fg_color="transparent")
        self.center.place(relx=0.5, rely=0.5, anchor="center")
        self.icon = ctk.CTkLabel(self.center, text="📱", font=F(72))
        self.icon.pack()
        self.qr = ctk.CTkLabel(self.center, text="")
        self.status_title = ctk.CTkLabel(self.center, text="Sin conectar", font=F(20, "bold"))
        self.status_title.pack(pady=(8, 2))
        self.status_sub = ctk.CTkLabel(self.center, text="Pulsa «Conectar WhatsApp» para empezar.", font=F(13),
                                       text_color=C["muted"], wraplength=360)
        self.status_sub.pack()
        self.progress = ctk.CTkProgressBar(self.center, mode="indeterminate", width=260, progress_color=C["teal"])
        self.next_btn = button(self.center, "Continuar ➜ Cargar contactos", lambda: app.show("contacts"),
                               height=44, font=F(14, "bold"))

    def set_state(self, state, me=None, qr=None):
        title, sub, icon = {
            "off": ("Sin conectar", "Pulsa «Conectar WhatsApp» para empezar.", "📱"),
            "starting": ("Abriendo el navegador…", "La primera vez puede tardar un poco.", "⏳"),
            "loading": ("Cargando WhatsApp Web…", "Espera unos segundos.", "⏳"),
            "qr": ("Escanea el código QR", "WhatsApp ➜ Dispositivos vinculados ➜ Vincular un dispositivo", ""),
            "syncing": ("Sincronizando chats…", "Ya casi está. No cierres WhatsApp en tu teléfono.", "🔄"),
            "ready": ("¡Conectado!", f"Cuenta: +{me}" if me else "Tu WhatsApp está listo para enviar.", "✅"),
        }.get(state, ("Sin conectar", "", "📱"))
        self.status_title.configure(text=title)
        self.status_sub.configure(text=sub)
        for w in (self.icon, self.qr, self.status_title, self.status_sub, self.progress, self.next_btn):
            w.pack_forget()
        if state == "qr" and qr:
            if qr != self._qr_data:
                self._qr_data = qr
                try:
                    img = Image.open(io.BytesIO(base64.b64decode(qr.split(",", 1)[1]))).convert("RGBA")
                    bg = Image.new("RGBA", img.size, "white")
                    img = Image.alpha_composite(bg, img).convert("RGB")
                    img = img.resize((img.width * 3, img.height * 3), Image.NEAREST)  # QR nítido
                    img = ImageOps.expand(img, border=48, fill="white")
                    self._qr_img = ctk.CTkImage(img, img, size=(280, 280))
                    self.qr.configure(image=self._qr_img)
                except Exception:  # noqa: BLE001
                    pass
            self.qr.pack(pady=(0, 6))
        else:
            self.icon.configure(text=icon or "📱")
            self.icon.pack()
        self.status_title.pack(pady=(8, 2))
        self.status_sub.pack()
        if state in ("starting", "loading", "syncing"):
            self.progress.pack(pady=14)
            self.progress.start()
        else:
            self.progress.stop()
        if state == "ready":
            self.next_btn.pack(pady=(18, 0))
        busy = state not in ("off",)
        self.connect_btn.configure(state="disabled" if busy else "normal",
                                   text="✅  Conectado" if state == "ready" else
                                   ("⏳  Conectando…" if busy else "🔗  Conectar WhatsApp"))


SAMPLE_LOCAL = {"51": "987654321", "54": "1123456789", "52": "5512345678", "57": "3001234567", "56": "912345678",
                "34": "612345678", "58": "4121234567", "593": "991234567", "598": "94123456", "595": "981123456",
                "591": "71234567", "55": "11912345678", "1": "2025550123", "502": "51234567", "504": "91234567",
                "503": "71234567", "505": "81234567", "506": "81234567", "507": "61234567", "53": "51234567"}


class ContactsPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        page_header(self, "Tus contactos", "Agrega los números a los que quieres enviar tu mensaje.")

        # ---- país (se aplica solo a los números sin código)
        ctry = card(self)
        ctry.pack(fill="x", padx=28, pady=(2, 10))
        ctk.CTkLabel(ctry, text="🌎", font=F(28)).pack(side="left", padx=(18, 10), pady=12)
        txt = ctk.CTkFrame(ctry, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True, pady=10)
        ctk.CTkLabel(txt, text="País de tus números", font=F(15, "bold"), anchor="w").pack(fill="x")
        self.country_hint = ctk.CTkLabel(txt, text="", font=F(12), text_color=C["muted"], anchor="w")
        self.country_hint.pack(fill="x")
        self.country = ctk.CTkComboBox(ctry, values=country_labels(), width=290, height=38, font=F(13),
                                       dropdown_font=F(13), state="readonly", button_color=C["teal"],
                                       button_hover_color=C["teal_h"], border_color=C["card2"], fg_color=C["side"],
                                       command=app.on_country_change)
        saved = app.cfg.get("country", NO_COUNTRY)
        if saved not in country_labels():  # etiqueta vieja o con tildes dañadas: se busca por el código
            cc = code_from_label(saved)
            saved = next((lb for lb in country_labels() if cc and code_from_label(lb) == cc), NO_COUNTRY)
        app._last_country = saved
        self.country.set(saved)
        self.country.pack(side="right", padx=18)
        self.update_country_hint()

        # ---- acciones
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=28, pady=(0, 10))
        button(bar, "📋  Pegar números", app.paste_dialog, height=40).pack(side="left", padx=(0, 6))
        button(bar, "📂  Importar Excel / CSV", app.import_file, "ghost", height=40).pack(side="left", padx=6)
        button(bar, "✍️  Agregar uno por uno", app.add_dialog, "ghost", height=40).pack(side="left", padx=6)
        button(bar, "📥  Plantilla Excel", app.save_template, "flat", height=40, font=F(12)).pack(side="left", padx=6)
        self.verify_btn = button(bar, "🔍  Verificar WhatsApp", app.verify_numbers, "ghost", height=40)
        self.verify_btn.pack(side="right")

        # ---- tabla
        tbl = card(self)
        tbl.pack(fill="both", expand=True, padx=28, pady=(0, 8))
        strip = ctk.CTkFrame(tbl, fg_color="transparent")
        strip.pack(fill="x", padx=12, pady=(10, 0))
        self.search = ctk.CTkEntry(strip, placeholder_text="🔍  Buscar por nombre o número…", width=280, height=34,
                                   font=F(12), fg_color=C["side"], border_color=C["card2"])
        self.search.pack(side="left")
        self.search.bind("<KeyRelease>", lambda e: self.refresh())
        button(strip, "🗑  Vaciar lista", app.clear_contacts, "flat", width=110, height=34,
               font=F(12)).pack(side="right")
        button(strip, "✖  Eliminar seleccionados", app.delete_selected, "flat", width=170, height=34,
               font=F(12)).pack(side="right", padx=4)
        button(strip, "📊  Pasar al Embudo", app.add_selected_to_crm, "flat", width=140, height=34,
               font=F(12)).pack(side="right", padx=4)
        ctk.CTkLabel(strip, text="Doble clic para editar · clic derecho para más opciones", font=F(11),
                     text_color=C["muted"]).pack(side="right", padx=10)

        body = ctk.CTkFrame(tbl, fg_color="transparent")
        body.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(body, columns=("n", "phone", "name", "status", "detail", "fix"), show="headings",
                                 selectmode="extended")
        for cname, text, w, anchor in (("n", "#", 46, "center"), ("phone", "Teléfono", 170, "w"),
                                       ("name", "Nombre", 170, "w"), ("status", "Estado", 140, "w"),
                                       ("detail", "Detalle", 230, "w"), ("fix", "👉 Qué hacer", 330, "w")):
            self.tree.heading(cname, text=text)
            self.tree.column(cname, width=w, anchor=anchor, stretch=cname in ("name", "detail", "fix"))
        self.apply_theme()
        sb = ctk.CTkScrollbar(body, command=self.tree.yview, button_color=C["card2"])
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=10)
        sb.pack(side="right", fill="y", padx=4, pady=10)
        self.tree.bind("<Double-1>", lambda e: app.edit_selected())
        self.tree.bind("<Delete>", lambda e: app.delete_selected())
        self.tree.bind("<Button-3>", self._context_menu)

        self.onboard = self._build_onboard(tbl)

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=28, pady=(0, 18))
        self.stats = ctk.CTkLabel(foot, text="", font=F(13), text_color=C["muted"])
        self.stats.pack(side="left")
        self.vprogress = ctk.CTkProgressBar(foot, width=200, progress_color=C["blue"])
        self.vlabel = ctk.CTkLabel(foot, text="", font=F(12), text_color=C["blue"])
        self.next_btn = button(foot, "Continuar ➜ Escribir mensaje", lambda: app.show("message"), height=40)
        self.next_btn.pack(side="right")
        self.resend_btn = button(foot, "🔂  Enviar de nuevo a todos", app.resend_all, "ghost", height=40)

    def _build_onboard(self, parent):
        ob = ctk.CTkFrame(parent, fg_color=C["card"], corner_radius=14)
        inner = ctk.CTkFrame(ob, fg_color="transparent")
        inner.place(relx=0.5, rely=0.47, anchor="center")
        ctk.CTkLabel(inner, text="¿Cómo quieres agregar tus números?", font=F(22, "bold")).pack()
        ctk.CTkLabel(inner, text="Elige una opción. Puedes combinarlas y agregar más cuando quieras.", font=F(13),
                     text_color=C["muted"]).pack(pady=(2, 20))
        row = ctk.CTkFrame(inner, fg_color="transparent")
        row.pack()
        options = (("📋", "Pegar una lista", "Copia los números desde Excel, WhatsApp o un bloc de notas y pégalos.",
                    self.app.paste_dialog, "MÁS RÁPIDO"),
                   ("📂", "Importar Excel / CSV", "Usa un archivo con una columna de teléfonos.",
                    self.app.import_file, None),
                   ("✍️", "Escribir a mano", "Agrega los números uno por uno.", self.app.add_dialog, None))
        for i, (icon, title, desc, cmd, badge) in enumerate(options):
            self._option_card(row, icon, title, desc, cmd, badge).grid(row=0, column=i, padx=8)
        ctk.CTkLabel(inner, text="💡 Truco: copia tus números y presiona  Ctrl + V  en esta pantalla.",
                     font=F(13), text_color=C["blue"]).pack(pady=(22, 4))
        link = ctk.CTkButton(inner, text="📥 ¿Prefieres Excel? Descarga la plantilla (teléfono y nombre)",
                             command=self.app.save_template, fg_color="transparent", hover_color=C["card2"],
                             text_color=C["muted"], font=F(12))
        link.pack()
        return ob

    def _option_card(self, parent, icon, title, desc, command, badge):
        hl = bool(badge)
        border = C["teal"] if hl else C["card2"]
        f = ctk.CTkFrame(parent, width=250, height=220, fg_color=C["side"], corner_radius=16, border_width=2,
                         border_color=border, cursor="hand2")
        f.pack_propagate(False)
        if badge:
            ctk.CTkLabel(f, text=badge, font=F(10, "bold"), fg_color=C["teal"], text_color="white", corner_radius=8,
                         height=20, cursor="hand2").pack(pady=(12, 0))
        else:
            ctk.CTkFrame(f, fg_color="transparent", height=32).pack()
        ctk.CTkLabel(f, text=icon, font=F(40), cursor="hand2").pack(pady=(6, 4))
        ctk.CTkLabel(f, text=title, font=F(16, "bold"), cursor="hand2").pack()
        ctk.CTkLabel(f, text=desc, font=F(12), text_color=C["muted"], wraplength=210, justify="center",
                     cursor="hand2").pack(pady=(6, 0), padx=12)
        bind_click(f, command, lambda: f.configure(border_color=C["green"], fg_color=C["card2"]),
                   lambda: f.configure(border_color=border, fg_color=C["side"]))
        return f

    def explain_selected(self):
        sel = self.selected_indexes()
        if not sel:
            return
        c = self.app.contacts[sel[0]]
        if c.advice:
            ProblemDialog(self.app, f"{format_phone(c.phone)}  {c.name}".strip(), f"{c.status}: {c.detail}", c.advice)
        elif c.status == "Enviado":
            self.app.toast(f"✔ Este mensaje se envió bien ({c.detail}). No hay que hacer nada.")
        else:
            self.app.toast(f"Este contacto está «{c.status}». No tiene ningún problema.", "info")

    def _context_menu(self, event):
        row = self.tree.identify_row(event.y)
        if not row:
            return
        if row not in self.tree.selection():
            self.tree.selection_set(row)
        app = self.app
        m = menu(self)  # se crea al abrirlo para usar los colores del modo actual
        m.add_command(label="❓  ¿Qué pasó y qué hago?", command=self.explain_selected)
        m.add_command(label="✏️  Editar", command=app.edit_selected)
        m.add_command(label="🔂  Volver a enviarle (marcar como pendiente)", command=app.mark_pending)
        m.add_command(label="📊  Pasar al Embudo (CRM)", command=app.add_selected_to_crm)
        m.add_command(label="🚫  No volver a escribirle (No molestar)", command=app.add_selected_to_dnd)
        m.add_command(label="✅  Quitar de «No molestar»", command=app.remove_selected_from_dnd)
        m.add_separator()
        m.add_command(label="✖  Eliminar", command=app.delete_selected)
        m.tk_popup(event.x_root, event.y_root)

    def apply_theme(self):
        for st, color in STATUS_COLORS.items():
            self.tree.tag_configure(st, foreground=col(color))

    def update_country_hint(self):
        cc = code_from_label(self.country.get())
        if cc:
            local = SAMPLE_LOCAL.get(cc, "912345678")
            sample = normalize_phone(local, cc)
            self.country_hint.configure(
                text=f"Escribe los números sin código de país: {local}  ➜  se guarda como {format_phone(sample)}",
                text_color=C["muted"])
        else:
            self.country_hint.configure(text="⚠ Elige tu país para no tener que escribir el código en cada número.",
                                        text_color=C["amber"])

    def refresh(self):
        q = self.search.get().strip().lower()
        qd = "".join(ch for ch in q if ch.isdigit())
        self.tree.delete(*self.tree.get_children())
        for i, c in enumerate(self.app.contacts):
            if q and not ((qd and qd in c.phone) or q in (c.name or "").lower()):
                continue
            self.tree.insert("", "end", iid=str(i), values=self._values(i, c), tags=(c.status,))
        if self.app.contacts:
            self.onboard.place_forget()
        else:
            self.onboard.place(x=0, y=0, relwidth=1, relheight=1)
            self.onboard.lift()
        self.update_stats()

    @staticmethod
    def _values(i, c):
        return (i + 1, format_phone(c.phone), c.name, c.status, c.detail, c.advice)

    def update_row(self, i):
        if self.tree.exists(str(i)):
            c = self.app.contacts[i]
            self.tree.item(str(i), values=self._values(i, c), tags=(c.status,))

    def update_stats(self):
        cs = self.app.contacts
        count = lambda s: sum(1 for c in cs if c.status == s)  # noqa: E731
        # el botón de reenviar solo aparece cuando ya hay mensajes enviados y no queda nada pendiente
        pending = count("Pendiente") + count("Tiene WhatsApp") + count("Error")
        if self.app._resendable() and not pending:
            self.resend_btn.pack(side="right", padx=8)
        else:
            self.resend_btn.pack_forget()
        if not cs:
            self.stats.configure(text="")
            return
        sent = sum(count(s) for s in ("Enviado", "Respondió SÍ", "Respondió", "Pidió BAJA"))
        text = (f"👥 {len(cs)} contactos     ⏳ {count('Pendiente') + count('Tiene WhatsApp')} pendientes"
                f"     ✔ {sent} enviados     ✖ {count('Error')} con error"
                f"     ⚠ {count('No tiene WhatsApp')} sin WhatsApp")
        if count("Respondió SÍ"):
            text += f"     ✅ {count('Respondió SÍ')} dijeron SÍ"
        blocked = count("Pidió BAJA") + count("No molestar")
        if blocked:
            text += f"     🚫 {blocked} no molestar"
        self.stats.configure(text=text)

    def selected_indexes(self):
        return sorted(int(i) for i in self.tree.selection())


class PasteDialog(Dialog):
    """Pegar una lista con vista previa en vivo de cada número."""

    def __init__(self, app, initial=""):
        super().__init__(app, "Pegar números", 940, 620)
        self._job = None
        self._new = []
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=22, pady=(18, 6))
        ctk.CTkLabel(head, text="📋  Pega tu lista de números", font=F(20, "bold")).pack(anchor="w")
        ctk.CTkLabel(head, text="Un número por línea o separados por comas. Si quieres, escribe el nombre al lado "
                                "(ej.: «Juan 987654321»).", font=F(12), text_color=C["muted"]).pack(anchor="w")

        tools = ctk.CTkFrame(self, fg_color="transparent")
        tools.pack(fill="x", padx=22, pady=(6, 8))
        button(tools, "📋  Pegar del portapapeles", self.paste_clipboard, height=34, font=F(12, "bold")).pack(side="left")
        button(tools, "🧽  Limpiar", self.clear, "flat", height=34, font=F(12)).pack(side="left", padx=6)
        self.country = ctk.CTkComboBox(tools, values=country_labels(), width=260, height=34, font=F(12),
                                       dropdown_font=F(12), state="readonly", button_color=C["teal"],
                                       border_color=C["card2"], fg_color=C["card"], command=self.country_changed)
        self.country.set(app.pages["contacts"].country.get())
        self.country.pack(side="right")
        ctk.CTkLabel(tools, text="País:", font=F(12), text_color=C["muted"]).pack(side="right", padx=6)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=22)
        body.grid_columnconfigure((0, 1), weight=1, uniform="p")
        body.grid_rowconfigure(0, weight=1)

        left = card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        ctk.CTkLabel(left, text="Tu lista", font=F(13, "bold"), text_color=C["muted"]).pack(anchor="w", padx=14,
                                                                                         pady=(10, 0))
        self.box = ctk.CTkTextbox(left, font=F(14), fg_color=C["side"], wrap="none")
        self.box.pack(fill="both", expand=True, padx=10, pady=10)
        self.placeholder = ctk.CTkLabel(self.box, text="Pega aquí (Ctrl + V)…\n\n987654321\n912345678\n"
                                                       "Juan 956123456\nMaría, 945678123",
                                        font=F(14), text_color=C["faint"], justify="left", fg_color=C["side"])
        self.placeholder.bind("<Button-1>", lambda e: self.box.focus_set())
        for ev in ("<KeyRelease>", "<<Paste>>", "<<Cut>>"):
            self.box.bind(ev, lambda e: self.schedule())

        right = card(body)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        ctk.CTkLabel(right, text="Así se van a guardar", font=F(13, "bold"), text_color=C["muted"]).pack(
            anchor="w", padx=14, pady=(10, 0))
        self.summary = ctk.CTkLabel(right, text="", font=F(14, "bold"), anchor="w", justify="left")
        self.summary.pack(fill="x", padx=14, pady=(4, 0))
        self.preview = ctk.CTkTextbox(right, font=("Consolas", 13), fg_color=C["side"], wrap="none")
        self.preview.pack(fill="both", expand=True, padx=10, pady=10)
        for tag, color in (("ok", C["green"]), ("dup", C["muted"]), ("bad", C["red"]), ("warn", C["amber"])):
            self.preview.tag_config(tag, foreground=col(color))

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=22, pady=14)
        self.add_btn = button(foot, "Agregar contactos", self.confirm, height=46, font=F(15, "bold"))
        self.add_btn.pack(side="right")
        button(foot, "Cancelar", self.destroy, "flat", height=46, width=110).pack(side="right", padx=8)

        if initial:
            self.box.insert("1.0", initial)
        self.update_preview()
        self.after(300, self.box.focus_set)

    def paste_clipboard(self):
        try:
            text = self.clipboard_get()
        except tk.TclError:
            text = ""
        if not text.strip():
            self.summary.configure(text="El portapapeles está vacío. Copia tus números primero.", text_color=C["amber"])
            return
        if self.box.get("1.0", "end-1c").strip():
            self.box.insert("end", "\n")
        self.box.insert("end", text)
        self.update_preview()

    def clear(self):
        self.box.delete("1.0", "end")
        self.update_preview()

    def country_changed(self, label):
        self.app.pages["contacts"].country.set(label)
        self.app.on_country_change(label)
        self.update_preview()

    def schedule(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(200, self.update_preview)

    def update_preview(self):
        self._job = None
        text = self.box.get("1.0", "end-1c")
        if text.strip():
            self.placeholder.place_forget()
        else:
            self.placeholder.place(x=8, y=6)
        cc = code_from_label(self.country.get())
        rows = [(line, c, "" if c else "bad") for line, c in parse_text_detailed(text, cc)]
        self._new = render_preview(self.preview, self.summary, self.add_btn, rows, cc, self.app.contacts,
                                   "Pega tus números a la izquierda para ver la vista previa.")

    def confirm(self):
        if not self._new:
            return
        new = list(self._new)
        self.destroy()
        self.app.add_contacts(new)


def render_preview(box, summary, add_btn, rows, cc, existing, empty_text):
    """Muestra cómo se guardará cada número. rows: [(etiqueta, Contact | None, motivo)]. Devuelve los nuevos."""
    known = {c.phone for c in existing}
    seen, new = set(), []
    bad = dup = examples = no_cc = 0
    box.configure(state="normal")
    box.delete("1.0", "end")
    for n, (label, c, why) in enumerate(rows):
        show = n < 600
        if why == "example":
            examples += 1
            if show:
                box.insert("end", f"↷  {label[:30]:<30}  ejemplo, se omite\n", "dup")
        elif c is None:
            bad += 1
            if show:
                box.insert("end", f"✖  {label[:30]:<30}  no es un número válido\n", "bad")
        elif c.phone in known or c.phone in seen:
            dup += 1
            if show:
                box.insert("end", f"•  {format_phone(c.phone):<20}  repetido\n", "dup")
        else:
            seen.add(c.phone)
            new.append(c)
            lacks = not cc and not has_country_code(c.raw)
            no_cc += lacks
            if show:
                box.insert("end", f"✔  {format_phone(c.phone):<20}  {c.name}\n", "warn" if lacks else "ok")
    if len(rows) > 600:
        box.insert("end", f"… y {len(rows) - 600} filas más\n", "dup")
    box.configure(state="disabled")

    if not rows:
        summary.configure(text=empty_text, text_color=C["muted"])
    else:
        parts = [f"✔ {len(new)} listos"]
        if dup:
            parts.append(f"• {dup} repetidos")
        if bad:
            parts.append(f"✖ {bad} no válidos")
        if examples:
            parts.append(f"↷ {examples} de ejemplo (se omiten)")
        msg = "     ".join(parts)
        if no_cc:
            msg += f"\n⚠ {no_cc} números sin código de país: elige el país arriba."
        summary.configure(text=msg, text_color=C["amber"] if no_cc else C["text"])
    n = len(new)
    add_btn.configure(state="normal" if n else "disabled",
                      text=f"✔  Agregar {n} contacto{'s' if n != 1 else ''}" if n else "Agregar contactos")
    return new


class ImportDialog(Dialog):
    """Confirma una importación: eliges el país y ves cómo quedará cada número antes de agregarlos."""

    def __init__(self, app, path, builder):
        super().__init__(app, "Importar contactos", 780, 660)
        self.builder = builder
        self._new = []
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=24, pady=(18, 8))
        ctk.CTkLabel(head, text="📂  Importar contactos", font=F(20, "bold")).pack(anchor="w")
        ctk.CTkLabel(head, text=os.path.basename(path), font=F(12), text_color=C["muted"]).pack(anchor="w")

        step1 = card(self)
        step1.pack(fill="x", padx=24, pady=(4, 10))
        ctk.CTkLabel(step1, text="1", width=30, height=30, corner_radius=15, fg_color=C["teal"],
                     text_color="white", font=F(13, "bold")).pack(side="left", padx=(16, 10), pady=14)
        t = ctk.CTkFrame(step1, fg_color="transparent")
        t.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(t, text="¿De qué país son estos números?", font=F(15, "bold"), anchor="w").pack(fill="x")
        self.hint = ctk.CTkLabel(t, text="", font=F(12), text_color=C["muted"], anchor="w")
        self.hint.pack(fill="x")
        self.country = ctk.CTkComboBox(step1, values=country_labels(), width=280, height=40, font=F(13),
                                       dropdown_font=F(13), state="readonly", button_color=C["teal"],
                                       button_hover_color=C["teal_h"], border_color=C["card2"], fg_color=C["side"],
                                       command=self.country_changed)
        current = app.pages["contacts"].country.get()
        if not code_from_label(current) and app.me:
            current = country_from_phone(app.me) or current
        self.country.set(current)
        self.country.pack(side="right", padx=16)

        step2 = card(self)
        step2.pack(fill="both", expand=True, padx=24)
        row = ctk.CTkFrame(step2, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(14, 0))
        ctk.CTkLabel(row, text="2", width=30, height=30, corner_radius=15, fg_color=C["teal"],
                     text_color="white", font=F(13, "bold")).pack(side="left", padx=(0, 10))
        ctk.CTkLabel(row, text="Revisa cómo se van a guardar", font=F(15, "bold")).pack(side="left")
        self.summary = ctk.CTkLabel(step2, text="", font=F(14, "bold"), anchor="w", justify="left")
        self.summary.pack(fill="x", padx=16, pady=(8, 0))
        self.preview = ctk.CTkTextbox(step2, font=("Consolas", 13), fg_color=C["side"], wrap="none")
        self.preview.pack(fill="both", expand=True, padx=12, pady=12)
        for tag, color in (("ok", C["green"]), ("dup", C["muted"]), ("bad", C["red"]), ("warn", C["amber"])):
            self.preview.tag_config(tag, foreground=col(color))

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=24, pady=14)
        self.add_btn = button(foot, "Agregar contactos", self.confirm, height=46, font=F(15, "bold"))
        self.add_btn.pack(side="right")
        button(foot, "Cancelar", self.destroy, "flat", height=46, width=110).pack(side="right", padx=8)
        self.bind("<Escape>", lambda e: self.destroy())
        self.country_changed(self.country.get(), sync=False)

    def country_changed(self, label, sync=True):
        cc = code_from_label(label)
        if cc:
            self.hint.configure(text=f"Se agregará +{cc} a los números que no tengan código de país.",
                                text_color=C["muted"])
        else:
            self.hint.configure(text="⚠ Sin país: los números deben venir con su código (ej.: +51 987654321).",
                                text_color=C["amber"])
        if sync:
            self.app.pages["contacts"].country.set(label)
            self.app.on_country_change(label)
        self._new = render_preview(self.preview, self.summary, self.add_btn, self.builder(cc), cc,
                                   self.app.contacts, "El archivo no tiene filas.")

    def confirm(self):
        if not self._new:
            return
        label = self.country.get()
        if label != self.app.pages["contacts"].country.get():
            self.app.pages["contacts"].country.set(label)
            self.app.on_country_change(label)
        new = list(self._new)
        self.destroy()
        self.app.add_contacts(new, source=" desde el archivo")


class AddDialog(Dialog):
    """Agregar contactos uno por uno (o editar uno), con validación en vivo."""

    def __init__(self, app, contact=None):
        super().__init__(app, "Editar contacto" if contact else "Agregar contactos", 500, 440)
        self.contact = contact
        self.added = 0
        ctk.CTkLabel(self, text="✏️  Editar contacto" if contact else "✍️  Agregar un número",
                     font=F(19, "bold")).pack(anchor="w", padx=24, pady=(20, 12))
        ctk.CTkLabel(self, text="Número de WhatsApp", font=F(12), text_color=C["muted"]).pack(anchor="w", padx=24)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=24, pady=(2, 0))
        self.prefix = ctk.CTkLabel(row, text="", width=74, height=44, corner_radius=10, fg_color=C["card2"],
                                   font=F(16, "bold"))
        self.prefix.pack(side="left", padx=(0, 6))
        self.phone = ctk.CTkEntry(row, height=44, font=F(17), fg_color=C["card"], border_color=C["card2"])
        self.phone.pack(side="left", fill="x", expand=True)
        self.check = ctk.CTkLabel(self, text="", font=F(12), anchor="w")
        self.check.pack(fill="x", padx=24, pady=(4, 8))
        ctk.CTkLabel(self, text="Nombre (opcional)", font=F(12), text_color=C["muted"]).pack(anchor="w", padx=24)
        self.name = ctk.CTkEntry(self, height=40, font=F(14), fg_color=C["card"], border_color=C["card2"],
                                 placeholder_text="Ej.: Juan Pérez")
        self.name.pack(fill="x", padx=24, pady=(2, 16))

        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.pack(fill="x", padx=24)
        if contact:
            button(btns, "💾  Guardar cambios", self.save, height=44).pack(fill="x")
            self.phone.insert(0, contact.raw if contact.raw and not has_country_code(contact.raw)
                              else "+" + contact.phone)
            self.name.insert(0, contact.name)
        else:
            button(btns, "✔  Guardar y agregar otro", self.save, height=44).pack(side="left", fill="x", expand=True)
            button(btns, "Listo", self.destroy, "ghost", height=44, width=100).pack(side="left", padx=(8, 0))
        self.counter = ctk.CTkLabel(self, text="", font=F(12), text_color=C["green"])
        self.counter.pack(pady=(10, 0))
        ctk.CTkLabel(self, text="Enter = siguiente campo / guardar   ·   Esc = cerrar", font=F(11),
                     text_color=C["muted"]).pack(side="bottom", pady=10)

        self.phone.bind("<KeyRelease>", lambda e: self.validate())
        self.phone.bind("<Return>", lambda e: self.name.focus_set())
        self.name.bind("<Return>", lambda e: self.save())
        self.bind("<Escape>", lambda e: self.destroy())
        self.validate()
        self.after(300, self.phone.focus_set)

    def cc(self):
        return code_from_label(self.app.pages["contacts"].country.get())

    def validate(self):
        cc, text = self.cc(), self.phone.get().strip()
        typed_cc = has_country_code(text)
        self.prefix.configure(text="+" + cc if cc and not typed_cc else "🌐",
                              text_color=C["text"] if cc and not typed_cc else C["muted"])
        if not text:
            self.check.configure(text="Escribe el número sin código de país" if cc else
                                 "Escribe el número con código de país (ej.: +51 987654321)", text_color=C["muted"])
            return None
        p = normalize_phone(text, cc)
        if not p:
            digits = len("".join(ch for ch in text if ch.isdigit()).lstrip("0"))
            lo, hi = LOCAL_LEN.get(cc, (0, 0))
            if cc and not typed_cc and lo and digits < lo:
                msg = f"Faltan {lo - digits} dígito{'s' if lo - digits != 1 else ''} (los números de este país tienen {lo})"
            elif cc and not typed_cc and hi and digits > hi:
                msg = f"Sobran {digits - hi} dígito{'s' if digits - hi != 1 else ''} (los números de este país tienen {hi})"
            else:
                msg = "Número incompleto o no válido"
            self.check.configure(text="✖  " + msg, text_color=C["red"])
            return None
        dup = any(c.phone == p and c is not self.contact for c in self.app.contacts)
        if dup:
            self.check.configure(text=f"•  {format_phone(p)} ya está en tu lista", text_color=C["amber"])
        else:
            self.check.configure(text=f"✔  Se guardará como {format_phone(p)}", text_color=C["green"])
        return p

    def save(self):
        p = self.validate()
        if not p:
            self.phone.focus_set()
            return
        if any(c.phone == p and c is not self.contact for c in self.app.contacts):
            self.phone.focus_set()
            return
        raw, name = self.phone.get().strip(), self.name.get().strip()
        if self.contact:
            c = self.contact
            if c.phone != p:
                c.status, c.detail = "Pendiente", ""
            c.phone, c.name, c.raw = p, name, raw
            self.destroy()
            self.app.contacts_changed()
            self.app.toast("✔ Contacto actualizado")
            return
        self.app.add_contacts([Contact(phone=p, name=name, raw=raw)], quiet=True)
        self.added += 1
        self.counter.configure(text=f"✔ {format_phone(p)} agregado   ·   {self.added} en total")
        self.phone.delete(0, "end")
        self.name.delete(0, "end")
        self.validate()
        self.phone.focus_set()


class FinishDialog(Dialog):
    """Pantalla final: resumen, números que fallaron, reporte guardado y qué hacer después."""

    def __init__(self, app, stats, stopped, reason, campaign, report):
        problems = [c for c in campaign if c.status in ("Error", "No tiene WhatsApp")]
        super().__init__(app, "Resultado del envío", 760, 700 if problems else 520)
        self.report = report
        self.pending = stats["pending"]
        finished = not stopped and not reason
        icon = "🎉" if finished and not problems else ("🏁" if finished else "⏹")
        title = "¡Envío terminado!" if finished else "Envío detenido"
        if reason:
            sub = reason
        elif stopped:
            sub = f"Lo detuviste. Quedan {self.pending} sin enviar: puedes seguir después con «Iniciar envío»."
        else:
            sub = f"Se procesaron {len(campaign)} contactos en {human_time(stats['elapsed'])}."

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=26, pady=(20, 10))
        ctk.CTkLabel(head, text=icon, font=F(44)).pack(side="left", padx=(0, 14))
        t = ctk.CTkFrame(head, fg_color="transparent")
        t.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(t, text=title, font=F(24, "bold"), anchor="w").pack(fill="x")
        ctk.CTkLabel(t, text=sub, font=F(13), text_color=C["amber"] if reason else C["muted"], anchor="w",
                     justify="left", wraplength=560).pack(fill="x")

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=26, pady=6)
        row.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="k")
        last = ("Sin enviar", self.pending, C["text"]) if stopped or reason else \
               ("Duración", human_time(stats["elapsed"]), C["text"])
        for i, (label, value, color) in enumerate((("Enviados", stats["sent"], C["green"]),
                                                   ("Con error", stats["failed"], C["red"]),
                                                   ("Sin WhatsApp", stats["skipped"], C["amber"]), last)):
            k = card(row)
            k.grid(row=0, column=i, sticky="ew", padx=4)
            ctk.CTkLabel(k, text=str(value), font=F(26, "bold"), text_color=color).pack(pady=(12, 0))
            ctk.CTkLabel(k, text=label, font=F(12), text_color=C["muted"]).pack(pady=(0, 12))

        if problems:
            ctk.CTkLabel(self, text="Qué pasó con los que no se enviaron y qué hacer:", font=F(13, "bold"),
                         anchor="w").pack(fill="x", padx=26, pady=(12, 4))
            box = ctk.CTkTextbox(self, font=F(13), fg_color=C["card"], wrap="word", height=170)
            box.pack(fill="both", expand=True, padx=26)
            box.tag_config("err", foreground=col("red"))
            box.tag_config("warn", foreground=col("amber"))
            box.tag_config("fix", foreground=col("green"))
            box.tag_config("num", foreground=col("muted"))
            groups = {}
            for c in problems:  # agrupados por motivo: una sola explicación para todos los números iguales
                groups.setdefault((c.status, c.detail or c.status, c.advice), []).append(c)
            for (status, detail, fix), items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
                tag = "err" if status == "Error" else "warn"
                mark = "✖" if tag == "err" else "⚠"
                box.insert("end", f"{mark}  {detail}  ({len(items)} número{'s' if len(items) != 1 else ''})\n", tag)
                if fix:
                    box.insert("end", f"     👉 Qué hacer: {fix}\n", "fix")
                nums = ", ".join(f"{format_phone(c.phone)}{' ' + c.name if c.name else ''}" for c in items[:30])
                more = f" y {len(items) - 30} más" if len(items) > 30 else ""
                box.insert("end", f"     {nums}{more}\n\n", "num")
            box.configure(state="disabled")

        rep = card(self)
        rep.pack(fill="x", padx=26, pady=(14, 8))
        if report:
            ctk.CTkLabel(rep, text="📊", font=F(26)).pack(side="left", padx=(14, 8), pady=10)
            info = ctk.CTkFrame(rep, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True)
            ctk.CTkLabel(info, text="Reporte guardado automáticamente", font=F(13, "bold"), anchor="w").pack(fill="x")
            ctk.CTkLabel(info, text="Documentos › Wasap Masivo › Reportes › " + os.path.basename(report), font=F(11),
                         text_color=C["muted"], anchor="w").pack(fill="x")
            button(rep, "💾 Guardar copia…", self.save_copy, "ghost", height=36, font=F(12)).pack(side="right", padx=(4, 12))
            button(rep, "📊 Abrir reporte", self.open_report, height=36, font=F(12, "bold")).pack(side="right", padx=4)
        else:
            ctk.CTkLabel(rep, text="⚠ No se pudo guardar el reporte automático.\n👉 Pulsa «Guardar reporte…» y "
                                   "elige otra carpeta (por ejemplo el Escritorio).", font=F(12),
                         text_color=C["amber"], justify="left").pack(side="left", padx=14, pady=10)
            button(rep, "💾 Guardar reporte…", lambda: app.export_report(), height=36).pack(side="right", padx=12)

        if "*BAJA*" in app.pages["message"].get_text() and stats["sent"]:
            ctk.CTkLabel(self, text="💡 Las respuestas se detectan solas mientras el programa esté abierto y conectado: "
                                    "la tarjeta del cliente parpadea en «Embudo (CRM)». Si cierras el programa, al "
                                    "volver pulsa «📥 Revisar respuestas» en la página Enviar.",
                         font=F(12), text_color=C["blue"], anchor="w", justify="left", wraplength=700).pack(
                fill="x", padx=26)

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=26, pady=(6, 18))
        button(foot, "🏠  Volver al inicio (nueva lista)", self.go_home, height=46, font=F(14, "bold")).pack(
            side="right")
        if stats["failed"]:
            label = "🔁  Reintentar el que falló" if stats["failed"] == 1 else \
                f"🔁  Reintentar los {stats['failed']} que fallaron"
            button(foot, label, self.retry, "warn", height=46,
                   font=F(13, "bold")).pack(side="right", padx=8)
        button(foot, "Cerrar", self.destroy, "flat", height=46, width=90).pack(side="left")

    def open_report(self):
        try:
            os.startfile(self.report)
        except OSError as e:
            ProblemDialog(self.app, "No se pudo abrir el reporte", "Windows no encontró un programa para abrirlo.",
                          "Necesitas Excel, LibreOffice o Google Sheets. El archivo está en Documentos › Wasap "
                          "Masivo › Reportes: puedes abrirlo o enviarlo desde ahí.", str(e))

    def save_copy(self):
        path = filedialog.asksaveasfilename(parent=self, title="Guardar copia del reporte", defaultextension=".xlsx",
                                            initialfile=os.path.basename(self.report), filetypes=[("Excel", "*.xlsx")])
        if path:
            import shutil
            try:
                shutil.copyfile(self.report, path)
                self.app.toast("💾 Copia del reporte guardada")
            except OSError as e:
                ProblemDialog(self.app, "No se pudo guardar la copia", "Esa carpeta no permite guardar o el "
                              "archivo está abierto.", "Cierra el archivo si está abierto en Excel, o elige otra "
                              "carpeta (por ejemplo el Escritorio).", str(e))

    def retry(self):
        self.destroy()
        self.app.retry_failed(auto_start=True)

    def go_home(self):
        if self.pending and not messagebox.askyesno(
                APP_NAME, f"Quedan {self.pending} contactos sin enviar.\n¿Empezar una lista nueva de todos modos?",
                parent=self):
            return
        self.destroy()
        self.app.new_campaign()


class MessagePage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self._thumbs = {}
        self._preview_job = None
        self._seed = random.random()
        page_header(self, "Escribe tu mensaje", "Personaliza con variables, agrega fotos, videos o documentos y mira "
                                                "cómo se verá antes de enviarlo.")
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=28, pady=(0, 18))
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=2)
        body.grid_rowconfigure(0, weight=1)

        left = ctk.CTkScrollableFrame(body, fg_color="transparent", scrollbar_button_color=C["card2"])
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        # ---- editor
        ed = card(left)
        ed.pack(fill="x", pady=(0, 10))
        head = ctk.CTkFrame(ed, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(14, 6))
        ctk.CTkLabel(head, text="✍️  Mensaje", font=F(16, "bold")).pack(side="left")
        self.counter = ctk.CTkLabel(head, text="0 caracteres", font=F(11), text_color=C["muted"])
        self.counter.pack(side="right")

        fmt = ctk.CTkFrame(ed, fg_color="transparent")
        fmt.pack(fill="x", padx=16)
        for label, mark, tip in (("N", "*", "negrita"), ("C", "_", "cursiva"), ("T", "~", "tachado"),
                                 ("</>", "```", "monoespaciado")):
            b = button(fmt, label, lambda m=mark: self.wrap(m), "ghost", width=40, height=30,
                       font=F(13, "bold" if label == "N" else "normal"))
            b.pack(side="left", padx=(0, 4))
        button(fmt, "😀 Emojis", self.emoji_picker, "ghost", width=90, height=30, font=F(12)).pack(side="left", padx=4)
        button(fmt, "🎲 Variación", lambda: self.insert("{Hola|Buenas|Qué tal}"), "ghost", width=100, height=30,
               font=F(12)).pack(side="left", padx=4)
        button(fmt, "🔘 Opciones SÍ / BAJA", self.add_reply_options, "ghost", width=150, height=30,
               font=F(12)).pack(side="left", padx=4)
        button(fmt, "🧽 Borrar", self.clear_text, "flat", width=70, height=30, font=F(12)).pack(side="right")

        self.vars_row = ctk.CTkFrame(ed, fg_color="transparent")
        self.vars_row.pack(fill="x", padx=16, pady=(8, 4))

        self.text = ctk.CTkTextbox(ed, height=210, font=F(14), fg_color=C["side"], border_width=1,
                                   border_color=C["card2"], wrap="word", undo=True)
        self.text.pack(fill="x", padx=16, pady=(4, 6))
        self.text.insert("1.0", app.cfg.get("text", "{saludo} {nombre} 👋\n\nTenemos una *promoción especial* "
                                                    "para ti. ¡Escríbenos para más información!"))
        self.text.bind("<KeyRelease>", lambda e: self.changed())
        tip = ctk.CTkLabel(ed, text="💡 Variables como {nombre} se reemplazan por los datos de cada contacto.  "
                                    "{Hola|Buenas} elige una opción al azar en cada envío (ayuda a evitar bloqueos).",
                           font=F(11), text_color=C["muted"], wraplength=420, justify="left", anchor="w")
        tip.pack(fill="x", padx=16, pady=(0, 14))
        ed.bind("<Configure>", lambda e: tip.configure(
            wraplength=max(200, int(e.width / ctk.ScalingTracker.get_widget_scaling(tip)) - 40)))

        # ---- adjuntos
        at = card(left)
        at.pack(fill="x", pady=(0, 10))
        head = ctk.CTkFrame(at, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(14, 8))
        ctk.CTkLabel(head, text="📎  Archivos adjuntos", font=F(16, "bold")).pack(side="left")
        btns = ctk.CTkFrame(at, fg_color="transparent")
        btns.pack(fill="x", padx=16)
        button(btns, "🖼  Fotos / Videos", lambda: self.add_files("media"), height=34, font=F(12, "bold")).pack(
            side="left", padx=(0, 6))
        button(btns, "📄  Documentos", lambda: self.add_files("document"), "ghost", height=34, font=F(12)).pack(
            side="left", padx=6)
        button(btns, "🎵  Audios", lambda: self.add_files("audio"), "ghost", height=34, font=F(12)).pack(
            side="left", padx=6)
        self.att_list = ctk.CTkFrame(at, fg_color="transparent")
        self.att_list.pack(fill="x", padx=16, pady=8)
        mode_row = ctk.CTkFrame(at, fg_color="transparent")
        mode_row.pack(fill="x", padx=16, pady=(2, 16))
        ctk.CTkLabel(mode_row, text="El texto va:", font=F(12), text_color=C["muted"]).pack(side="left")
        self.text_mode = ctk.CTkSegmentedButton(mode_row, values=list(TEXT_MODES), font=F(12),
                                                selected_color=C["teal"], selected_hover_color=C["teal_h"], unselected_color=C["card2"], unselected_hover_color=C["hover"], text_color=C["text"],
                                                command=lambda v: self.changed())
        inv = {v: k for k, v in TEXT_MODES.items()}
        self.text_mode.set(inv.get(app.cfg.get("text_mode", "caption"), "Como pie del 1er archivo"))
        self.text_mode.pack(side="left", padx=8)

        tpl = ctk.CTkFrame(left, fg_color="transparent")
        tpl.pack(fill="x", pady=(0, 4))
        button(tpl, "💾 Guardar plantilla", app.save_message_template, "ghost", font=F(12)).pack(side="left")
        button(tpl, "📂 Cargar plantilla", app.load_message_template, "ghost", font=F(12)).pack(side="left", padx=8)
        button(tpl, "Continuar ➜ Enviar", lambda: app.show("send"), height=38).pack(side="right")

        # ---- vista previa
        right = card(body)
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        ctk.CTkLabel(right, text="👀  Vista previa", font=F(16, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
        prow = ctk.CTkFrame(right, fg_color="transparent")
        prow.pack(fill="x", padx=16)
        self.preview_contact = ctk.CTkComboBox(prow, values=[], font=F(12), state="readonly",
                                               command=lambda v: self.render_preview(), button_color=C["teal"],
                                               border_color=C["card2"], fg_color=C["side"])
        self.preview_contact.pack(side="left", fill="x", expand=True)
        button(prow, "🎲", self.reroll, "ghost", width=40, height=28).pack(side="left", padx=(6, 0))
        self.chat = ctk.CTkScrollableFrame(right, fg_color=C["chat"], corner_radius=12,
                                           scrollbar_button_color=C["card2"])
        self.chat.pack(fill="both", expand=True, padx=16, pady=(10, 16))

    # ------------------------------------------------------------- editor
    def get_text(self):
        return self.text.get("1.0", "end-1c")

    def insert(self, s):
        self.text.insert("insert", s)
        self.text.focus_set()
        self.changed()

    def add_reply_options(self):
        """Agrega al final las opciones de respuesta (los botones reales solo existen en la API oficial)."""
        if "*BAJA*" in self.get_text():
            self.app.toast("Las opciones SÍ / BAJA ya están en tu mensaje 👍", "info")
            return
        self.text.insert("end-1c", REPLY_BLOCK)
        self.text.see("end")
        self.changed()
        self.app.toast("🔘 Opciones agregadas. Después del envío pulsa «📥 Revisar respuestas»: quien responda "
                       "BAJA no recibirá más mensajes.", "ok", 6000)

    def clear_text(self):
        self.text.delete("1.0", "end")
        self.changed()

    def wrap(self, mark):
        try:
            start, end = self.text.index("sel.first"), self.text.index("sel.last")
            sel = self.text.get(start, end)
            self.text.delete(start, end)
            self.text.insert(start, f"{mark}{sel}{mark}")
        except tk.TclError:
            self.text.insert("insert", mark + mark)
            self.text.mark_set("insert", f"insert-{len(mark)}c")
        self.text.focus_set()
        self.changed()

    def emoji_picker(self):
        d = Dialog(self.app, "Emojis", 470, 380)
        grid = ctk.CTkScrollableFrame(d, fg_color="transparent")
        grid.pack(fill="both", expand=True, padx=10, pady=10)
        for i, e in enumerate(EMOJIS):
            ctk.CTkButton(grid, text=e, width=44, height=40, font=("Segoe UI Emoji", 20), fg_color="transparent", text_color=C["text"],
                          hover_color=C["card2"], command=lambda e=e: self.insert(e)).grid(row=i // 9, column=i % 9,
                                                                                             padx=1, pady=1)

    def refresh_vars(self):
        for w in self.vars_row.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.vars_row, text="Variables:", font=F(12), text_color=C["muted"]).grid(
            row=0, column=0, padx=(0, 6), sticky="w")
        names = list(BUILTIN_VARS)
        for c in self.app.contacts[:200]:
            for k in c.fields:
                k = k.lower()
                if k not in names and k != "nombre":
                    names.append(k)
        per_row = 5
        for i, n in enumerate(names[:15]):
            ctk.CTkButton(self.vars_row, text="{" + n + "}", height=26, width=20, corner_radius=13, font=F(12),
                          fg_color=C["bubble"], hover_color=C["teal_h"], text_color=C["text"],
                          command=lambda n=n: self.insert("{" + n + "}")).grid(
                row=i // per_row, column=1 + i % per_row, padx=2, pady=2, sticky="w")

    def changed(self):
        n = len(self.get_text())
        self.counter.configure(text=f"{n} caracteres" + ("  ⚠ muy largo para pie de foto" if n > 1000 and
                                                          self.app.attachments else ""))
        if self._preview_job:
            self.after_cancel(self._preview_job)
        self._preview_job = self.after(250, self.render_preview)
        self.app.update_steps()

    def reroll(self):
        self._seed = random.random()
        self.render_preview()

    # ------------------------------------------------------------- adjuntos
    def add_files(self, kind):
        types = {"media": [("Fotos y videos", "*.jpg *.jpeg *.png *.webp *.gif *.mp4 *.m4v *.3gp *.mov *.avi *.mkv"),
                           ("Todos", "*.*")],
                 "document": [("Documentos", "*.pdf *.doc *.docx *.xls *.xlsx *.ppt *.pptx *.txt *.zip *.rar"),
                              ("Todos", "*.*")],
                 "audio": [("Audios", "*.mp3 *.ogg *.opus *.m4a *.aac *.wav *.amr"), ("Todos", "*.*")]}[kind]
        paths = filedialog.askopenfilenames(parent=self.app, title="Elige los archivos", filetypes=types)
        notes = []
        for p in paths:
            t = guess_kind(p) if kind != "document" else "document"
            size = os.path.getsize(p)
            if size > 100 * 1024 * 1024:
                notes.append(f"• {os.path.basename(p)}: pesa {human_size(size)}, el máximo es 100 MB.")
                continue
            ext = os.path.splitext(p)[1].lower()
            if kind == "media" and ext in (".mov", ".avi", ".mkv", ".webm"):
                notes.append(f"• {os.path.basename(p)}: WhatsApp solo reproduce videos MP4, se enviará como documento.")
            if t == "video" and size > 16 * 1024 * 1024:
                notes.append(f"• {os.path.basename(p)}: pesa {human_size(size)}. Si WhatsApp lo rechaza, "
                             "cámbialo a «Documento».")
            self.app.attachments.append({"path": p, "name": os.path.basename(p), "type": t, "size": size})
        if notes:
            messagebox.showinfo(APP_NAME, "\n".join(notes), parent=self.app)
        self.refresh_attachments()

    def thumb(self, path, size):
        key = (path, size)
        if key not in self._thumbs:
            try:
                img = Image.open(path)
                img = ImageOps.exif_transpose(img).convert("RGB")
                img.thumbnail(size)
                self._thumbs[key] = ctk.CTkImage(img, img, size=img.size)
            except Exception:  # noqa: BLE001
                self._thumbs[key] = None
        return self._thumbs[key]

    def refresh_attachments(self):
        for w in self.att_list.winfo_children():
            w.destroy()
        atts = self.app.attachments
        if not atts:
            ctk.CTkLabel(self.att_list, text="Sin archivos. El mensaje se enviará solo con texto.", font=F(12),
                         text_color=C["muted"]).pack(anchor="w", pady=4)
        for i, a in enumerate(atts):
            row = ctk.CTkFrame(self.att_list, fg_color=C["side"], corner_radius=10)
            row.pack(fill="x", pady=3)
            img = self.thumb(a["path"], (44, 44)) if guess_kind(a["path"]) == "image" else None
            ctk.CTkLabel(row, text="" if img else TYPE_ICONS[a["type"]], image=img, width=48, height=44,
                         font=F(22)).pack(side="left", padx=6, pady=4)
            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True)
            ctk.CTkLabel(info, text=a["name"], font=F(12, "bold"), anchor="w").pack(fill="x")
            ctk.CTkLabel(info, text=human_size(a["size"]), font=F(11), text_color=C["muted"], anchor="w").pack(fill="x")
            ctk.CTkButton(row, text="✕", width=30, height=28, fg_color="transparent", hover_color=C["red"], text_color=C["text"],
                          command=lambda i=i: self.remove_att(i)).pack(side="right", padx=(2, 6))
            ctk.CTkButton(row, text="▼", width=30, height=28, fg_color="transparent", hover_color=C["card2"], text_color=C["text"],
                          state="normal" if i < len(atts) - 1 else "disabled",
                          command=lambda i=i: self.move_att(i, 1)).pack(side="right", padx=2)
            ctk.CTkButton(row, text="▲", width=30, height=28, fg_color="transparent", hover_color=C["card2"], text_color=C["text"],
                          state="normal" if i > 0 else "disabled",
                          command=lambda i=i: self.move_att(i, -1)).pack(side="right", padx=2)
            natural = guess_kind(a["path"])
            options = [TYPE_LABELS[natural], "Documento"] if natural != "document" else ["Documento"]
            om = ctk.CTkOptionMenu(row, values=options, width=118, height=28, font=F(12), fg_color=C["card2"],
                                   button_color=C["card2"], button_hover_color=C["hover"], text_color=C["text"],
                                   command=lambda v, i=i: self.set_att_type(i, v))
            om.set(TYPE_LABELS[a["type"]])
            om.pack(side="right", padx=6)
        self.changed()

    def remove_att(self, i):
        del self.app.attachments[i]
        self.refresh_attachments()

    def move_att(self, i, d):
        a = self.app.attachments
        a[i], a[i + d] = a[i + d], a[i]
        self.refresh_attachments()

    def set_att_type(self, i, label):
        self.app.attachments[i]["type"] = LABEL_TO_TYPE[label]
        self.changed()

    # ------------------------------------------------------------- vista previa
    def refresh_preview_contacts(self):
        values = [f"{c.name or 'Sin nombre'}  ({format_phone(c.phone)})" for c in self.app.contacts[:100]]
        if not values:
            values = ["Ejemplo: Juan Pérez"]
        cur = self.preview_contact.get()
        self.preview_contact.configure(values=values)
        self.preview_contact.set(cur if cur in values else values[0])

    def preview_target(self):
        values = self.preview_contact.cget("values") or []
        cur = self.preview_contact.get()
        if self.app.contacts and cur in values:
            return self.app.contacts[values.index(cur)]
        return Contact(phone="5491122334455", name="Juan Pérez", fields={"empresa": "Mi Empresa"})

    def bubble(self, parent):
        outer = ctk.CTkFrame(parent, fg_color="transparent")
        outer.pack(fill="x", pady=4, padx=6)
        b = ctk.CTkFrame(outer, fg_color=C["bubble"], corner_radius=10)
        b.pack(anchor="e")
        return b

    def bubble_text(self, b, text, time_label=True):
        ctk.CTkLabel(b, text=text, font=F(13), wraplength=300, justify="left", anchor="w",
                     text_color=C["text"]).pack(anchor="w", padx=10, pady=(6, 0))
        if time_label:
            ctk.CTkLabel(b, text=datetime.now().strftime("%H:%M") + " ✓✓", font=F(10), text_color=C["tick"]).pack(
                anchor="e", padx=8, pady=(0, 4))

    def render_preview(self):
        self._preview_job = None
        for w in self.chat.winfo_children():
            w.destroy()
        text = render(self.get_text(), self.preview_target(), random.Random(self._seed))
        mode = TEXT_MODES.get(self.text_mode.get(), "caption")
        atts = self.app.attachments
        if not text and not atts:
            ctk.CTkLabel(self.chat, text="Escribe un mensaje o agrega archivos\npara ver la vista previa.",
                         text_color=C["muted"], font=F(12)).pack(pady=40)
            return
        if text and (mode == "before" or not atts):
            self.bubble_text(self.bubble(self.chat), text)
        caption_used = False
        for a in atts:
            b = self.bubble(self.chat)
            if a["type"] == "image":
                img = self.thumb(a["path"], (280, 280))
                ctk.CTkLabel(b, text="", image=img).pack(padx=4, pady=(4, 0))
            elif a["type"] == "video":
                box = ctk.CTkFrame(b, fg_color="#000000", width=280, height=158, corner_radius=8)
                box.pack(padx=4, pady=(4, 0))
                box.pack_propagate(False)
                ctk.CTkLabel(box, text="▶", font=F(44), text_color="white").place(relx=0.5, rely=0.45, anchor="center")
                ctk.CTkLabel(box, text=f"🎬 {a['name']}  ·  {human_size(a['size'])}", font=F(11),
                             text_color="#ddd").place(relx=0.5, rely=0.88, anchor="center")
            else:
                box = ctk.CTkFrame(b, fg_color=("#C8EFC0", "#025144"), corner_radius=8)
                box.pack(padx=4, pady=(4, 0), fill="x")
                ctk.CTkLabel(box, text=f"{TYPE_ICONS[a['type']]}  {a['name']}\n{human_size(a['size'])}",
                             font=F(12), justify="left", wraplength=260).pack(padx=10, pady=8, anchor="w")
            if mode == "caption" and not caption_used and text and a["type"] != "audio":
                caption_used = True
                self.bubble_text(b, text)
            else:
                ctk.CTkLabel(b, text=datetime.now().strftime("%H:%M") + " ✓✓", font=F(10),
                             text_color=C["tick"]).pack(anchor="e", padx=8, pady=(0, 4))
        if text and atts and (mode == "after" or (mode == "caption" and not caption_used)):
            self.bubble_text(self.bubble(self.chat), text)


class SendPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        s = app.cfg.get("settings", {})
        page_header(self, "Enviar mensajes", "Ajusta las pausas, haz una prueba y lanza el envío. "
                                             "Puedes pausarlo o detenerlo cuando quieras.")
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=28, pady=(0, 18))
        body.grid_columnconfigure(0, weight=2, uniform="s")
        body.grid_columnconfigure(1, weight=3, uniform="s")
        body.grid_rowconfigure(1, weight=1)

        # ---- tarjetas resumen
        stats = ctk.CTkFrame(body, fg_color="transparent")
        stats.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        stats.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="k")
        self.kpi = {}
        for i, (key, label, icon) in enumerate((("targets", "Destinatarios", "👥"), ("files", "Archivos", "📎"),
                                                ("eta", "Tiempo estimado", "⏱"), ("conn", "WhatsApp", "📶"))):
            k = card(stats)
            k.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 5, 0 if i == 3 else 5))
            ctk.CTkLabel(k, text=f"{icon}  {label}", font=F(12), text_color=C["muted"]).pack(anchor="w", padx=16,
                                                                                            pady=(12, 0))
            v = ctk.CTkLabel(k, text="—", font=F(22, "bold"))
            v.pack(anchor="w", padx=16, pady=(0, 12))
            self.kpi[key] = v

        # ---- ajustes
        cfg = ctk.CTkScrollableFrame(body, fg_color=C["card"], corner_radius=14, scrollbar_button_color=C["card2"])
        cfg.grid(row=1, column=0, sticky="nsew", padx=(0, 10))
        ctk.CTkLabel(cfg, text="⚙️  Ajustes de envío", font=F(16, "bold")).pack(anchor="w", padx=12, pady=(10, 6))

        self.dmin = tk.IntVar(value=s.get("dmin", 10))
        self.dmax = tk.IntVar(value=s.get("dmax", 25))
        self.batch = tk.IntVar(value=s.get("batch", 20))
        self.bpause = tk.IntVar(value=s.get("bpause", 180))
        self._slider(cfg, "Espera mínima entre mensajes", self.dmin, 3, 120, lambda v: f"{v} s", self._fix_min)
        self._slider(cfg, "Espera máxima entre mensajes", self.dmax, 3, 180, lambda v: f"{v} s", self._fix_max)
        self._slider(cfg, "Descanso largo cada", self.batch, 0, 100,
                     lambda v: "nunca" if v == 0 else f"{v} mensajes")
        self._slider(cfg, "Duración del descanso", self.bpause, 30, 900, lambda v: human_time(v), step=30)

        self.sw_verify = self._switch(cfg, "Comprobar que el número tiene WhatsApp", s.get("verify", True))
        self.sw_pending = self._switch(cfg, "Enviar solo a pendientes (omitir ya enviados)", s.get("pending", True))
        self.sw_crm = self._switch(cfg, "Pasar al Embudo (CRM) a quienes reciben el mensaje", s.get("crm", True))
        ctk.CTkLabel(cfg, text="📱  Envío de prueba", font=F(14, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        trow = ctk.CTkFrame(cfg, fg_color="transparent")
        trow.pack(fill="x", padx=12, pady=(0, 14))
        self.test_number = ctk.CTkEntry(trow, placeholder_text="Tu número con código de país", font=F(12),
                                        fg_color=C["side"], border_color=C["card2"])
        self.test_number.insert(0, s.get("test_number", ""))
        self.test_number.pack(side="left", fill="x", expand=True)
        self.test_btn = button(trow, "Enviar prueba", app.send_test, "ghost", width=110, font=F(12))
        self.test_btn.pack(side="left", padx=(6, 0))

        # ---- control y registro
        run = card(body)
        run.grid(row=1, column=1, sticky="nsew", padx=(10, 0))
        ctrl = ctk.CTkFrame(run, fg_color="transparent")
        ctrl.pack(fill="x", padx=16, pady=(16, 8))
        self.start_btn = button(ctrl, "🚀  INICIAR ENVÍO", app.start_campaign, height=50, font=F(16, "bold"))
        self.start_btn.pack(side="left", fill="x", expand=True)
        self.pause_btn = button(ctrl, "⏸  Pausar", app.toggle_pause, "warn", height=50, width=120, state="disabled")
        self.pause_btn.pack(side="left", padx=(8, 0))
        self.stop_btn = button(ctrl, "⏹  Detener", app.stop_campaign, "danger", height=50, width=120, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))

        self.bar = ctk.CTkProgressBar(run, height=14, progress_color=C["green"], fg_color=C["side"])
        self.bar.set(0)
        self.bar.pack(fill="x", padx=16, pady=(6, 4))
        info = ctk.CTkFrame(run, fg_color="transparent")
        info.pack(fill="x", padx=16)
        self.prog_label = ctk.CTkLabel(info, text="Listo para enviar.", font=F(13, "bold"))
        self.prog_label.pack(side="left")
        self.count_label = ctk.CTkLabel(info, text="", font=F(13), text_color=C["muted"])
        self.count_label.pack(side="right")
        self.wait_label = ctk.CTkLabel(run, text="", font=F(12), text_color=C["blue"])
        self.wait_label.pack(anchor="w", padx=16)

        self.log = ctk.CTkTextbox(run, font=("Consolas", 12), fg_color=C["side"], wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, padx=16, pady=(6, 8))
        self.apply_theme()
        foot = ctk.CTkFrame(run, fg_color="transparent")
        foot.pack(fill="x", padx=16, pady=(0, 14))
        button(foot, "📊 Exportar informe", app.export_report, "ghost", font=F(12)).pack(side="left")
        button(foot, "🔁 Reintentar fallidos", app.retry_failed, "ghost", font=F(12)).pack(side="left", padx=6)
        self.replies_btn = button(foot, "📥 Revisar respuestas", app.check_replies, "ghost", font=F(12))
        self.replies_btn.pack(side="left")
        button(foot, "🔂 Enviar de nuevo a todos", app.resend_all, "ghost", font=F(12)).pack(side="left", padx=6)
        button(foot, "🧹 Limpiar", self.clear_log, "flat", width=80, font=F(12)).pack(side="right")

    def apply_theme(self):
        for tag, color in (("info", "text"), ("ok", "green"), ("error", "red"), ("warn", "amber"), ("muted", "muted")):
            self.log.tag_config(tag, foreground=col(color))

    def _slider(self, parent, label, var, lo, hi, fmt, on_change=None, step=1):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(6, 0))
        ctk.CTkLabel(row, text=label, font=F(12), text_color=C["muted"]).pack(side="left")
        val = ctk.CTkLabel(row, text=fmt(var.get()), font=F(12, "bold"), text_color=C["green"])
        val.pack(side="right")

        def changed(v):
            v = int(round(float(v) / step) * step)
            var.set(v)
            val.configure(text=fmt(v))
            if on_change:
                on_change()
            self.app.update_summary()

        sl = ctk.CTkSlider(parent, from_=lo, to=hi, number_of_steps=max(1, (hi - lo) // step), command=changed,
                           progress_color=C["teal"], button_color=C["green"], button_hover_color=C["teal"])
        sl.set(var.get())
        sl.pack(fill="x", padx=12, pady=(2, 4))
        var.trace_add("write", lambda *a: (sl.set(var.get()), val.configure(text=fmt(var.get()))))

    def _fix_min(self):
        if self.dmax.get() < self.dmin.get():
            self.dmax.set(self.dmin.get())

    def _fix_max(self):
        if self.dmin.get() > self.dmax.get():
            self.dmin.set(self.dmax.get())

    def _switch(self, parent, text, on):
        sw = ctk.CTkSwitch(parent, text=text, font=F(12), progress_color=C["teal"])
        if on:
            sw.select()
        sw.pack(anchor="w", padx=12, pady=6)
        return sw

    def settings(self):
        return {"dmin": self.dmin.get(), "dmax": self.dmax.get(), "batch": self.batch.get(),
                "bpause": self.bpause.get(), "verify": bool(self.sw_verify.get()),
                "pending": bool(self.sw_pending.get()),
                "crm": bool(self.sw_crm.get()),
                "mode": "auto",  # el programa elige solo el mejor método de envío
                "test_number": self.test_number.get().strip()}

    def write(self, msg, level="info"):
        self.log.configure(state="normal")
        self.log.insert("end", datetime.now().strftime("%H:%M:%S  "), "muted")
        self.log.insert("end", msg + "\n", level)
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")


class HelpPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        page_header(self, "Ayuda y consejos", "Todo lo que necesitas saber para enviar sin problemas.")
        box = ctk.CTkScrollableFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=28, pady=(0, 18))
        sections = [
            ("📊  Embudo de ventas (CRM)", [
                "En «5 Embudo (CRM)» ves a tus clientes en columnas por etapa: Nuevo contacto, Contactado, Interesado, "
                "Negociación, Ganado y Perdido.",
                "Arrastra una tarjeta con el mouse para pasar al cliente a otra etapa. Clic en la tarjeta abre su ficha.",
                "En la ficha: valor de la venta, etiquetas, fecha de próximo seguimiento (🔔 te avisa cuando toca), "
                "notas e historial. Desde ahí puedes abrir su chat o enviarle un mensaje.",
                "Crea, renombra, colorea, ordena o elimina etapas con «➕ Nueva etapa» y el botón ••• de cada columna.",
                "Automático: quien recibe tu envío masivo aparece en «Nuevo contacto».",
                "Al principio verás clientes de EJEMPLO para entender cómo funciona; quítalos con «🧹 Quitar ejemplos».",
                "Cuando un cliente responde, el programa lo detecta al momento (con el programa abierto y conectado): "
                "su tarjeta parpadea con la respuesta y tú lo mueves a la etapa que corresponda. Al abrir su ficha "
                "verás un botón con la etapa sugerida (SÍ ➜ Interesado, BAJA ➜ Perdido).",
                "Si el programa estuvo cerrado, pulsa «📥 Revisar respuestas» (página Enviar) para leer lo que llegó.",
                "«6 Seguimientos» lista a quién escribir y cuándo (atrasados, hoy, mañana, esta semana) y las "
                "respuestas sin ver. Marca «✅ Hecho» o pospón con «+1 día» / «+1 sem».",
                "Arriba a la derecha puedes cambiar entre modo claro ☀️ y oscuro 🌙.",
                "En ••• de una etapa, «📤 Enviar mensaje masivo a esta etapa» carga esos clientes para enviarles algo.",
                "También puedes pasar contactos al embudo desde «Contactos» (botón «📊 Pasar al Embudo» o clic derecho)."]),
            ("🔘  Respuestas SÍ / BAJA y lista «No molestar»", [
                "Los botones dentro del mensaje solo existen en la API oficial de WhatsApp (de pago). Desde WhatsApp Web no "
                "llegan bien y ponen en riesgo tu número, por eso se usan respuestas de texto.",
                "En «Mensaje» pulsa «🔘 Opciones SÍ / BAJA»: se agrega al final «Responde SI… / Responde BAJA…».",
                "Unas horas después del envío pulsa «📥 Revisar respuestas» (en «Enviar»): cada contacto queda como "
                "«Respondió SÍ», «Pidió BAJA» o «Respondió» (escribió otra cosa: revísalo en WhatsApp).",
                "Quien pide BAJA pasa a la lista «No molestar»: nunca más se le envía, aunque lo importes en otra lista.",
                "En «Contactos», clic derecho sobre un número para agregarlo o quitarlo de «No molestar» a mano.",
                "Respetar las bajas es lo que más protege tu número de los reportes de spam."]),
            ("🛡️  Cómo evitar que WhatsApp bloquee tu número", [
                "Envía solo a personas que te conocen o aceptaron recibir tus mensajes. Si muchos te reportan como spam, WhatsApp bloquea el número.",
                "Mantén esperas de al menos 10–30 segundos entre mensajes y usa descansos largos cada 20–30 envíos.",
                "Usa variaciones {Hola|Buenas|Qué tal} y la variable {nombre} para que cada mensaje sea distinto.",
                "Si el número es nuevo, empieza con pocos envíos al día (20–50) y ve subiendo poco a poco.",
                "Invita a responder (por ejemplo «Responde SÍ para más info»): las respuestas mejoran la reputación del número.",
                "Esta herramienta usa WhatsApp Web, que no es la API oficial; úsala con responsabilidad y bajo tu propio riesgo."]),
            ("📋  Formato del Excel / CSV", [
                "Una fila por contacto. La primera fila puede tener encabezados: nombre, telefono, empresa…",
                "La columna del teléfono se detecta sola (telefono, celular, numero, whatsapp…).",
                "Escribe los números con código de país (+54 9 11…, +52 55…) o elige el «País por defecto» antes de importar.",
                "Cada columna extra se convierte en una variable: una columna «empresa» se usa como {empresa}.",
                "Pulsa «Plantilla Excel» para descargar un ejemplo listo para rellenar."]),
            ("🧩  Variables disponibles", [
                "{nombre} – nombre completo   ·   {primer_nombre} – solo el primer nombre",
                "{saludo} – «Buenos días», «Buenas tardes» o «Buenas noches» según la hora",
                "{telefono} – número del contacto   ·   {fecha} – fecha de hoy",
                "Formato de WhatsApp: *negrita*, _cursiva_, ~tachado~, ```monoespaciado```"]),
            ("🖼️  Fotos, videos y documentos", [
                "Imágenes: JPG, PNG, WEBP, GIF.  Videos: MP4 (lo más compatible), hasta ~16 MB como video.",
                "Si un archivo es grande o no quieres que WhatsApp lo comprima, cambia su tipo a «Documento».",
                "Puedes adjuntar varios archivos: se envían en el orden de la lista (usa ▲ ▼ para ordenarlos).",
                "El texto puede ir como pie del primer archivo, o en un mensaje aparte antes o después."]),
            ("❓  Problemas frecuentes", [
                "«No se pudo abrir el navegador»: cierra las ventanas de Chrome/Edge que abrió el programa y vuelve a intentar, o cambia de navegador.",
                "Si WhatsApp se actualiza, el programa descarga solo la versión más nueva de su motor cada vez que se conecta. No tienes que hacer nada.",
                "Para cambiar de cuenta pulsa «Cerrar sesión» en la página Conectar.",
                f"Tus datos y la sesión se guardan en: {DATA_DIR}"]),
        ]
        for title, items in sections:
            c = card(box)
            c.pack(fill="x", pady=6)
            ctk.CTkLabel(c, text=title, font=F(16, "bold")).pack(anchor="w", padx=18, pady=(14, 6))
            for it in items:
                ctk.CTkLabel(c, text="•  " + it, font=F(13), wraplength=900, justify="left", anchor="w").pack(
                    anchor="w", fill="x", padx=22, pady=2)
            ctk.CTkFrame(c, fg_color="transparent", height=10).pack()


# =============================================================================== Hilo de trabajo
class Worker(threading.Thread):
    """Todas las llamadas al navegador pasan por este hilo (Selenium no es multihilo)."""

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.tasks = queue.Queue()

    def submit(self, fn, *args):
        self.tasks.put((fn, args))

    def run(self):
        while True:
            try:
                fn, args = self.tasks.get(timeout=1.5)
            except queue.Empty:
                self.app.poll_connection()
                continue
            try:
                fn(*args)
            except Exception as e:  # noqa: BLE001
                self.app.log(f"Error: {e}", "error")
                with open(LOG_FILE, "a", encoding="utf-8") as f:
                    f.write(traceback.format_exc())


# =============================================================================== Aplicación
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        os.makedirs(DATA_DIR, exist_ok=True)
        self.cfg = self._load_session()
        self.contacts = [Contact.from_dict(d) for d in self.cfg.get("contacts", [])]
        self.dnd = self._load_dnd()
        month_ago = time.time() - 30 * 86400  # respuestas de envíos de los últimos 30 días
        self.history = {h["phone"]: h for h in self.cfg.get("history", []) if h.get("sent_ts", 0) > month_ago}
        self.crm = CRMStore(os.path.join(DATA_DIR, "crm.json"))
        self.crm.seed_examples()  # solo la primera vez: clientes de ejemplo para ver cómo funciona
        self.attachments = [a for a in self.cfg.get("attachments", []) if os.path.exists(a.get("path", ""))]
        for a in self.attachments:
            a["size"] = os.path.getsize(a["path"])
            a["name"] = os.path.basename(a["path"])
        self.ui_queue = queue.Queue()
        self.engine = WhatsAppEngine(DATA_DIR, log=self.log)
        self.conn_state = "off"
        self.me = None
        self._prepared = False
        # copias leídas por el hilo de trabajo (no debe tocar widgets)
        self.mode_pref = "auto"
        self.auto_hide_pref = self.cfg.get("auto_hide", True)
        self.running = False
        self.verifying = False
        self.current_page = None
        self._last_country = self.cfg.get("country", NO_COUNTRY)
        self.pause_event = threading.Event()
        self.stop_event = threading.Event()

        self.title(f"{APP_NAME}  ·  Envío masivo de WhatsApp")
        scale = ctk.ScalingTracker.get_window_scaling(self)
        sw, sh = self.winfo_screenwidth() / scale, self.winfo_screenheight() / scale
        self.geometry(f"{int(min(1320, sw - 40))}x{int(min(840, sh - 90))}+10+10")
        self.minsize(1000, 600)
        if sw < 1400 or sh < 900:
            self.after(50, lambda: self.state("zoomed"))
        self.configure(fg_color=C["bg"])
        try:
            self.iconbitmap(resource_path("icon.ico"))
        except tk.TclError:
            pass
        self._style_tree()
        self._build()
        self.worker = Worker(self)
        self.worker.start()
        self.after(80, self._drain_ui)
        self.after(30000, self._autosave)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._install_clipboard_support()
        self.bind("<Control-KeyPress>", lambda e: self._on_ctrl_v(e) if e.keycode == KEY_V else None)
        self.show("connect")
        self.pages["contacts"].refresh()
        self.pages["message"].refresh_attachments()
        self.update_steps()
        self.was_connected = self.cfg.get("was_connected", False)
        if self.was_connected:  # ya se vinculó antes: reconectar solo
            self.after(700, self.connect)

    # ------------------------------------------------------------- construcción
    def _style_tree(self):
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure("Treeview", background=col("card"), fieldbackground=col("card"), foreground=col("text"),
                     rowheight=int(32 * scale), borderwidth=0, font=("Segoe UI", 11))
        st.configure("Treeview.Heading", background=col("card2"), foreground=col("muted"), relief="flat",
                     font=("Segoe UI Semibold", 11), padding=6)
        st.map("Treeview", background=[("selected", col("bubble"))],
               foreground=[("selected", "white" if is_dark() else col("text"))])
        st.map("Treeview.Heading", background=[("active", col("hover"))])
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

    def _build(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        side = ctk.CTkFrame(self, fg_color=C["side"], corner_radius=0, width=240)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        side.pack_propagate(False)
        logo = ctk.CTkFrame(side, fg_color="transparent")
        logo.pack(fill="x", padx=20, pady=(26, 30))
        try:
            img = Image.open(resource_path("icon.png"))
            self._logo = ctk.CTkImage(img, img, size=(42, 42))
            ctk.CTkLabel(logo, text="", image=self._logo).pack(side="left")
        except Exception:  # noqa: BLE001
            ctk.CTkLabel(logo, text="💬", font=F(30)).pack(side="left")
        t = ctk.CTkFrame(logo, fg_color="transparent")
        t.pack(side="left", padx=10)
        ctk.CTkLabel(t, text="Wasap Masivo", font=F(19, "bold"), text_color=C["text"]).pack(anchor="w")
        ctk.CTkLabel(t, text=f"Envíos con fotos y videos · v{VERSION}", font=F(10), text_color=C["muted"]).pack(anchor="w")

        self.nav = {}
        for key, num, label in (("connect", "1", "Conectar"), ("contacts", "2", "Contactos"),
                                ("message", "3", "Mensaje"), ("send", "4", "Enviar"),
                                ("crm", "5", "Embudo (CRM)"), ("follow", "6", "Seguimientos"),
                                ("help", "?", "Ayuda")):
            b = ctk.CTkButton(side, text=f"   {num}    {label}", anchor="w", height=48, corner_radius=12,
                              font=F(15, "bold"), fg_color="transparent", hover_color=C["card2"],
                              text_color=C["text"], command=lambda k=key: self.show(k))
            b.pack(fill="x", padx=12, pady=3)
            self.nav[key] = b
        ctk.CTkFrame(side, fg_color="transparent").pack(fill="both", expand=True)
        st = card(side, fg_color=C["card"])
        st.pack(fill="x", padx=12, pady=16)
        self.dot = ctk.CTkLabel(st, text="●", font=F(18), text_color=C["red"])
        self.dot.pack(side="left", padx=(14, 6), pady=10)
        self.side_status = ctk.CTkLabel(st, text="Desconectado", font=F(12), text_color=C["muted"], justify="left")
        self.side_status.pack(side="left")

        holder = ctk.CTkFrame(self, fg_color="transparent")
        holder.grid(row=0, column=1, sticky="nsew")
        holder.grid_rowconfigure(0, weight=1)
        holder.grid_columnconfigure(0, weight=1)
        self.pages = {"connect": ConnectPage(holder, self), "contacts": ContactsPage(holder, self),
                      "message": MessagePage(holder, self), "send": SendPage(holder, self),
                      "crm": CRMPage(holder, self), "follow": FollowPage(holder, self),
                      "help": HelpPage(holder, self)}
        for p in self.pages.values():
            p.grid(row=0, column=0, sticky="nsew")
        # modo claro / oscuro, siempre visible arriba a la derecha
        self.theme_btn = ctk.CTkSegmentedButton(self, values=["☀️ Claro", "🌙 Oscuro"], command=self.set_theme,
                                                font=F(12), height=30, selected_color=C["teal"],
                                                selected_hover_color=C["teal_h"])
        self.theme_btn.set("🌙 Oscuro" if is_dark() else "☀️ Claro")
        self.theme_btn.place(relx=1.0, x=-24, y=20, anchor="ne")

    def set_theme(self, value):
        ctk.set_appearance_mode("light" if value.startswith("☀") else "dark")
        self.apply_theme()
        self.save_session()

    def apply_theme(self):
        """Vuelve a pintar lo que no es de CustomTkinter (tablas, colores de texto) con el modo actual."""
        self._style_tree()
        self.pages["contacts"].apply_theme()
        self.pages["send"].apply_theme()
        if self.current_page == "crm":
            self.pages["crm"].refresh()
        self.theme_btn.lift()

    def show(self, key):
        for k, b in self.nav.items():
            b.configure(fg_color=C["bubble"] if k == key else "transparent")
        if key == "message":
            self.pages["message"].refresh_vars()
            self.pages["message"].refresh_preview_contacts()
            self.pages["message"].render_preview()
        if key == "send":
            self.update_summary()
        if key == "crm":
            self.pages["crm"].refresh()
        if key == "follow":
            self.pages["follow"].refresh()
        if key == "contacts":
            self.pages["contacts"].update_stats()
        self.current_page = key
        self.pages[key].tkraise()
        self.pages[key].focus_set()  # para que Ctrl+V funcione sin hacer clic antes

    def update_steps(self):
        done = {"connect": self.conn_state == "ready", "contacts": bool(self.contacts),
                "message": bool(self.pages["message"].get_text().strip() or self.attachments)}
        labels = {"connect": ("1", "Conectar"), "contacts": ("2", "Contactos"), "message": ("3", "Mensaje"),
                  "send": ("4", "Enviar"), "crm": ("5", "Embudo (CRM)"), "follow": ("6", "Seguimientos"),
                  "help": ("?", "Ayuda")}
        unread, due = self.crm.unread_count(), self.crm.due_count()
        for k, (num, label) in labels.items():
            mark = "✓" if done.get(k) else num
            extra = f"  ({len(self.contacts)})" if k == "contacts" and self.contacts else ""
            if k == "crm" and self.crm.leads:
                extra = f"  💬{unread}" if unread else f"  ({len(self.crm.leads)})"
            if k == "follow" and (due or unread):
                extra = f"  🔔{due + unread}"
            if k in ("crm", "follow") and ((k == "crm" and unread) or (k == "follow" and (due or unread))):
                self.nav[k].configure(text=f"   {mark}    {label}{extra}", text_color=C["amber"])
                continue
            self.nav[k].configure(text=f"   {mark}    {label}{extra}",
                                  text_color=C["green"] if done.get(k) else C["text"])

    # ------------------------------------------------------------- hilo de UI
    def ui(self, fn, *args, **kw):
        """Ejecuta fn en el hilo de la interfaz (Tkinter no es multihilo)."""
        self.ui_queue.put((fn, args, kw))

    def _drain_ui(self):
        try:
            for _ in range(200):
                fn, args, kw = self.ui_queue.get_nowait()
                try:
                    fn(*args, **kw)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
        except queue.Empty:
            pass
        self.after(80, self._drain_ui)

    def log(self, msg, level="info"):
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level}] {msg}\n")
        except OSError:
            pass
        self.ui(self.pages["send"].write, msg, level)

    def report_callback_exception(self, exc, val, tb):
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write("".join(traceback.format_exception(exc, val, tb)))
        what, fix = friendly_error(val)
        ProblemDialog(self, "Ocurrió un error inesperado", what,
                      fix + " Tu lista y tu mensaje están guardados: no se pierde nada.", str(val))

    # ------------------------------------------------------------- conexión
    def connect(self):
        if self.engine.alive:
            self.engine.set_hidden(False)
            return
        b = {"Automático": "auto", "Chrome": "chrome", "Edge": "edge"}[self.pages["connect"].browser.get()]
        self.set_conn_state("starting")
        self.worker.submit(self._do_connect, b)

    def _do_connect(self, browser):
        try:
            self.engine.start(browser)
            self._prepared = False
            self.ui(self.set_conn_state, "loading")
            # descarga el motor más reciente mientras carga WhatsApp
            threading.Thread(target=self.engine._load_wajs_code, daemon=True).start()
        except EngineError as e:
            self.ui(self.set_conn_state, "off")
            low = str(e).lower()
            if "already in use" in low or "user data directory" in low or "instance exited" in low:
                what = "Quedó abierta una ventana del navegador de una sesión anterior de Wasap Masivo."
                fix = ("Vuelve a pulsar «Conectar WhatsApp»: el programa intenta cerrarla solo. Si sigue igual, "
                       "reinicia la PC y conecta de nuevo.")
            elif "unable to obtain" in low or "driver" in low or "cannot find" in low or "binary" in low:
                what = "No se encontró Google Chrome ni Microsoft Edge, o no se pudo preparar su controlador."
                fix = ("Revisa tu conexión a internet (la primera vez se descarga un componente) y que tengas "
                       "Chrome o Edge instalado. Luego pulsa «Conectar WhatsApp». También puedes probar a elegir "
                       "el otro navegador.")
            else:
                what = "No se pudo abrir el navegador para conectar WhatsApp."
                fix = ("Cierra el programa, ábrelo de nuevo y pulsa «Conectar WhatsApp». Si sigue igual, elige el "
                       "otro navegador (Chrome o Edge) en la página Conectar.")
            self.log(f"{what} 👉 {fix}", "error")
            self.ui(ProblemDialog, self, "No se pudo conectar", what, fix, str(e).splitlines()[-1])

    def poll_connection(self):
        """Se ejecuta en el hilo de trabajo cuando está libre."""
        if not self.engine.driver:
            return
        st = self.engine.state()
        state = st.get("state")
        if state == "closed":
            self.engine.close()
            self._prepared = False
            self.ui(self.set_conn_state, "off")
            self.log("Se cerró el navegador.", "warn")
            return
        if state == "ready" and not self._prepared:
            self.ui(self.set_conn_state, "syncing")
            mode = self.engine.prepare(self.mode_pref)
            st = self.engine.state()
            self._prepared = True
            self.me = st.get("me")
            self.log("WhatsApp conectado y listo para enviar ✔", "ok")
            if mode != "wajs":
                with open(LOG_FILE, "a", encoding="utf-8") as f:
                    f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} [info] WA-JS no cargó; se usa el envío por clics\n")
            if self.auto_hide_pref:
                self.engine.set_hidden(True)
        self.ui(self.set_conn_state, state, st.get("me") or self.me, st.get("qr"))
        if state == "ready":
            self._process_inbox()  # respuestas que llegaron mientras tanto

    def set_conn_state(self, state, me=None, qr=None):
        if state == "ready" and not self._prepared:
            state = "syncing"
        prev = self.conn_state
        self.conn_state = state
        if me:
            self.me = me
        self.pages["connect"].view_btn.configure(text="👁 Ver navegador" if self.engine.hidden else "🙈 Ocultar navegador")
        key = (state, self.me, qr)
        if key == getattr(self, "_last_conn_ui", None):
            return
        self._last_conn_ui = key
        self.pages["connect"].set_state(state, self.me, qr)
        colors = {"ready": C["green"], "off": C["red"]}
        text = {"ready": f"Conectado\n+{self.me}" if self.me else "Conectado", "off": "Desconectado",
                "qr": "Esperando QR", "syncing": "Sincronizando…"}.get(state, "Conectando…")
        self.dot.configure(text_color=colors.get(state, C["amber"]))
        self.side_status.configure(text=text)
        if state == "ready" and prev != "ready":
            self.was_connected = True
            page = self.pages["contacts"]
            detected = country_from_phone(self.me) if self.me else None
            if detected and not code_from_label(page.country.get()):
                page.country.set(detected)
                self.on_country_change(detected)
                self.toast(f"🌎 Detectamos tu país: {detected}. Puedes cambiarlo en Contactos.", "info")
            if self.me and not self.pages["send"].test_number.get().strip():
                self.pages["send"].test_number.insert(0, self.me)
            self.update_summary()
        self.update_steps()

    def toggle_browser(self):
        if not self.engine.alive:
            messagebox.showinfo(APP_NAME, "El navegador no está abierto. Pulsa «Conectar WhatsApp».", parent=self)
            return
        hidden = not self.engine.hidden
        self.worker.submit(lambda: (self.engine.set_hidden(hidden), self.ui(self.set_conn_state, self.conn_state)))

    def disconnect(self):
        if self.running:
            messagebox.showwarning(APP_NAME, "Detén el envío antes de desconectar.", parent=self)
            return
        self.worker.submit(lambda: (self.engine.close(), self.ui(self.set_conn_state, "off")))

    def logout(self):
        if not self.engine.alive:
            messagebox.showinfo(APP_NAME, "Primero conecta WhatsApp.", parent=self)
            return
        if messagebox.askyesno(APP_NAME, "¿Cerrar la sesión de WhatsApp en este equipo?\n"
                                         "Tendrás que escanear el QR otra vez.", parent=self):
            self.was_connected = False

            def do():
                self.engine.logout()
                self._prepared = False
                time.sleep(3)
                self.engine.set_hidden(False)
            self.worker.submit(do)

    # ------------------------------------------------------------- contactos
    def _country_code(self):
        return code_from_label(self.pages["contacts"].country.get())

    def _guard_running(self):
        if self.running or self.verifying:
            messagebox.showwarning(APP_NAME, "Espera a que termine el proceso en curso.", parent=self)
            return True
        return False

    def toast(self, text, kind="ok", ms=3800):
        """Aviso flotante que desaparece solo (no interrumpe como un cuadro de diálogo)."""
        colors = {"ok": (C["teal"], "white"), "warn": (C["amber"], "#1b1b1b"), "error": (C["red"], "white"),
                  "info": (C["card2"], C["text"])}
        bg, fg = colors[kind]
        old = getattr(self, "_toast", None)
        if old is not None and old.winfo_exists():
            old.destroy()
        t = ctk.CTkFrame(self, fg_color=bg, corner_radius=12)
        ctk.CTkLabel(t, text=text, font=F(14, "bold"), text_color=fg, justify="left", wraplength=640).pack(
            padx=20, pady=12)
        t.place(relx=0.5, rely=0.97, anchor="s")
        t.lift()
        self._toast = t
        self.after(ms, lambda: t.destroy() if t.winfo_exists() else None)

    def contacts_changed(self):
        self.pages["contacts"].refresh()
        self.update_steps()
        self.save_session()

    # ------------------------------------------------------------- lista «No molestar»
    def _load_dnd(self):
        try:
            with open(DND_FILE, encoding="utf-8") as f:
                return {d["phone"]: d for d in json.load(f)}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def _save_dnd(self):
        try:
            with open(DND_FILE, "w", encoding="utf-8") as f:
                json.dump(list(self.dnd.values()), f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def add_to_dnd(self, c, reason):
        self.dnd[c.phone] = {"phone": c.phone, "name": c.name, "reason": reason,
                             "date": datetime.now().strftime("%d/%m/%Y %H:%M")}
        self._save_dnd()

    def _mark_dnd(self, c):
        info = self.dnd.get(c.phone)
        if info and c.status not in NO_SEND:
            c.status = "No molestar"
            c.detail = f"{info.get('reason', 'Pidió no recibir más mensajes')} ({info.get('date', '')})"
            return True
        return False

    def add_selected_to_dnd(self):
        if self._guard_running():
            return
        sel = self.pages["contacts"].selected_indexes()
        for i in sel:
            c = self.contacts[i]
            self.add_to_dnd(c, "Agregado a mano")
            self._mark_dnd(c)
        if sel:
            self.contacts_changed()
            self.toast(f"🚫 {len(sel)} número{'s' if len(sel) != 1 else ''} en «No molestar»: no recibirán más "
                       "mensajes, aunque los vuelvas a importar.", "info", 5000)

    def remove_selected_from_dnd(self):
        if self._guard_running():
            return
        n = 0
        for i in self.pages["contacts"].selected_indexes():
            c = self.contacts[i]
            if self.dnd.pop(c.phone, None) or c.status in NO_SEND:
                c.status, c.detail = "Pendiente", ""
                n += 1
        self._save_dnd()
        self.contacts_changed()
        if n:
            self.toast(f"✅ {n} número{'s' if n != 1 else ''} quitado{'s' if n != 1 else ''} de «No molestar».")

    def check_replies(self):
        if self.running or self.verifying:
            self.toast("Espera a que termine el envío para revisar las respuestas.", "info")
            return
        if self.conn_state != "ready":
            ProblemDialog(self, "No se pueden revisar las respuestas", "WhatsApp no está conectado.",
                          "Ve a «Conectar», conecta tu WhatsApp y vuelve a pulsar «📥 Revisar respuestas».")
            return
        targets = [i for i, c in enumerate(self.contacts) if c.status in ("Enviado", "Respondió") and c.sent_ts]
        current = {self.contacts[i].phone for i in targets}
        old = [Contact(phone=h["phone"], name=h.get("name", ""), status="Enviado", sent_ts=h["sent_ts"])
               for p, h in self.history.items() if p not in current and p not in self.dnd]
        if not targets and not old:
            self.toast("Todavía no hay mensajes enviados para revisar.", "info")
            return
        self.verifying = True
        self.pages["send"].replies_btn.configure(state="disabled", text="📥 Revisando…")
        self.log(f"📥 Revisando las respuestas de {len(targets) + len(old)} contactos…")
        self.worker.submit(self._do_check_replies, targets, old)

    def _do_check_replies(self, targets, old=()):
        counts = {"si": 0, "baja": 0, "otro": 0, "none": 0, "fail": 0}
        cpage = self.pages["contacts"]
        # contactos de la lista actual (índice) y de listas anteriores (historial, sin índice)
        items = [(i, self.contacts[i]) for i in targets] + [(None, c) for c in old]
        try:
            for i, c in items:
                texts = self.engine.get_replies(c.phone, c.sent_ts)
                if texts is None:
                    counts["fail"] += 1
                    continue
                kind = classify_reply(texts)
                if kind is None:
                    counts["none"] += 1
                    continue
                counts[kind] += 1
                last = texts[-1].strip().replace("\n", " ")[:60]
                self.crm.on_reply(c, kind, last)
                if kind == "baja":
                    c.status, c.detail = "Pidió BAJA", f"Respondió: «{last}»"
                    self.add_to_dnd(c, f"Pidió la baja: «{last}»")
                elif kind == "si":
                    c.status, c.detail = "Respondió SÍ", f"Respondió: «{last}»"
                else:
                    c.status, c.detail = "Respondió", f"«{last}» (revísalo en WhatsApp)"
                if i is not None:
                    self.ui(cpage.update_row, i)
                elif kind in ("baja", "si"):
                    self.history.pop(c.phone, None)  # ya respondió: no hace falta seguir revisándolo
                time.sleep(0.3)
        finally:
            def end():
                self.verifying = False
                self.pages["send"].replies_btn.configure(state="normal", text="📥 Revisar respuestas")
                self.contacts_changed()
                self.update_summary()
                msg = (f"📥 Respuestas: ✅ {counts['si']} dijeron SÍ  ·  🚫 {counts['baja']} pidieron BAJA  ·  "
                       f"💬 {counts['otro']} escribieron otra cosa  ·  {counts['none']} sin responder")
                self.log(msg, "ok")
                if counts["baja"] == 1:
                    msg += "\nQuien pidió BAJA ya está en «No molestar»: no le llegará nada más."
                elif counts["baja"]:
                    msg += f"\nLos {counts['baja']} que pidieron BAJA ya están en «No molestar»: no les llegará nada más."
                if counts["fail"]:
                    msg += f"\n⚠ {counts['fail']} no se pudieron leer: vuelve a pulsar «Revisar respuestas» en un rato."
                self.toast(msg, "ok", 9000)
                self.pages["crm"].refresh()
                self.update_steps()
            self.ui(end)

    def add_contacts(self, new, invalid=0, source="", quiet=False):
        known = {c.phone for c in self.contacts}
        added = dup = blocked = 0
        for c in new:
            if c.phone in known:
                dup += 1
                continue
            known.add(c.phone)
            blocked += self._mark_dnd(c)
            self.contacts.append(c)
            added += 1
        self.contacts_changed()
        if added:
            self.pages["contacts"].tree.see(str(len(self.contacts) - 1))
        if quiet:
            return added
        msg = f"✔ {added} contacto{'s' if added != 1 else ''} agregado{'s' if added != 1 else ''}{source}"
        extra = []
        if dup:
            extra.append(f"{dup} repetidos omitidos")
        if invalid:
            extra.append(f"{invalid} filas sin número válido")
        if extra:
            msg += "  ·  " + "  ·  ".join(extra)
        lacking = sum(1 for c in new if not self._country_code() and c.raw and not has_country_code(c.raw))
        if lacking:
            msg += f"\n⚠ {lacking} números no tienen código de país: elige tu país arriba y se corrigen solos."
        if blocked:
            msg += f"\n🚫 {blocked} pidieron antes no recibir mensajes («No molestar»): no se les enviará nada."
        self.toast(msg, "warn" if lacking else "ok", 6000 if lacking or blocked else 3800)
        return added

    def on_country_change(self, label):
        """Al cambiar el país, recalcula los números que se escribieron sin código."""
        page = self.pages["contacts"]
        if self.running or self.verifying:
            page.country.set(self._last_country)
            messagebox.showwarning(APP_NAME, "No puedes cambiar el país mientras se envía o verifica.", parent=self)
            return
        self._last_country = label
        page.update_country_hint()
        cc = code_from_label(label)
        changed = 0
        for c in self.contacts:
            if c.status not in ("Pendiente", "Error", "Tiene WhatsApp", "No tiene WhatsApp") or not c.raw \
                    or has_country_code(c.raw):
                continue
            p = normalize_phone(c.raw, cc)
            if p and p != c.phone:
                c.phone, c.status, c.detail = p, "Pendiente", ""
                changed += 1
        if changed:
            self.contacts_changed()
            self.toast(f"✔ Se actualizó el código de país de {changed} números ({label})")
        else:
            self.save_session()

    def mark_pending(self):
        if self._guard_running():
            return
        sel = self.pages["contacts"].selected_indexes()
        ok = [self.contacts[i] for i in sel if self.contacts[i].phone not in self.dnd
              and self.contacts[i].status not in NO_SEND]
        self._mark_for_resend(ok)
        skipped = len(sel) - len(ok)
        if ok:
            self.toast(f"🔂 {len(ok)} listo{'s' if len(ok) != 1 else ''} para volver a enviar. Ve a «Enviar» y pulsa "
                       "«Iniciar envío»." + (f"\n🚫 {skipped} en «No molestar» no se tocaron." if skipped else ""))
        elif skipped:
            self.toast("Ese número pidió no recibir más mensajes («No molestar»). Si te lo pidió de nuevo, primero "
                       "usa «✅ Quitar de «No molestar»».", "warn", 6000)

    def import_file(self):
        if self._guard_running():
            return
        path = filedialog.askopenfilename(parent=self, title="Importar contactos",
                                          filetypes=[("Excel, CSV o texto", "*.xlsx *.xlsm *.csv *.txt"),
                                                     ("Todos", "*.*")])
        if not path:
            return
        try:
            builder = read_file(path)
            rows = builder("")
        except PermissionError:
            ProblemDialog(self, "No se pudo abrir el archivo", "El archivo está abierto en Excel u otro programa.",
                          "Cierra el archivo en Excel y vuelve a pulsar «Importar Excel / CSV».")
            return
        except Exception as e:  # noqa: BLE001
            ProblemDialog(self, "No se pudo leer el archivo", f"«{os.path.basename(path)}» no tiene un formato que "
                          "el programa pueda leer.", "Ábrelo en Excel, elige Archivo › Guardar como › «Libro de Excel "
                          "(.xlsx)» y vuelve a importarlo. O usa «Pegar números» copiando la columna de teléfonos.",
                          str(e))
            return
        if not any(why != "example" for _, _, why in rows):
            messagebox.showwarning(APP_NAME, "El archivo no tiene contactos.\n\n"
                                             "Escribe los teléfonos en la columna «telefono» (y borra las filas de "
                                             "ejemplo si usas la plantilla).", parent=self)
            return
        ImportDialog(self, path, builder)

    def _clipboard_text(self):
        try:
            return self.clipboard_get()
        except tk.TclError:
            return ""

    def paste_dialog(self, initial=None):
        if self._guard_running():
            return
        if initial is None:  # si ya copiaste números, aparecen pegados al abrir
            clip = self._clipboard_text()
            initial = clip if any(c for _, c in parse_text_detailed(clip[:200000])) else ""
        PasteDialog(self, initial)

    def _on_ctrl_v(self, event):
        try:
            focus = self.focus_get()
        except (KeyError, tk.TclError):
            focus = None
        if self.current_page != "contacts" or isinstance(focus, (tk.Entry, tk.Text)):
            return None
        if focus is not None and focus.winfo_toplevel() is not self:  # hay un diálogo abierto
            return None
        clip = self._clipboard_text()
        if clip.strip():
            self.paste_dialog(clip)
        else:
            self.toast("El portapapeles está vacío: primero copia tus números (Ctrl + C)", "info")
        return "break"

    def _install_clipboard_support(self):
        """Ctrl+C/V/X/A/Z funcionan con Bloq Mayús, Ctrl+Shift y cualquier teclado, y hay menú de clic derecho.

        Tkinter solo reconoce Ctrl+v en minúscula; aquí se usa la tecla física (keycode) en su lugar.
        """
        actions = {KEY_V: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>", 65: "<<SelectAll>>", 90: "<<Undo>>",
                   89: "<<Redo>>"}

        def on_key(e):
            ev = actions.get(e.keycode)
            if ev is None:
                return None
            if ev == "<<SelectAll>>" and isinstance(e.widget, tk.Text):
                e.widget.tag_add("sel", "1.0", "end-1c")
            else:
                e.widget.event_generate(ev)
            return "break"

        target = {}

        def run(ev):
            w = target.get("w")
            if w is None:
                return
            w.focus_set()
            if ev == "<<SelectAll>>" and isinstance(w, tk.Text):
                w.tag_add("sel", "1.0", "end-1c")
            else:
                w.event_generate(ev)

        def on_right_click(e):
            target["w"] = e.widget
            m = menu(self)  # con los colores del modo actual
            for label, ev in (("✂  Cortar", "<<Cut>>"), ("📄  Copiar", "<<Copy>>"), ("📋  Pegar", "<<Paste>>")):
                m.add_command(label=label, command=lambda ev=ev: run(ev))
            m.add_separator()
            m.add_command(label="☑  Seleccionar todo", command=lambda: run("<<SelectAll>>"))
            m.tk_popup(e.x_root, e.y_root)
            return "break"

        for cls in ("Text", "Entry"):
            self.bind_class(cls, "<Control-KeyPress>", on_key)
            self.bind_class(cls, "<Button-3>", on_right_click)

    def add_dialog(self):
        if self._guard_running():
            return
        AddDialog(self)

    def edit_selected(self):
        if self._guard_running():
            return
        sel = self.pages["contacts"].selected_indexes()
        if sel:
            AddDialog(self, self.contacts[sel[0]])

    def delete_selected(self):
        if self._guard_running():
            return
        sel = self.pages["contacts"].selected_indexes()
        if not sel:
            self.toast("Selecciona uno o más contactos en la tabla (Ctrl o Shift para elegir varios)", "info")
            return
        for i in reversed(sel):
            del self.contacts[i]
        self.contacts_changed()
        self.toast(f"🗑 {len(sel)} contacto{'s' if len(sel) != 1 else ''} eliminado{'s' if len(sel) != 1 else ''}",
                   "info")

    def clear_contacts(self):
        if self._guard_running() or not self.contacts:
            return
        if messagebox.askyesno(APP_NAME, f"¿Eliminar los {len(self.contacts)} contactos de la lista?", parent=self):
            self.contacts.clear()
            self.contacts_changed()

    def save_template(self):
        path = filedialog.asksaveasfilename(parent=self, title="Guardar plantilla", defaultextension=".xlsx",
                                            initialfile="plantilla_contactos.xlsx",
                                            filetypes=[("Excel", "*.xlsx")])
        if not path:
            return
        try:
            write_template(path)
        except PermissionError:
            ProblemDialog(self, "No se pudo guardar", "El archivo está abierto en Excel o la carpeta no permite guardar.", "Cierra el archivo en Excel y vuelve a intentar, o guárdalo con otro nombre o en otra carpeta (por ejemplo el Escritorio).")
            return
        if messagebox.askyesno(APP_NAME, "Plantilla guardada.\n\n1. Borra las 2 filas amarillas de ejemplo.\n"
                                         "2. Escribe el teléfono (sin código de país) y el nombre.\n"
                                         "3. Guarda e impórtala aquí: el país lo eliges al confirmar.\n\n"
                                         "¿Abrirla ahora?",
                               parent=self):
            os.startfile(path)

    def verify_numbers(self):
        page = self.pages["contacts"]
        if self.verifying:
            self.stop_event.set()
            return
        if self._guard_running():
            return
        if self.conn_state != "ready":
            messagebox.showinfo(APP_NAME, "Primero conecta WhatsApp.", parent=self)
            self.show("connect")
            return
        targets = [i for i, c in enumerate(self.contacts) if c.status in ("Pendiente", "Error")]
        if not targets:
            messagebox.showinfo(APP_NAME, "No hay contactos pendientes para verificar.", parent=self)
            return
        self.verifying = True
        self.stop_event.clear()
        page.verify_btn.configure(text="⏹ Cancelar verificación")
        page.vprogress.set(0)
        page.vlabel.pack(side="left", padx=(20, 6))
        page.vprogress.pack(side="left")
        self.worker.submit(self._do_verify, targets)

    def _do_verify(self, targets):
        page = self.pages["contacts"]
        yes = no = 0
        try:
            for n, i in enumerate(targets, 1):
                if self.stop_event.is_set():
                    break
                c = self.contacts[i]
                exists, _ = self.engine.check_number(c.phone)
                if exists is None:
                    self.log("Ahora mismo WhatsApp no permite verificar números. Igual puedes enviar: los que no "
                             "tengan WhatsApp quedarán marcados en el reporte.", "warn")
                    break
                c.status = "Tiene WhatsApp" if exists else "No tiene WhatsApp"
                c.detail = "" if exists else "Este número no está registrado en WhatsApp"
                c.fix = "" if exists else FIX_NO_WHATSAPP
                yes += exists
                no += not exists
                self.ui(page.update_row, i)
                self.ui(page.vprogress.set, n / len(targets))
                self.ui(page.vlabel.configure, text=f"Verificando {n}/{len(targets)}…")
                time.sleep(random.uniform(0.6, 1.4))
        finally:
            def end():
                self.verifying = False
                page.verify_btn.configure(text="🔍 Verificar WhatsApp")
                page.vprogress.pack_forget()
                page.vlabel.pack_forget()
                page.update_stats()
                self.save_session()
                messagebox.showinfo(APP_NAME, f"Verificación terminada.\n\n✔ Con WhatsApp: {yes}\n✖ Sin WhatsApp: {no}",
                                    parent=self)
            self.ui(end)

    # ------------------------------------------------------------- plantillas de mensaje
    def save_message_template(self):
        path = filedialog.asksaveasfilename(parent=self, title="Guardar plantilla de mensaje",
                                            defaultextension=".wasap", filetypes=[("Plantilla Wasap", "*.wasap")])
        if not path:
            return
        data = {"text": self.pages["message"].get_text(), "text_mode": self._text_mode(),
                "attachments": [{"path": a["path"], "type": a["type"]} for a in self.attachments]}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        messagebox.showinfo(APP_NAME, "Plantilla guardada.", parent=self)

    def load_message_template(self):
        path = filedialog.askopenfilename(parent=self, title="Cargar plantilla",
                                          filetypes=[("Plantilla Wasap", "*.wasap"), ("Todos", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_NAME, f"No se pudo leer la plantilla:\n{e}", parent=self)
            return
        page = self.pages["message"]
        page.text.delete("1.0", "end")
        page.text.insert("1.0", data.get("text", ""))
        inv = {v: k for k, v in TEXT_MODES.items()}
        page.text_mode.set(inv.get(data.get("text_mode", "caption"), "Como pie del 1er archivo"))
        missing = []
        self.attachments = []
        for a in data.get("attachments", []):
            if os.path.exists(a["path"]):
                self.attachments.append({"path": a["path"], "name": os.path.basename(a["path"]),
                                         "type": a.get("type") or guess_kind(a["path"]),
                                         "size": os.path.getsize(a["path"])})
            else:
                missing.append(os.path.basename(a["path"]))
        page.refresh_attachments()
        if missing:
            ProblemDialog(self, "Faltan archivos de la plantilla", "No se encontraron: " + ", ".join(missing), "Se movieron o se borraron. Vuelve a agregarlos en «Mensaje» con «Fotos / Videos» o «Documentos».")

    def _text_mode(self):
        return TEXT_MODES.get(self.pages["message"].text_mode.get(), "caption")

    # ------------------------------------------------------------- envío
    def _targets(self, only_pending):
        ok = ("Pendiente", "Tiene WhatsApp", "Error") if only_pending else None
        return [i for i, c in enumerate(self.contacts)
                if (ok is None or c.status in ok) and c.status != "No tiene WhatsApp"
                and c.status not in NO_SEND and c.phone not in self.dnd]

    def _estimate(self, n):
        s = self.pages["send"].settings()
        per = (s["dmin"] + s["dmax"]) / 2 + 4 + 3 * len(self.attachments)
        pauses = (n // s["batch"]) * s["bpause"] if s["batch"] else 0
        return n * per + pauses

    def update_summary(self):
        page = self.pages["send"]
        s = page.settings()
        self.mode_pref = s["mode"]
        n = len(self._targets(s["pending"]))
        page.kpi["targets"].configure(text=str(n))
        page.kpi["files"].configure(text=str(len(self.attachments)))
        page.kpi["eta"].configure(text=human_time(self._estimate(n)) if n else "—")
        ready = self.conn_state == "ready"
        page.kpi["conn"].configure(text="Conectado" if ready else "Sin conexión",
                                   text_color=C["green"] if ready else C["red"])

    def _attachment_payload(self):
        out = []
        for a in self.attachments:
            out.append({"path": a["path"], "name": a["name"], "type": a["type"], "key": file_key(a["path"]),
                        "mime": mime_of(a["path"])})
        return out

    def _prechecks(self):
        if self.conn_state != "ready":
            messagebox.showwarning(APP_NAME, "Primero conecta tu WhatsApp (paso 1).", parent=self)
            self.show("connect")
            return False
        text = self.pages["message"].get_text().strip()
        if not text and not self.attachments:
            messagebox.showwarning(APP_NAME, "El mensaje está vacío. Escribe un texto o agrega archivos (paso 3).",
                                   parent=self)
            self.show("message")
            return False
        for a in self.attachments:
            if not os.path.exists(a["path"]):
                ProblemDialog(self, "Falta un archivo adjunto", f"No se encuentra «{a['name']}»: se movió o se borró.", "Ve a «Mensaje», quítalo con ✕ y vuelve a agregarlo con «Fotos / Videos» o «Documentos».")
                return False
        return True

    def send_test(self):
        if self.running or self.verifying:
            return
        if not self._prechecks():
            return
        s = self.pages["send"].settings()
        num = normalize_phone(s["test_number"], self._country_code())
        if not num:
            messagebox.showwarning(APP_NAME, "Escribe un número de prueba válido (con código de país).", parent=self)
            return
        sample = self.contacts[0] if self.contacts else Contact(phone=num, name="Juan Pérez")
        text = render(self.pages["message"].get_text(), sample)
        atts = self._attachment_payload()
        tm = self._text_mode()
        self.pages["send"].test_btn.configure(state="disabled", text="Enviando…")

        def do():
            try:
                self.engine.prepare(s["mode"])
                self.log(f"Enviando prueba a +{num}…")
                self.engine.send(num, text, atts, tm)
                self.log(f"Prueba enviada a +{num} ✔ Revisa tu WhatsApp.", "ok")
            except Exception as e:  # noqa: BLE001
                what, fix = friendly_error(e)
                fix = fix.replace("pulsa «Reintentar los que fallaron»", "vuelve a pulsar «Enviar prueba»")
                self.log(f"La prueba falló: {what}\n           👉 Qué hacer: {fix}", "error")
                self.ui(ProblemDialog, self, "La prueba no se pudo enviar", what, fix, str(e).splitlines()[0]
                        if str(e) else "")
            finally:
                self.ui(self.pages["send"].test_btn.configure, state="normal", text="Enviar prueba")

        self.worker.submit(do)

    def start_campaign(self):
        if self.running or self._guard_running() or not self._prechecks():
            return
        page = self.pages["send"]
        s = page.settings()
        targets = self._targets(s["pending"])
        if not targets:
            again = self._resendable()
            if not again:
                messagebox.showinfo(APP_NAME, "No hay contactos para enviar.\n\nVe a «Contactos» y agrega números.",
                                    parent=self)
                self.show("contacts")
                return
            if not messagebox.askyesno(APP_NAME, f"Ya les enviaste el mensaje a todos ({len(again)} contacto"
                                                 f"{'s' if len(again) != 1 else ''}).\n\n¿Quieres enviarlo OTRA VEZ "
                                                 "a todos?", parent=self):
                return
            self._mark_for_resend(again)
            targets = self._targets(True)
        template = self.pages["message"].get_text()
        available = set(BUILTIN_VARS) | {k.lower() for c in self.contacts for k in c.fields}
        unknown = sorted({m.group(1) for m in VAR_RE.finditer(template) if m.group(1).lower() not in available})
        if unknown and not messagebox.askyesno(
                APP_NAME, "Estas variables no existen y se enviarán tal cual:\n  " +
                          ", ".join("{" + u + "}" for u in unknown) + "\n\n¿Continuar de todos modos?", parent=self):
            return
        if not messagebox.askyesno(
                APP_NAME, f"Vas a enviar el mensaje a {len(targets)} contactos"
                          f"{' con ' + str(len(self.attachments)) + ' archivo(s)' if self.attachments else ''}.\n\n"
                          f"Tiempo estimado: {human_time(self._estimate(len(targets)))}\n\n"
                          "Mantén el equipo encendido y no cierres el navegador.\n¿Empezar ahora?", parent=self):
            return
        self.running = True
        self.stop_event.clear()
        self.pause_event.clear()
        page.start_btn.configure(state="disabled", text="📤  Enviando…")
        page.pause_btn.configure(state="normal", text="⏸  Pausar")
        page.stop_btn.configure(state="normal")
        page.test_btn.configure(state="disabled")
        page.bar.set(0)
        self.save_session()
        self.worker.submit(self._run_campaign, targets, s, template, self._attachment_payload(), self._text_mode())

    def toggle_pause(self):
        page = self.pages["send"]
        if self.pause_event.is_set():
            self.pause_event.clear()
            page.pause_btn.configure(text="⏸  Pausar")
            self.log("Envío reanudado.", "info")
        else:
            self.pause_event.set()
            page.pause_btn.configure(text="▶  Reanudar")
            self.log("Envío en pausa. Pulsa «Reanudar» para continuar.", "warn")

    def stop_campaign(self):
        if messagebox.askyesno(APP_NAME, "¿Detener el envío? Podrás continuar más tarde con los pendientes.",
                               parent=self):
            self.stop_event.set()
            self.pause_event.clear()

    def _sleep(self, seconds, label):
        """Espera respetando pausa/detención y mostrando la cuenta atrás."""
        page = self.pages["send"]
        end = time.time() + seconds
        last = None
        while True:
            if self.stop_event.is_set():
                return False
            if self.pause_event.is_set():
                remaining = end - time.time()
                self.ui(page.wait_label.configure, text="⏸ En pausa")
                while self.pause_event.is_set() and not self.stop_event.is_set():
                    time.sleep(0.2)
                end = time.time() + max(0, remaining)
                continue
            left = end - time.time()
            if left <= 0:
                break
            sec = int(left) + 1
            if sec != last:
                last = sec
                self.ui(page.wait_label.configure, text=f"{label} {human_time(sec)}")
                if sec % 5 == 0:  # durante las esperas también se leen las respuestas que llegan
                    self._process_inbox()
            time.sleep(0.2)
        self.ui(page.wait_label.configure, text="")
        return True

    def _run_campaign(self, targets, s, template, atts, text_mode):
        page, cpage = self.pages["send"], self.pages["contacts"]
        total = len(targets)
        sent = failed = skipped = streak = 0
        started = time.time()
        reason = None
        try:
            self.engine.prepare()
            self.log(f"▶ Inicio del envío a {total} contactos.")
            for n, i in enumerate(targets, 1):
                if not self._sleep(0, ""):
                    break
                c = self.contacts[i]
                if c.phone in self.dnd:  # pidió la baja mientras tanto: nunca se le envía
                    self._mark_dnd(c)
                    self.ui(cpage.update_row, i)
                    continue
                already_verified = c.status == "Tiene WhatsApp"
                c.status, c.detail = "Enviando…", ""
                self.ui(cpage.update_row, i)
                self.ui(page.prog_label.configure, text=f"Enviando a {c.name or '+' + c.phone}…")
                try:
                    if not self.engine.alive:
                        raise EngineError("El navegador se cerró")
                    chat_id = None
                    if s["verify"] and not already_verified:
                        exists, chat_id = self.engine.check_number(c.phone)
                        if exists is False:
                            c.status, c.detail = "No tiene WhatsApp", "Este número no está registrado en WhatsApp"
                            c.fix = FIX_NO_WHATSAPP
                            skipped += 1
                            self.log(f"[{n}/{total}] ⚠ {format_phone(c.phone)} no tiene WhatsApp, se omite.\n"
                                     f"           👉 Qué hacer: {FIX_NO_WHATSAPP}", "warn")
                            self.ui(cpage.update_row, i)
                            self._progress(n, total, sent, failed, skipped, started)
                            continue
                    text = render(template, c)
                    self.engine.send(c.phone, text, atts, text_mode, chat_id)
                    c.status, c.detail = "Enviado", datetime.now().strftime("%d/%m/%Y %H:%M")
                    c.sent_ts = time.time() - 5
                    sent += 1
                    if s.get("crm", True):
                        self.crm.on_sent(c)
                    self.log(f"[{n}/{total}] ✔ Enviado a {c.name + ' ' if c.name else ''}+{c.phone}", "ok")
                    streak = 0
                except Exception as e:  # noqa: BLE001
                    # un error no detiene nada: se anota y se pasa al siguiente número
                    c.status = "Error"
                    c.detail, c.fix = friendly_error(e)
                    failed += 1
                    streak += 1
                    self.log(f"[{n}/{total}] ✖ {format_phone(c.phone)}: {c.detail} (sigue con el siguiente)\n"
                             f"           👉 Qué hacer: {c.fix}", "error")
                    if not self.engine.alive:
                        reason = ("Se cerró el navegador y el envío se detuvo.\n👉 Qué hacer: ve a «Conectar», "
                                  "vuelve a conectar y pulsa «Iniciar envío»: seguirá con los que faltan.")
                        self.ui(cpage.update_row, i)
                        break
                    if streak >= 5 and self.engine.state().get("state") not in ("ready", "syncing"):
                        reason = ("Se perdió la conexión con WhatsApp (5 errores seguidos).\n👉 Qué hacer: revisa que "
                                  "tu teléfono tenga internet, ve a «Conectar», vuelve a conectar y pulsa «Iniciar "
                                  "envío»: seguirá con los que faltan.")
                        self.ui(cpage.update_row, i)
                        break
                self.ui(cpage.update_row, i)
                self._progress(n, total, sent, failed, skipped, started)
                if n % 5 == 0:
                    self.ui(self.save_session)
                if n < total:
                    if c.status == "Error":  # tras un error no hace falta esperar todo el intervalo
                        if not self._sleep(random.uniform(3, 6), "↪ Siguiente número en"):
                            break
                    elif s["batch"] and sent and sent % s["batch"] == 0:
                        pause = random.uniform(s["bpause"] * 0.8, s["bpause"] * 1.2)
                        self.log(f"☕ Descanso de {human_time(pause)} para cuidar tu número.", "muted")
                        if not self._sleep(pause, "☕ Descanso, se reanuda en"):
                            break
                    elif not self._sleep(random.uniform(s["dmin"], s["dmax"]), "⏳ Próximo mensaje en"):
                        break
        except Exception as e:  # noqa: BLE001
            what, fix = friendly_error(e)
            reason = f"El envío se detuvo: {what}.\n👉 Qué hacer: {fix}"
            self.log(reason, "error")
        finally:
            for c in self.contacts:
                if c.status == "Enviando…":
                    c.status = "Pendiente"
            stopped = self.stop_event.is_set()
            elapsed = time.time() - started
            stats = {"sent": sent, "failed": failed, "skipped": skipped, "elapsed": elapsed,
                     "pending": sum(1 for i in targets if self.contacts[i].status == "Pendiente")}
            self.log(("⏹ Envío detenido. " if stopped else "🏁 Envío terminado. ") +
                     f"✔ {sent} enviados  ·  ✖ {failed} con error  ·  ⚠ {skipped} sin WhatsApp  ·  "
                     f"⏱ {human_time(elapsed)}", "ok" if not failed else "warn")
            self.ui(self._campaign_done, stats, stopped, reason, list(targets))

    def _progress(self, n, total, sent, failed, skipped, started):
        page = self.pages["send"]
        elapsed = time.time() - started
        eta = elapsed / n * (total - n) if n else 0
        self.ui(page.bar.set, n / total)
        self.ui(page.prog_label.configure, text=f"{n} de {total}  ({n * 100 // total}%)")
        self.ui(page.count_label.configure,
                text=f"✔ {sent}   ✖ {failed}   ⚠ {skipped}   ·   Restante ≈ {human_time(eta)}")

    def _campaign_done(self, stats, stopped, reason, targets):
        page = self.pages["send"]
        self.running = False
        page.start_btn.configure(state="normal", text="🚀  INICIAR ENVÍO")
        page.pause_btn.configure(state="disabled", text="⏸  Pausar")
        page.stop_btn.configure(state="disabled")
        page.test_btn.configure(state="normal")
        page.wait_label.configure(text="")
        page.prog_label.configure(text="Envío detenido." if stopped or reason else "¡Envío terminado!")
        self.pages["contacts"].refresh()
        self.pages["crm"].refresh()
        self.update_summary()
        self.update_steps()
        self.save_session()
        # el reporte se guarda solo, para no perderlo nunca
        report = None
        campaign = [self.contacts[i] for i in targets if i < len(self.contacts)]
        try:
            folder = reports_dir()
            report = os.path.join(folder, f"reporte_{datetime.now():%Y-%m-%d_%H-%M}.xlsx")
            export_report(report, campaign)
            self.log(f"📊 Reporte guardado en: {report}", "ok")
        except Exception as e:  # noqa: BLE001
            self.log(f"No se pudo guardar el reporte automático: {e}", "warn")
            report = None
        self.last_report = report
        self.bell()
        try:
            self.deiconify()
            self.lift()
            self.attributes("-topmost", True)
            self.after(500, lambda: self.attributes("-topmost", False))
        except tk.TclError:
            pass
        FinishDialog(self, stats, stopped, reason, campaign, report)

    def retry_failed(self, auto_start=False):
        if self._guard_running():
            return
        n = 0
        for c in self.contacts:
            if c.status == "Error":
                c.status, c.detail = "Pendiente", ""
                n += 1
        self.pages["contacts"].refresh()
        self.update_summary()
        if not n:
            self.toast("No hay envíos con error 👍", "info")
            return
        if auto_start:
            self.show("send")
            self.start_campaign()
        else:
            self.toast(f"🔁 {n} contactos con error volvieron a «Pendiente». Pulsa «Iniciar envío» para reintentar.")

    def _resendable(self):
        """Contactos que ya recibieron el mensaje y se les puede volver a enviar (nunca a quien pidió BAJA)."""
        return [c for c in self.contacts if c.status in ("Enviado", "Respondió SÍ", "Respondió")
                and c.phone not in self.dnd]

    def _mark_for_resend(self, contacts):
        for c in contacts:
            c.status, c.detail, c.sent_ts = "Pendiente", "", 0.0
        self.contacts_changed()
        self.update_summary()

    def resend_all(self):
        if self._guard_running():
            return
        again = self._resendable()
        if not again:
            self.toast("Todavía no hay contactos con el mensaje enviado.", "info")
            return
        blocked = sum(1 for c in self.contacts if c.status in NO_SEND)
        extra = f"\n\n(Los {blocked} que pidieron BAJA o están en «No molestar» no recibirán nada.)" if blocked else ""
        if not messagebox.askyesno(APP_NAME, f"¿Enviar el mensaje OTRA VEZ a los {len(again)} contactos que ya lo "
                                             f"recibieron?{extra}", parent=self):
            return
        self._mark_for_resend(again)
        self.show("send")
        self.start_campaign()

    # ------------------------------------------------------------- embudo (CRM)
    def currency(self):
        return currency_for(self._country_code() or (self.me or "")[:2])

    def add_selected_to_crm(self):
        page = self.pages["contacts"]
        sel = page.selected_indexes() or list(range(len(self.contacts)))
        items = [self.contacts[i] for i in sel if self.contacts[i].status not in NO_SEND]
        if not items:
            self.toast("No hay contactos para pasar al embudo.", "info")
            return
        new = sum(1 for c in items if not self.crm.get(c.phone))
        for c in items:
            # todos entran en «Nuevo contacto»; luego tú los mueves a la etapa que corresponda
            self.crm.upsert(c.phone, c.name, role="new", source="lista de contactos", save=False)
        self.crm.save()
        self.update_steps()
        self.toast(f"📊 {new} cliente{'s' if new != 1 else ''} nuevo{'s' if new != 1 else ''} en el Embudo"
                   + (f" ({len(items) - new} ya estaban)" if len(items) - new else "") + ". Ábrelo en «📊 Embudo (CRM)».")

    def send_to_stage(self, sid):
        """Carga los clientes de una etapa como lista de envío y lleva a escribir el mensaje."""
        if self._guard_running():
            return
        stage = self.crm.stage(sid)
        leads = [l for l in self.crm.leads_in(sid) if l["phone"] not in self.dnd and not is_example(l)]
        if not leads:
            self.toast(f"La etapa «{stage['name']}» no tiene clientes a quienes enviar.", "info")
            return
        pending = sum(1 for c in self.contacts if c.status in ("Pendiente", "Tiene WhatsApp", "Error"))
        if pending and not messagebox.askyesno(
                APP_NAME, f"Tu lista actual tiene {pending} contactos sin enviar.\n\n¿Reemplazarla por los "
                          f"{len(leads)} clientes de «{stage['name']}»?", parent=self):
            return
        self.contacts[:] = [Contact(phone=l["phone"], name=l.get("name", ""), raw="+" + l["phone"],
                                    fields={"etapa": stage["name"], "valor": f"{l.get('value') or ''}",
                                            "etiquetas": ", ".join(l.get("tags", []))}) for l in leads]
        self.contacts_changed()
        self.show("message")
        self.toast(f"📤 Se cargaron {len(leads)} clientes de «{stage['name']}». Escribe tu mensaje y ve a «Enviar».",
                   "ok", 6000)

    def open_chat(self, phone):
        if is_example(self.crm.get(phone)):
            self.toast("Es un cliente de ejemplo: no tiene un chat real. Con tus clientes, este botón abre su chat.",
                       "info")
            return
        if self.conn_state != "ready":
            os.startfile(f"https://wa.me/{phone}")
            self.toast("WhatsApp no está conectado en el programa: se abrió el chat en tu navegador.", "info")
            return
        if self.running:
            self.toast("Espera a que termine el envío para abrir chats.", "info")
            return

        def do():
            self.engine.open_chat(phone)
            self.engine.set_hidden(False)
            self.ui(self.set_conn_state, self.conn_state)
        self.worker.submit(do)

    def crm_changed(self):
        """Algo cambió en el embudo: actualiza lo que esté a la vista y los contadores del menú."""
        if self.current_page == "crm":
            self.pages["crm"].refresh()
        elif self.current_page == "follow":
            self.pages["follow"].refresh()
        self.update_steps()

    # ------------------------------------------------------------- respuestas en tiempo real
    MEDIA_LABELS = {"image": "[foto]", "video": "[video]", "ptt": "[nota de voz]", "audio": "[audio]",
                    "document": "[documento]", "sticker": "[sticker]", "location": "[ubicación]",
                    "vcard": "[contacto]"}

    def _process_inbox(self):
        """Lee los mensajes que llegaron (se llama desde el hilo de trabajo, cada pocos segundos)."""
        if not self._prepared or not self.engine.alive:
            return
        try:
            msgs = self.engine.poll_inbox()
        except Exception:  # noqa: BLE001 - leer respuestas nunca debe frenar un envío
            return
        for m in msgs:
            try:
                self._on_incoming(str(m.get("phone", "")), m.get("body") or "", m.get("type") or "")
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _on_incoming(self, phone, body, mtype):
        contact = next((c for c in self.contacts if c.phone == phone), None)
        lead, hist = self.crm.get(phone), self.history.get(phone)
        sent_states = ("Enviado", "Respondió", "Respondió SÍ", "Pidió BAJA")
        if not lead and not hist and not (contact and contact.status in sent_states):
            return  # alguien que no está en tus envíos ni en tu embudo (amigos, familia…): no se toca
        text = body.strip().replace("\n", " ")[:120] or self.MEDIA_LABELS.get(mtype, "[mensaje]")
        kind = classify_reply([body]) if body.strip() else "otro"
        name = (contact and contact.name) or (lead and lead.get("name")) or (hist and hist.get("name")) or ""
        if contact and contact.status in sent_states:
            if kind == "baja":
                contact.status, contact.detail = "Pidió BAJA", f"Respondió: «{text}»"
            elif contact.status != "Pidió BAJA":
                contact.status = "Respondió SÍ" if kind == "si" else "Respondió"
                contact.detail = f"Respondió: «{text}»"
        if kind == "baja":
            self.add_to_dnd(contact or Contact(phone=phone, name=name), f"Pidió la baja: «{text}»")
        is_new = self.crm.on_reply(Contact(phone=phone, name=name), kind, text)
        if is_new:
            self.ui(self._notify_reply, phone, name, kind, text)

    def _notify_reply(self, phone, name, kind, text):
        who = name or format_phone(phone)
        icon = {"si": "✅", "baja": "🚫"}.get(kind, "💬")
        self.toast(f"{icon} Nueva respuesta de {who}: «{text[:70]}»\nSu tarjeta parpadea en «Embudo (CRM)»: "
                   "muévela a la etapa que corresponda.", "info", 7000)
        self.log(f"{icon} {who} respondió: «{text}»", "ok")
        self.bell()
        i = next((k for k, c in enumerate(self.contacts) if c.phone == phone), None)
        if i is not None:
            self.pages["contacts"].update_row(i)
            self.pages["contacts"].update_stats()
        self.crm_changed()

    def send_one(self, phone, text):
        """Mensaje individual desde la ficha del CRM. Devuelve True si se puso en marcha."""
        if is_example(self.crm.get(phone)):
            self.toast("Es un cliente de ejemplo: no se le envían mensajes.", "info")
            return False
        if phone in self.dnd:
            ProblemDialog(self, "Este cliente pidió no recibir mensajes", "Está en la lista «No molestar».",
                          "Si te pidió que le vuelvas a escribir, quítalo de «No molestar» desde «Contactos» "
                          "(clic derecho) y vuelve a intentar.")
            return False
        if self.conn_state != "ready":
            ProblemDialog(self, "WhatsApp no está conectado", "Para enviar hace falta tener WhatsApp conectado.",
                          "Ve a «Conectar», conecta tu WhatsApp y vuelve a intentar.")
            return False
        if self.running or self.verifying:
            self.toast("Espera a que termine el envío en curso.", "info")
            return False

        def do():
            try:
                self.engine.send(phone, text, [], "caption")
                self.crm.add_note(phone, f"Mensaje enviado: «{text[:80]}»", kind="sent")
                self.log(f"📤 Mensaje enviado a {format_phone(phone)}", "ok")
                self.ui(self.toast, f"📤 Mensaje enviado a {format_phone(phone)}")
                self.ui(self.pages["crm"].refresh)
            except Exception as e:  # noqa: BLE001
                what, fix = friendly_error(e)
                fix = fix.replace("pulsa «Reintentar los que fallaron»", "vuelve a intentar")
                self.ui(ProblemDialog, self, "No se pudo enviar el mensaje", what, fix, str(e).splitlines()[0])
        self.worker.submit(do)
        return True

    def new_campaign(self):
        """Vuelve al inicio con una lista vacía; el mensaje y los archivos se conservan."""
        if self._guard_running():
            return
        # los ya enviados se guardan en el historial para poder revisar sus respuestas más tarde
        for c in self.contacts:
            if c.sent_ts and c.status in ("Enviado", "Respondió"):
                self.history[c.phone] = {"phone": c.phone, "name": c.name, "sent_ts": c.sent_ts}
        self.contacts.clear()
        page = self.pages["send"]
        page.bar.set(0)
        page.prog_label.configure(text="Listo para enviar.")
        page.count_label.configure(text="")
        self.contacts_changed()
        self.update_summary()
        self.show("contacts")
        self.toast("🏠 Todo listo para una lista nueva. Tu mensaje y tus archivos se mantienen.", "info")

    def export_report(self):
        if not self.contacts:
            messagebox.showinfo(APP_NAME, "No hay contactos para exportar.", parent=self)
            return
        path = filedialog.asksaveasfilename(parent=self, title="Exportar informe", defaultextension=".xlsx",
                                            initialfile=f"informe_envio_{datetime.now():%Y%m%d_%H%M}.xlsx",
                                            filetypes=[("Excel", "*.xlsx"), ("CSV", "*.csv")])
        if not path:
            return
        try:
            export_report(path, self.contacts)
        except PermissionError:
            ProblemDialog(self, "No se pudo guardar", "El archivo está abierto en Excel o la carpeta no permite guardar.", "Cierra el archivo en Excel y vuelve a intentar, o guárdalo con otro nombre o en otra carpeta (por ejemplo el Escritorio).")
            return
        if messagebox.askyesno(APP_NAME, "Informe guardado. ¿Abrirlo ahora?", parent=self):
            os.startfile(path)

    # ------------------------------------------------------------- sesión
    def _load_session(self):
        try:
            with open(SESSION_FILE, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save_session(self):
        try:
            data = {
                "contacts": [c.to_dict() for c in self.contacts],
                "text": self.pages["message"].get_text(),
                "text_mode": self._text_mode(),
                "attachments": [{"path": a["path"], "type": a["type"]} for a in self.attachments],
                "settings": self.pages["send"].settings(),
                "country": self.pages["contacts"].country.get(),
                "browser": self.pages["connect"].browser.get(),
                "auto_hide": bool(self.pages["connect"].auto_hide.get()),
                "was_connected": self.was_connected,
                "history": list(self.history.values()),
                "theme": "dark" if is_dark() else "light",
            }
            tmp = SESSION_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, SESSION_FILE)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _autosave(self):
        self.save_session()
        self.after(30000, self._autosave)

    def on_close(self):
        if self.running and not messagebox.askyesno(APP_NAME, "Hay un envío en curso. ¿Salir de todos modos?",
                                                    parent=self):
            return
        self.stop_event.set()
        self.save_session()
        self.withdraw()
        closer = threading.Thread(target=self.engine.close, daemon=True)
        closer.start()
        deadline = time.time() + 15  # da tiempo a cerrar bien el navegador

        def wait():
            if closer.is_alive() and time.time() < deadline:
                self.after(200, wait)
            else:
                self.destroy()
        wait()


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("WasapMasivo.App")
        except Exception:  # noqa: BLE001
            pass
    try:  # el modo elegido la última vez (claro u oscuro)
        with open(SESSION_FILE, encoding="utf-8") as f:
            theme = json.load(f).get("theme", "dark")
    except (OSError, ValueError):
        theme = "dark"
    ctk.set_appearance_mode(theme)
    ctk.set_default_color_theme("green")
    App().mainloop()


if __name__ == "__main__":
    main()
