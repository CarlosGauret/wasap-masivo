"""Piezas visuales compartidas (colores, fuentes, botones, tarjetas y ventanas) de Wasap Masivo."""
import tkinter as tk

import customtkinter as ctk

from wa_engine import resource_path

# Cada color es (modo claro, modo oscuro). Los widgets de CustomTkinter cambian solos al cambiar de modo;
# para Tkinter puro (menús, tablas, etiquetas de texto) se usa col(), que devuelve el color del modo actual.
C = dict(bg=("#EEF1F4", "#0B141A"), side=("#F7F8FA", "#111B21"), card=("#FFFFFF", "#1F2C34"),
         card2=("#E3E8EC", "#2A3942"), hover=("#D3DAE0", "#33454F"), text=("#111B21", "#E9EDEF"),
         muted=("#667781", "#8696A0"), sub=("#54656F", "#9FB1BA"), faint=("#9AA6AD", "#53636E"),
         green=("#12A150", "#25D366"), teal=("#00A884", "#00A884"), teal_h=("#008F72", "#008F72"),
         bubble=("#D9FDD3", "#005C4B"), red=("#D93036", "#E5484D"), red_h=("#B5262B", "#C53A3F"),
         amber=("#C77700", "#F5A623"), amber_h=("#A86400", "#D48E1A"), blue=("#0A7CBF", "#53BDEB"),
         chat=("#EFEAE2", "#0B141A"), tick=("#53BDEB", "#9FD8C9"))


def is_dark():
    return ctk.get_appearance_mode() == "Dark"


def col(value):
    """Color del modo actual: acepta un nombre de C, una tupla (claro, oscuro) o un color simple."""
    v = C.get(value, value) if isinstance(value, str) else value
    if isinstance(v, (tuple, list)):
        return v[1] if is_dark() else v[0]
    return v


def menu(master):
    """Menú contextual con los colores del modo actual."""
    return tk.Menu(master, tearoff=0, bg=col("card"), fg=col("text"), activebackground=col("teal"),
                   activeforeground="white", bd=0, font=("Segoe UI", 11))


_fonts = {}


def F(size, weight="normal"):
    key = (size, weight)
    if key not in _fonts:
        _fonts[key] = ctk.CTkFont(family="Segoe UI", size=size, weight=weight)
    return _fonts[key]


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_time(sec):
    sec = int(max(0, sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} h {m} min"
    if m:
        return f"{m} min {s} s"
    return f"{s} s"


def card(master, **kw):
    kw.setdefault("fg_color", C["card"])
    kw.setdefault("corner_radius", 14)
    return ctk.CTkFrame(master, **kw)


def button(master, text, command, kind="primary", **kw):
    styles = {"primary": (C["teal"], C["teal_h"], "white"), "ghost": (C["card2"], C["hover"], C["text"]),
              "danger": (C["red"], C["red_h"], "white"), "warn": (C["amber"], C["amber_h"], "#1b1b1b"),
              "flat": ("transparent", C["card2"], C["text"])}
    fg, hv, tc = styles[kind]
    kw.setdefault("height", 36)
    kw.setdefault("corner_radius", 10)
    kw.setdefault("font", F(13, "bold"))
    return ctk.CTkButton(master, text=text, command=command, fg_color=fg, hover_color=hv, text_color=tc, **kw)


def page_header(master, title, subtitle):
    f = ctk.CTkFrame(master, fg_color="transparent")
    f.pack(fill="x", padx=28, pady=(24, 10))
    ctk.CTkLabel(f, text=title, font=F(26, "bold"), text_color=C["text"]).pack(anchor="w")
    ctk.CTkLabel(f, text=subtitle, font=F(13), text_color=C["muted"]).pack(anchor="w", pady=(2, 0))
    return f


class Dialog(ctk.CTkToplevel):
    def __init__(self, app, title, width=520, height=420):
        super().__init__(app)
        self.app = app
        self.title(title)
        self.configure(fg_color=C["side"])
        scale = ctk.ScalingTracker.get_window_scaling(app)
        x = app.winfo_rootx() + int(app.winfo_width() - width * scale) // 2
        y = app.winfo_rooty() + int(app.winfo_height() - height * scale) // 3
        self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        self.transient(app)
        self.after(250, self._settle)

    def _settle(self):
        try:
            self.iconbitmap(resource_path("icon.ico"))
        except tk.TclError:
            pass
        self.lift()
        self.focus_force()
        try:
            self.grab_set()
        except tk.TclError:
            pass


def bind_click(widget, command, on_enter=None, on_leave=None):
    """Hace clicable un widget y todos sus hijos (para tarjetas)."""
    widget.bind("<Button-1>", lambda e: command())
    if on_enter:
        widget.bind("<Enter>", lambda e: on_enter())
        widget.bind("<Leave>", lambda e: on_leave())
    for child in widget.winfo_children():
        bind_click(child, command, on_enter, on_leave)


class ProblemDialog(Dialog):
    """Error explicado en dos partes: qué pasó y qué hacer."""

    def __init__(self, app, title, what, fix, detail=""):
        super().__init__(app, title, 560, 360 if not detail else 420)
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=24, pady=(20, 10))
        ctk.CTkLabel(head, text="⚠️", font=F(36)).pack(side="left", padx=(0, 12))
        ctk.CTkLabel(head, text=title, font=F(20, "bold"), anchor="w", justify="left", wraplength=440).pack(
            side="left", fill="x", expand=True)

        box = card(self)
        box.pack(fill="x", padx=24, pady=(0, 8))
        ctk.CTkLabel(box, text="Qué pasó", font=F(12, "bold"), text_color=C["red"], anchor="w").pack(
            fill="x", padx=16, pady=(12, 0))
        ctk.CTkLabel(box, text=what, font=F(14), anchor="w", justify="left", wraplength=480).pack(
            fill="x", padx=16, pady=(2, 12))

        box2 = card(self, border_width=2, border_color=C["teal"])
        box2.pack(fill="x", padx=24, pady=(0, 8))
        ctk.CTkLabel(box2, text="👉  Qué hacer", font=F(12, "bold"), text_color=C["green"], anchor="w").pack(
            fill="x", padx=16, pady=(12, 0))
        ctk.CTkLabel(box2, text=fix, font=F(14), anchor="w", justify="left", wraplength=480).pack(
            fill="x", padx=16, pady=(2, 12))
        if detail:
            ctk.CTkLabel(self, text=f"Detalle técnico: {detail[:200]}", font=F(10), text_color=C["muted"],
                         anchor="w", justify="left", wraplength=500).pack(fill="x", padx=26)
        button(self, "Entendido", self.destroy, height=42).pack(side="bottom", fill="x", padx=24, pady=16)
        self.bind("<Return>", lambda e: self.destroy())
        self.bind("<Escape>", lambda e: self.destroy())
