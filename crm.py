"""Embudo de ventas (CRM) estilo Kommo: etapas, tarjetas que se arrastran, ficha del cliente y seguimientos."""
import json
import os
import threading
import time
import tkinter as tk
import uuid
from datetime import date, datetime, timedelta
from tkinter import filedialog, messagebox

import customtkinter as ctk

from contacts import format_phone, has_country_code, normalize_phone
from ui_kit import C, Dialog, F, ProblemDialog, button, card, col, menu, page_header

PALETTE = ["#53BDEB", "#FFD54F", "#00A884", "#F5A623", "#25D366", "#E5484D", "#C792EA", "#FF7AB6", "#7C8A93"]
DEFAULT_STAGES = [("Nuevo contacto", "#53BDEB", "new"), ("Contactado", "#FFD54F", "contacted"),
                  ("Interesado", "#00A884", "interested"), ("Negociación", "#F5A623", ""),
                  ("Ganado", "#25D366", "won"), ("Perdido", "#E5484D", "lost")]
CURRENCY = {"51": "S/", "34": "€", "55": "R$", "58": "Bs", "591": "Bs", "595": "₲", "502": "Q", "504": "L",
            "505": "C$", "506": "₡", "507": "B/."}
ACT_ICONS = {"created": "🆕", "stage": "➡️", "note": "📝", "sent": "📤", "reply": "💬", "edit": "✏️"}
MAX_CARDS = 120  # por columna; el buscador encuentra el resto


def is_example(lead):
    return bool(lead) and lead.get("source") == "ejemplo"


def currency_for(cc):
    return CURRENCY.get(cc, "$")


def money(value, cur):
    if not value:
        return ""
    return f"{cur} {value:,.0f}" if float(value).is_integer() else f"{cur} {value:,.2f}"


def parse_money(text):
    t = (text or "").strip().replace(" ", "")
    for sym in ("S/", "R$", "C$", "B/.", "$", "€", "Bs", "Q", "₡", "₲", "L"):
        t = t.replace(sym, "")
    if not t:
        return 0.0
    if t.count(",") and t.count("."):            # 1,200.50 o 1.200,50
        t = t.replace(",", "") if t.rfind(".") > t.rfind(",") else t.replace(".", "").replace(",", ".")
    elif t.count(",") == 1 and len(t.split(",")[1]) <= 2:
        t = t.replace(",", ".")                   # 99,90
    elif t.count(".") >= 1 and all(len(p) == 3 for p in t.split(".")[1:]):
        t = t.replace(".", "")                    # 1.500 o 1.500.000 (punto de miles)
    else:
        t = t.replace(",", "")
    try:
        return max(0.0, float(t))
    except ValueError:
        return None


def follow_state(iso):
    """'overdue', 'today', 'soon' o None según la fecha del próximo seguimiento."""
    if not iso:
        return None
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return None
    today = date.today()
    if d < today:
        return "overdue"
    if d == today:
        return "today"
    return "soon"


DAYS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")


def weekday_date(iso):
    d = date.fromisoformat(iso)
    return f"{DAYS[d.weekday()]} {d:%d/%m}"


def nice_date(iso):
    try:
        d = date.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    delta = (d - date.today()).days
    if delta == 0:
        return "hoy"
    if delta == 1:
        return "mañana"
    if delta == -1:
        return "ayer"
    return d.strftime("%d/%m")


# =============================================================================== datos
class CRMStore:
    """Guarda etapas y clientes en un JSON. Es seguro llamarlo desde el hilo de envío."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.stages = []
        self.leads = {}
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            self.stages = data.get("stages") or []
            self.leads = {l["phone"]: l for l in data.get("leads", []) if l.get("phone")}
            self.meta = data.get("meta") or {}
        except (OSError, ValueError, KeyError, TypeError):
            self.stages, self.leads, self.meta = [], {}, {}
        if not self.stages:
            self.stages = [{"id": uuid.uuid4().hex[:8], "name": n, "color": c, "role": r} for n, c, r in DEFAULT_STAGES]
        valid = {s["id"] for s in self.stages}
        for lead in self.leads.values():  # clientes de etapas que ya no existen -> primera etapa
            if lead.get("stage") not in valid:
                lead["stage"] = self.stages[0]["id"]

    def save(self):
        with self.lock:
            data = {"stages": self.stages, "leads": list(self.leads.values()), "meta": self.meta}
            tmp = self.path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
                os.replace(tmp, self.path)
            except OSError:
                pass

    # ---------------------------------------------------------------- etapas
    def stage(self, sid):
        return next((s for s in self.stages if s["id"] == sid), None)

    def stage_by_role(self, role):
        return next((s for s in self.stages if s.get("role") == role), None)

    def stage_name(self, sid):
        s = self.stage(sid)
        return s["name"] if s else "—"

    def add_stage(self, name, color, before_role=("won", "lost")):
        with self.lock:
            s = {"id": uuid.uuid4().hex[:8], "name": name, "color": color, "role": ""}
            # las etapas nuevas van antes de «Ganado» y «Perdido», como en Kommo
            idx = next((i for i, st in enumerate(self.stages) if st.get("role") in before_role), len(self.stages))
            self.stages.insert(idx, s)
            self.save()
            return s

    def update_stage(self, sid, name=None, color=None):
        with self.lock:
            s = self.stage(sid)
            if s:
                if name:
                    s["name"] = name
                if color:
                    s["color"] = color
                self.save()

    def move_stage(self, sid, delta):
        with self.lock:
            i = next((k for k, s in enumerate(self.stages) if s["id"] == sid), None)
            j = (i if i is not None else 0) + delta
            if i is None or not 0 <= j < len(self.stages):
                return
            self.stages[i], self.stages[j] = self.stages[j], self.stages[i]
            self.save()

    def delete_stage(self, sid):
        with self.lock:
            if len(self.stages) <= 1:
                return None
            others = [s for s in self.stages if s["id"] != sid]
            target = others[0]
            for lead in self.leads.values():
                if lead["stage"] == sid:
                    self._move(lead, target["id"], "La etapa se eliminó")
            self.stages = others
            self.save()
            return target

    # ---------------------------------------------------------------- clientes
    def _act(self, lead, kind, text):
        lead.setdefault("acts", []).append({"ts": time.time(), "kind": kind, "text": text})
        lead["acts"] = lead["acts"][-200:]
        lead["updated"] = time.time()

    def _move(self, lead, sid, why=""):
        if lead["stage"] == sid:
            return False
        old = self.stage_name(lead["stage"])
        lead["stage"], lead["stage_ts"] = sid, time.time()
        lead["unread"] = False  # moverlo cuenta como «ya lo vi»
        self._act(lead, "stage", f"{old} ➜ {self.stage_name(sid)}" + (f" ({why})" if why else ""))
        return True

    def get(self, phone):
        return self.leads.get(phone)

    def upsert(self, phone, name="", role="new", source="", save=True):
        with self.lock:
            lead = self.leads.get(phone)
            if lead is None:
                st = self.stage_by_role(role) or self.stages[0]
                now = time.time()
                lead = {"phone": phone, "name": name, "stage": st["id"], "value": 0.0, "tags": [], "follow": "",
                        "created": now, "stage_ts": now, "updated": now, "acts": [], "source": source}
                self.leads[phone] = lead
                self._act(lead, "created", f"Agregado al embudo{f' ({source})' if source else ''}")
            elif name and not lead.get("name"):
                lead["name"] = name
            if save:
                self.save()
            return lead

    def move(self, phone, sid, why=""):
        with self.lock:
            lead = self.leads.get(phone)
            if lead and self._move(lead, sid, why):
                self.save()
                return True
            return False

    def add_note(self, phone, text, kind="note"):
        with self.lock:
            lead = self.leads.get(phone)
            if lead and text.strip():
                self._act(lead, kind, text.strip())
                self.save()

    def update(self, phone, **fields):
        with self.lock:
            lead = self.leads.get(phone)
            if not lead:
                return
            if "stage" in fields:
                self._move(lead, fields.pop("stage"), "cambiado en la ficha")
            lead.update(fields)
            lead["updated"] = time.time()
            self.save()

    def delete(self, phone):
        with self.lock:
            self.leads.pop(phone, None)
            self.save()

    def leads_in(self, sid):
        with self.lock:
            return sorted((l for l in self.leads.values() if l["stage"] == sid),
                          key=lambda l: l.get("stage_ts", 0), reverse=True)

    # ---------------------------------------------------------------- automatizaciones
    def on_sent(self, contact):
        """Un mensaje masivo llegó: el cliente aparece en «Nuevo contacto».

        Si ya estaba en el embudo, se queda en su etapa (no se le hace retroceder).
        """
        with self.lock:
            lead = self.upsert(contact.phone, contact.name, role="new", source="envío masivo", save=False)
            self._act(lead, "sent", "Recibió el mensaje masivo")
            self.save()

    # ---------------------------------------------------------------- clientes de ejemplo
    def example_count(self):
        return sum(1 for l in self.leads.values() if is_example(l))

    def remove_examples(self):
        with self.lock:
            self.leads = {p: l for p, l in self.leads.items() if not is_example(l)}
            self.save()

    def seed_examples(self):
        """Crea clientes de ejemplo (una sola vez) para ver cómo funciona el embudo. Devuelve True si los creó."""
        with self.lock:
            if self.meta.get("examples_seeded"):
                return False  # ya se crearon una vez (si el usuario los quitó, no vuelven)
            today = date.today()
            nego = next((s for s in self.stages if s["name"].lower().startswith("negoci")), None)
            # (etapa, nombre, valor, etiquetas, días hasta el seguimiento, respuesta sin ver, nota)
            demo = [("new", "Ana Torres", 0, [], None, ("si", "Sí, me interesa 😀"), None),
                    ("new", "Carlos Ruiz", 0, [], None, ("otro", "¿Cuál es el precio?"), None),
                    ("new", "Lucía Gómez", 0, [], 0, None, "Llamar después de las 5 pm"),
                    ("contacted", "Luis Peña", 350, ["mayorista"], 1, None, "Le interesa el combo familiar"),
                    ("interested", "Rosa Núñez", 1200, ["vip"], -1, None, "Pidió precios por mayor"),
                    (nego, "Jorge Salas", 2500, [], 3, None, "Le envié la cotización por WhatsApp"),
                    ("won", "María López", 1800, ["vip"], None, None, "Pagó por transferencia ✅"),
                    ("lost", "Pedro Díaz", 0, [], None, None, "Respondió BAJA")]
            for i, (role, name, value, tags, days, reply, note) in enumerate(demo, 1):
                phone = f"5190000000{i}"
                if isinstance(role, dict):
                    lead = self.upsert(phone, f"{name} (ejemplo)", role="contacted", source="ejemplo", save=False)
                    self._move(lead, role["id"])
                else:
                    lead = self.upsert(phone, f"{name} (ejemplo)", role=role, source="ejemplo", save=False)
                lead["source"] = "ejemplo"
                lead["value"] = float(value)
                lead["tags"] = ["ejemplo"] + tags
                lead["follow"] = (today + timedelta(days=days)).isoformat() if days is not None else ""
                self._act(lead, "sent", "Recibió el mensaje masivo")
                if note:
                    self._act(lead, "note", note)
                if reply:
                    kind, text = reply
                    self._act(lead, "reply", f"Respondió: «{text}»")
                    lead["unread"] = True
                    lead["last_reply"] = {"text": text, "kind": kind, "ts": time.time()}
            self.meta["examples_seeded"] = True
            self.save()
            return True

    def on_reply(self, contact, kind, text):
        """Registra la respuesta y marca la tarjeta como «nueva respuesta» (parpadea).

        No mueve al cliente: el usuario decide a qué etapa pasarlo. Devuelve True si era una respuesta nueva.
        """
        with self.lock:
            lead = self.upsert(contact.phone, contact.name, role="contacted", source="respuesta", save=False)
            note = f"Respondió: «{text}»"
            if any(a["kind"] == "reply" and a["text"] == note for a in lead.get("acts", [])[-10:]):
                return False  # ya se registró esta respuesta
            self._act(lead, "reply", note)
            lead["unread"] = True
            lead["last_reply"] = {"text": text, "kind": kind, "ts": time.time()}
            self.save()
            return True

    def suggested_stage(self, lead):
        """Etapa que sugiere la última respuesta: SÍ ➜ Interesado, BAJA ➜ Perdido."""
        kind = (lead.get("last_reply") or {}).get("kind")
        role = {"si": "interested", "baja": "lost"}.get(kind)
        st = self.stage_by_role(role) if role else None
        return st if st and st["id"] != lead["stage"] else None

    def mark_read(self, phone):
        with self.lock:
            lead = self.leads.get(phone)
            if lead and lead.get("unread"):
                lead["unread"] = False
                self.save()

    def unread_count(self):
        return sum(1 for l in self.leads.values() if l.get("unread"))

    def due_count(self):
        return sum(1 for l in self.leads.values() if follow_state(l.get("follow")) in ("overdue", "today"))

    def export(self, path, cur):
        import openpyxl
        from openpyxl.styles import Font, PatternFill
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Embudo"
        ws.append(["Etapa", "Nombre", "Teléfono", f"Valor ({cur})", "Etiquetas", "Próximo seguimiento",
                   "Última actividad", "En el embudo desde"])
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="128C7E")
        with self.lock:
            for s in self.stages:
                for l in self.leads_in(s["id"]):
                    last = l["acts"][-1]["text"] if l.get("acts") else ""
                    follow = date.fromisoformat(l["follow"]).strftime("%d/%m/%Y") if l.get("follow") else ""
                    ws.append([s["name"], l.get("name", ""), format_phone(l["phone"]), l.get("value") or 0,
                               ", ".join(l.get("tags", [])), follow, last,
                               datetime.fromtimestamp(l.get("created", 0)).strftime("%d/%m/%Y")])
                    ws.cell(row=ws.max_row, column=1).fill = PatternFill("solid", fgColor=s["color"].lstrip("#"))
        for column, w in zip("ABCDEFGH", (18, 24, 20, 12, 22, 18, 50, 18)):
            ws.column_dimensions[column].width = w
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        wb.save(path)


# =============================================================================== interfaz
def example_banner(page, app):
    """Aviso «estos son clientes de ejemplo» con el botón para quitarlos."""
    box = card(page, border_width=2, border_color=C["amber"])
    ctk.CTkLabel(box, text="👀  Estos clientes son de EJEMPLO para que veas cómo funciona: las tarjetas que parpadean "
                           "tienen respuestas nuevas, arrástralas a otra etapa o haz clic para ver su ficha. "
                           "Nunca se les envía nada.", font=F(12), justify="left", anchor="w",
                 wraplength=900).pack(side="left", fill="x", expand=True, padx=14, pady=8)

    def remove():
        n = app.crm.example_count()
        if messagebox.askyesno("Wasap Masivo", f"¿Quitar los {n} clientes de ejemplo?\nTus clientes reales no se tocan.",
                               parent=app):
            app.crm.remove_examples()
            app.crm_changed()
            app.toast("🧹 Ejemplos quitados. Ahora el embudo muestra solo tus clientes reales.")

    button(box, "🧹  Quitar ejemplos", remove, "warn", height=34, font=F(12, "bold")).pack(side="right", padx=12)
    return box


def show_banner(banner, before):
    # un CTkScrollableFrame se coloca a través de su marco interno: hay que usar ese como referencia
    before = getattr(before, "_parent_frame", before)
    if banner.master.app.crm.example_count():
        banner.pack(fill="x", padx=28, pady=(0, 8), before=before)
    else:
        banner.pack_forget()


# ------------------------------------------------------------------------------ embudo
class CRMPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.store = app.crm
        self._drag = None
        self.cols = {}
        self.lists = []
        self._col_h = 420
        self._col_w = 220
        page_header(self, "Embudo de ventas (CRM)",
                    "Arrastra a cada cliente a la etapa donde está. Haz clic en una tarjeta para ver su ficha, "
                    "notas y seguimientos.")
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=28, pady=(0, 8))
        button(bar, "➕  Nuevo cliente", self.new_lead, height=38).pack(side="left", padx=(0, 6))
        button(bar, "➕  Nueva etapa", self.new_stage, "ghost", height=38).pack(side="left", padx=6)
        self.search = ctk.CTkEntry(bar, placeholder_text="🔍  Buscar cliente, número o etiqueta…", width=260,
                                   height=38, font=F(12), fg_color=C["card"], border_color=C["card2"])
        self.search.pack(side="left", padx=(12, 6))
        self.search.bind("<KeyRelease>", lambda e: self._schedule())
        self.filter = ctk.CTkSegmentedButton(bar, values=["Todos", "🔔 Seguimientos pendientes"], font=F(12),
                                             selected_color=C["teal"], selected_hover_color=C["teal_h"],
                                             unselected_color=C["card2"], unselected_hover_color=C["hover"],
                                             text_color=C["text"], command=lambda v: self.refresh())
        self.filter.set("Todos")
        self.filter.pack(side="left", padx=6)
        button(bar, "📥 Exportar", self.export, "flat", height=38, font=F(12)).pack(side="right")

        self.stats = ctk.CTkLabel(self, text="", font=F(13), text_color=C["muted"], anchor="w")
        self.stats.pack(fill="x", padx=30, pady=(0, 6))
        self.banner = example_banner(self, app)

        self.board = ctk.CTkScrollableFrame(self, orientation="horizontal", fg_color="transparent",
                                            scrollbar_button_color=C["card2"])
        self.board.pack(fill="both", expand=True, padx=22, pady=(0, 16))
        self.board._parent_canvas.bind("<Configure>", self._on_resize, add="+")
        self._job = None
        self._blinking = []
        self._blink_on = False
        self.after(600, self._blink)

    def _blink(self):
        """Hace parpadear el borde de las tarjetas con respuestas nuevas."""
        self._blink_on = not self._blink_on
        if self._blinking and self.app.current_page == "crm":
            color = C["green"] if self._blink_on else C["amber"]
            for f in self._blinking:
                try:
                    f.configure(border_width=3, border_color=color)
                except tk.TclError:
                    pass
        self.after(550, self._blink)

    # ------------------------------------------------------------------ dibujo
    def _schedule(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(250, self.refresh)

    def _fit_width(self, board_px):
        """Ancho de columna para que entren todas las etapas en pantalla (con un mínimo legible)."""
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        n = max(1, len(self.store.stages))
        avail = board_px / scale - 12
        return int(max(160, min(260, avail / n - 50)))  # 50 = márgenes, borde y barra de cada columna

    def _on_resize(self, event):
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        h = max(220, int(event.height / scale) - 110)
        w = self._fit_width(event.width)
        if abs(h - self._col_h) > 8 or abs(w - self._col_w) > 6:
            self._col_h, self._col_w = h, w
            for lst in self.lists:
                try:
                    lst.configure(height=h, width=w)
                except tk.TclError:
                    pass

    def _matches(self, lead, q, only_follow):
        if only_follow and follow_state(lead.get("follow")) not in ("overdue", "today"):
            return False
        if not q:
            return True
        qd = "".join(ch for ch in q if ch.isdigit())
        hay = f"{lead.get('name', '')} {' '.join(lead.get('tags', []))}".lower()
        return q in hay or bool(qd and qd in lead["phone"])

    def refresh(self):
        self._job = None
        for w in self.board.winfo_children():
            w.destroy()
        self.cols, self.lists, self._blinking = {}, [], []
        show_banner(self.banner, self.board)
        board_px = self.board._parent_canvas.winfo_width()
        if board_px > 50:
            self._col_w = self._fit_width(board_px)
        q = self.search.get().strip().lower()
        only_follow = self.filter.get().startswith("🔔")
        cur = self.app.currency()
        total_value = won_value = due = shown = 0
        won = self.store.stage_by_role("won")
        for s in self.store.stages:
            leads = [l for l in self.store.leads_in(s["id"]) if self._matches(l, q, only_follow)]
            self._column(s, leads, cur)
            shown += len(leads)
        for l in self.store.leads.values():
            v = l.get("value") or 0
            if won and l["stage"] == won["id"]:
                won_value += v
            elif l["stage"] != (self.store.stage_by_role("lost") or {}).get("id"):
                total_value += v
            due += follow_state(l.get("follow")) in ("overdue", "today")
        add = ctk.CTkButton(self.board, text="➕\nNueva etapa", width=120, height=120, corner_radius=14,
                            fg_color=C["side"], hover_color=C["card2"], border_width=2, border_color=C["card2"],
                            text_color=C["muted"], font=F(13, "bold"), command=self.new_stage)
        add.pack(side="left", padx=6, anchor="n")
        n = len(self.store.leads)
        text = f"👥 {n} cliente{'s' if n != 1 else ''}     💰 {money(total_value, cur) or cur + ' 0'} en proceso" \
               f"     ✅ {money(won_value, cur) or cur + ' 0'} ganados"
        if due:
            text += f"     🔔 {due} seguimiento{'s' if due != 1 else ''} para hoy o atrasado{'s' if due != 1 else ''}"
        if q or only_follow:
            text += f"     ·  mostrando {shown}"
        unread = self.store.unread_count()
        if unread:
            text = f"💬 {unread} respuesta{'s' if unread != 1 else ''} nueva{'s' if unread != 1 else ''} (tarjetas " \
                   f"que parpadean)     " + text
        self.stats.configure(text=text, text_color=C["amber"] if due or unread else C["muted"])
        self.app.update_steps()

    def _column(self, s, leads, cur):
        column = ctk.CTkFrame(self.board, fg_color=C["side"], corner_radius=14, border_width=2, width=10,
                           border_color=C["side"])
        column.pack(side="left", padx=6, fill="y", anchor="n")
        column._crm_stage = s["id"]
        self.cols[s["id"]] = column
        ctk.CTkFrame(column, fg_color=s["color"], height=5, width=10, corner_radius=3).pack(fill="x", padx=12, pady=(10, 0))
        head = ctk.CTkFrame(column, fg_color="transparent", width=10, height=10)
        head.pack(fill="x", padx=12, pady=(8, 0))
        ctk.CTkLabel(head, text=s["name"][:22], font=F(14, "bold"), anchor="w").pack(side="left")
        ctk.CTkLabel(head, text=str(len(leads)), font=F(11, "bold"), fg_color=C["card2"], corner_radius=9,
                     width=26, height=20).pack(side="left", padx=6)
        more = ctk.CTkButton(head, text="•••", width=34, height=26, fg_color=C["card"], hover_color=C["hover"],
                             text_color=C["text"], font=F(11, "bold"))
        more.configure(command=lambda b=more, st=s: self._stage_menu(b, st))
        more.pack(side="right")
        total = sum(l.get("value") or 0 for l in leads)
        ctk.CTkLabel(column, text=money(total, cur) or " ", font=F(12), text_color=C["muted"], anchor="w").pack(
            fill="x", padx=14)
        lst = ctk.CTkScrollableFrame(column, fg_color="transparent", width=self._col_w, height=self._col_h,
                                     scrollbar_button_color=C["card2"])
        lst.pack(fill="both", expand=True, padx=4, pady=(4, 10))
        self.lists.append(lst)
        if not leads:
            ctk.CTkLabel(lst, text="Arrastra clientes aquí", font=F(12), text_color=C["faint"]).pack(pady=30)
        for lead in leads[:MAX_CARDS]:
            self._card(lst, lead, s, cur)
        if len(leads) > MAX_CARDS:
            ctk.CTkLabel(lst, text=f"… y {len(leads) - MAX_CARDS} más (usa el buscador)", font=F(11),
                         text_color=C["muted"]).pack(pady=8)

    def _card(self, parent, lead, s, cur):
        f = ctk.CTkFrame(parent, fg_color=C["card"], corner_radius=10, border_width=1, border_color=C["card2"], width=10,
                         cursor="hand2")
        f.pack(fill="x", pady=4, padx=2)
        row = ctk.CTkFrame(f, fg_color="transparent", width=10, height=10)
        row.pack(fill="x", padx=10, pady=(8, 0))
        ctk.CTkLabel(row, text=lead.get("name") or "Sin nombre", font=F(13, "bold"), anchor="w",
                     cursor="hand2").pack(side="left")
        if lead.get("value"):
            ctk.CTkLabel(row, text=money(lead["value"], cur), font=F(12, "bold"), text_color=C["green"],
                         cursor="hand2").pack(side="right")
        ctk.CTkLabel(f, text=format_phone(lead["phone"]), font=F(11), text_color=C["muted"], anchor="w",
                     cursor="hand2").pack(fill="x", padx=10)
        if lead.get("unread"):  # respuesta nueva: se muestra destacada y la tarjeta parpadea
            rep = lead.get("last_reply") or {}
            icon, color = {"si": ("✅ Dijo SÍ", C["green"]), "baja": ("🚫 Pidió BAJA", C["red"])}.get(
                rep.get("kind"), ("💬 Nueva respuesta", C["blue"]))
            text = rep.get("text", "")
            box = ctk.CTkFrame(f, fg_color=C["card2"], corner_radius=8, width=10, height=10)
            box.pack(fill="x", padx=8, pady=(4, 0))
            ctk.CTkLabel(box, text=icon, font=F(11, "bold"), text_color=color, anchor="w", cursor="hand2").pack(
                fill="x", padx=8, pady=(4, 0))
            ctk.CTkLabel(box, text=f"«{text[:60]}{'…' if len(text) > 60 else ''}»", font=F(11), text_color=C["text"],
                         anchor="w", justify="left", wraplength=self._col_w - 40, cursor="hand2").pack(
                fill="x", padx=8, pady=(0, 5))
            self._blinking.append(f)
        elif lead.get("acts"):
            a = lead["acts"][-1]
            txt = f"{ACT_ICONS.get(a['kind'], '•')} {a['text']}"
            ctk.CTkLabel(f, text=txt[:70] + ("…" if len(txt) > 70 else ""), font=F(11), text_color=C["sub"],
                         anchor="w", justify="left", wraplength=self._col_w - 30, cursor="hand2").pack(
                fill="x", padx=10, pady=(2, 0))
        foot = ctk.CTkFrame(f, fg_color="transparent", width=10, height=10)
        foot.pack(fill="x", padx=10, pady=(4, 8))
        st = follow_state(lead.get("follow"))
        if st:
            label, color = {"overdue": (f"⏰ Atrasado {nice_date(lead['follow'])}", C["red"]),
                            "today": ("🔔 Seguimiento hoy", C["amber"]),
                            "soon": (f"📅 {nice_date(lead['follow'])}", C["muted"])}[st]
            ctk.CTkLabel(foot, text=label, font=F(11, "bold"), text_color=color, cursor="hand2").pack(side="left")
        elif lead.get("tags"):
            ctk.CTkLabel(foot, text="🏷 " + ", ".join(lead["tags"])[:30], font=F(11), text_color=C["blue"],
                         cursor="hand2").pack(side="left")
        days = int((time.time() - lead.get("stage_ts", time.time())) // 86400)
        ctk.CTkLabel(foot, text="hoy" if days == 0 else f"{days} d", font=F(10), text_color=C["faint"],
                     cursor="hand2").pack(side="right")
        self._bind_drag(f, lead["phone"])

    # ------------------------------------------------------------------ arrastrar y soltar
    def _bind_drag(self, w, phone):
        w.bind("<ButtonPress-1>", lambda e: self._press(e, phone))
        w.bind("<B1-Motion>", self._motion)
        w.bind("<ButtonRelease-1>", self._release)
        w.bind("<Button-3>", lambda e: self._card_menu(e, phone))
        for child in w.winfo_children():
            self._bind_drag(child, phone)

    def _press(self, e, phone):
        self._drag = {"phone": phone, "x": e.x_root, "y": e.y_root, "ghost": None, "target": None}

    def _stage_at(self, x, y):
        w = self.winfo_containing(x, y)
        while w is not None:
            if hasattr(w, "_crm_stage"):
                return w._crm_stage
            w = getattr(w, "master", None)
        return None

    def _highlight(self, sid):
        for k, column in self.cols.items():
            column.configure(border_color=C["green"] if k == sid else C["side"])

    def _motion(self, e):
        d = self._drag
        if not d:
            return
        if d["ghost"] is None:
            if abs(e.x_root - d["x"]) + abs(e.y_root - d["y"]) < 8:
                return
            lead = self.store.get(d["phone"])
            g = tk.Toplevel(self)
            g.overrideredirect(True)
            g.attributes("-topmost", True)
            try:
                g.attributes("-alpha", 0.92)
            except tk.TclError:
                pass
            tk.Label(g, text=f"✋ {lead.get('name') or 'Sin nombre'}\n{format_phone(lead['phone'])}",
                     bg=col("teal"), fg="white", font=("Segoe UI", 11, "bold"), padx=14, pady=8,
                     justify="left").pack()
            d["ghost"] = g
        d["ghost"].geometry(f"+{e.x_root + 14}+{e.y_root + 10}")
        target = self._stage_at(e.x_root, e.y_root)
        if target != d["target"]:
            d["target"] = target
            self._highlight(target)
        # desplazamiento automático al acercarse a los bordes del tablero
        bx, bw = self.board.winfo_rootx(), self.board.winfo_width()
        if e.x_root < bx + 60:
            self.board._parent_canvas.xview_scroll(-1, "units")
        elif e.x_root > bx + bw - 60:
            self.board._parent_canvas.xview_scroll(1, "units")

    def _release(self, e):
        d, self._drag = self._drag, None
        if not d:
            return
        if d["ghost"] is None:  # fue un clic: abrir la ficha
            LeadDialog(self.app, self.store.get(d["phone"]))
            return
        d["ghost"].destroy()
        self._highlight(None)
        target = self._stage_at(e.x_root, e.y_root)
        if target and self.store.move(d["phone"], target, "arrastrado"):
            lead = self.store.get(d["phone"])
            self.refresh()
            self.app.toast(f"➡️ {lead.get('name') or format_phone(lead['phone'])} pasó a «{self.store.stage_name(target)}»",
                           "info", 2500)

    # ------------------------------------------------------------------ menús
    def _menu(self):
        return menu(self)

    def _card_menu(self, e, phone):
        self._drag = None
        m = self._menu()
        m.add_command(label="📇  Abrir ficha", command=lambda: LeadDialog(self.app, self.store.get(phone)))
        m.add_command(label="💬  Abrir chat en WhatsApp", command=lambda: self.app.open_chat(phone))
        mv = self._menu()
        lead = self.store.get(phone)
        for s in self.store.stages:
            mv.add_command(label=("● " if s["id"] == lead["stage"] else "   ") + s["name"],
                           command=lambda sid=s["id"]: (self.store.move(phone, sid, "menú"), self.refresh()))
        m.add_cascade(label="➡️  Mover a", menu=mv)
        m.add_separator()
        m.add_command(label="🗑  Quitar del embudo", command=lambda: self._delete(phone))
        m.tk_popup(e.x_root, e.y_root)

    def _stage_menu(self, btn, s):
        m = self._menu()
        m.add_command(label="✏️  Renombrar / color", command=lambda: StageDialog(self.app, s, self.refresh))
        m.add_command(label="⬅  Mover a la izquierda", command=lambda: (self.store.move_stage(s["id"], -1), self.refresh()))
        m.add_command(label="➡  Mover a la derecha", command=lambda: (self.store.move_stage(s["id"], 1), self.refresh()))
        m.add_separator()
        m.add_command(label="📤  Enviar mensaje masivo a esta etapa", command=lambda: self.app.send_to_stage(s["id"]))
        m.add_separator()
        m.add_command(label="🗑  Eliminar etapa", command=lambda: self._delete_stage(s))
        m.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())

    def _delete(self, phone):
        lead = self.store.get(phone)
        if messagebox.askyesno("Wasap Masivo", f"¿Quitar a {lead.get('name') or format_phone(phone)} del embudo?\n"
                                               "Se borran sus notas y su historial.", parent=self.app):
            self.store.delete(phone)
            self.refresh()

    def _delete_stage(self, s):
        if len(self.store.stages) <= 1:
            ProblemDialog(self.app, "No se puede eliminar", "El embudo necesita al menos una etapa.",
                          "Crea otra etapa primero con «➕ Nueva etapa» y después elimina esta.")
            return
        n = len(self.store.leads_in(s["id"]))
        other = next(st for st in self.store.stages if st["id"] != s["id"])
        msg = f"¿Eliminar la etapa «{s['name']}»?"
        if n:
            msg += f"\n\nSus {n} cliente{'s' if n != 1 else ''} pasarán a «{other['name']}»."
        if messagebox.askyesno("Wasap Masivo", msg, parent=self.app):
            self.store.delete_stage(s["id"])
            self.refresh()

    # ------------------------------------------------------------------ acciones
    def new_lead(self):
        LeadDialog(self.app, None)

    def new_stage(self):
        StageDialog(self.app, None, self.refresh)

    def export(self):
        if not self.store.leads:
            self.app.toast("El embudo todavía no tiene clientes.", "info")
            return
        path = filedialog.asksaveasfilename(parent=self.app, title="Exportar embudo", defaultextension=".xlsx",
                                            initialfile=f"embudo_{datetime.now():%Y-%m-%d}.xlsx",
                                            filetypes=[("Excel", "*.xlsx")])
        if not path:
            return
        try:
            self.store.export(path, self.app.currency())
        except PermissionError:
            ProblemDialog(self.app, "No se pudo guardar", "El archivo está abierto en Excel.",
                          "Cierra el archivo y vuelve a intentar, o guárdalo con otro nombre.")
            return
        if messagebox.askyesno("Wasap Masivo", "Embudo exportado. ¿Abrirlo ahora?", parent=self.app):
            os.startfile(path)


class FollowPage(ctk.CTkFrame):
    """Pestaña «Seguimientos»: a quién contactar y cuándo, ordenado por urgencia."""

    GROUPS = (("overdue", "⏰  Atrasados", "red"), ("today", "🔔  Para hoy", "amber"), ("tomorrow", "📅  Mañana", "blue"),
              ("week", "🗓  Esta semana", "text"), ("later", "⏳  Más adelante", "muted"))

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.store = app.crm
        page_header(self, "Seguimientos", "A quién tienes que escribir y cuándo. Marca «✅ Hecho» cuando lo atiendas "
                                          "o pospónlo. Las fechas se ponen en la ficha de cada cliente.")
        self.summary = ctk.CTkLabel(self, text="", font=F(13), anchor="w")
        self.summary.pack(fill="x", padx=30, pady=(0, 6))
        self.banner = example_banner(self, app)
        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent", scrollbar_button_color=C["card2"])
        self.body.pack(fill="both", expand=True, padx=22, pady=(0, 16))

    @staticmethod
    def _group(iso):
        try:
            d = date.fromisoformat(iso)
        except (TypeError, ValueError):
            return None
        delta = (d - date.today()).days
        if delta < 0:
            return "overdue"
        if delta == 0:
            return "today"
        if delta == 1:
            return "tomorrow"
        if delta <= 7:
            return "week"
        return "later"

    def refresh(self):
        show_banner(self.banner, self.body)
        for w in self.body.winfo_children():
            w.destroy()
        unread = sorted((l for l in self.store.leads.values() if l.get("unread")),
                        key=lambda l: (l.get("last_reply") or {}).get("ts", 0), reverse=True)
        groups = {}
        for lead in self.store.leads.values():
            g = self._group(lead.get("follow"))
            if g:
                groups.setdefault(g, []).append(lead)
        due = len(groups.get("overdue", [])) + len(groups.get("today", []))
        parts = []
        if unread:
            parts.append(f"💬 {len(unread)} respuesta{'s' if len(unread) != 1 else ''} sin ver")
        parts.append(f"🔔 {due} para hoy o atrasado{'s' if due != 1 else ''}" if due else "✅ Nada atrasado")
        parts.append(f"📅 {sum(len(v) for v in groups.values())} seguimientos programados")
        self.summary.configure(text="     ".join(parts), text_color=C["amber"] if due or unread else C["muted"])

        if unread:
            self._section("💬  Respuestas nuevas (sin ver)", "green", unread, reply=True)
        for key, title, color in self.GROUPS:
            items = sorted(groups.get(key, []), key=lambda l: l["follow"])
            if items:
                self._section(title, color, items)
        if not unread and not groups:
            box = card(self.body)
            box.pack(fill="x", pady=40, padx=80)
            ctk.CTkLabel(box, text="🎉", font=F(44)).pack(pady=(20, 0))
            ctk.CTkLabel(box, text="No tienes seguimientos pendientes", font=F(18, "bold")).pack()
            ctk.CTkLabel(box, text="Para programar uno: «Embudo (CRM)» › clic en la tarjeta del cliente › "
                                   "«Seguimiento» › Hoy, Mañana, 3 días o 1 semana.", font=F(13),
                         text_color=C["muted"], wraplength=560).pack(pady=(4, 22), padx=20)

    def _section(self, title, color, leads, reply=False):
        ctk.CTkLabel(self.body, text=f"{title}  ({len(leads)})", font=F(15, "bold"), text_color=C[color],
                     anchor="w").pack(fill="x", padx=8, pady=(14, 4))
        for lead in leads[:300]:
            self._row(lead, reply)

    def _row(self, lead, reply):
        cur = self.app.currency()
        r = card(self.body, corner_radius=12)
        r.pack(fill="x", padx=6, pady=3)
        st = self.store.stage(lead["stage"]) or {"name": "—", "color": "#7C8A93"}
        ctk.CTkFrame(r, fg_color=st["color"], width=5, height=10, corner_radius=3).pack(side="left", fill="y", padx=(8, 0), pady=8)
        info = ctk.CTkFrame(r, fg_color="transparent", width=10, height=10)
        info.pack(side="left", fill="x", expand=True, padx=12, pady=8)
        top = ctk.CTkFrame(info, fg_color="transparent", width=10, height=10)
        top.pack(fill="x")
        name = ctk.CTkLabel(top, text=lead.get("name") or "Sin nombre", font=F(14, "bold"), cursor="hand2")
        name.pack(side="left")
        name.bind("<Button-1>", lambda e: LeadDialog(self.app, lead))
        ctk.CTkLabel(top, text=f"  {format_phone(lead['phone'])}", font=F(12), text_color=C["muted"]).pack(side="left")
        ctk.CTkLabel(top, text=st["name"], font=F(11, "bold"), text_color="#111B21", fg_color=st["color"],
                     corner_radius=8, height=20).pack(side="left", padx=10)
        if lead.get("value"):
            ctk.CTkLabel(top, text=money(lead["value"], cur), font=F(12, "bold"), text_color=C["green"]).pack(side="left")
        if reply:
            rep = lead.get("last_reply") or {}
            detail = f"💬 «{rep.get('text', '')}»"
        else:
            st_f = follow_state(lead.get("follow"))
            when = {"overdue": f"Era para el {date.fromisoformat(lead['follow']).strftime('%d/%m')}",
                    "today": "Hoy"}.get(st_f, weekday_date(lead["follow"]))
            notes = [a["text"] for a in lead.get("acts", []) if a["kind"] == "note"]
            detail = f"📅 {when}" + (f"   ·   📝 {notes[-1][:80]}" if notes else "")
        ctk.CTkLabel(info, text=detail, font=F(12), text_color=C["sub"], anchor="w", justify="left",
                     wraplength=700).pack(fill="x")

        acts = ctk.CTkFrame(r, fg_color="transparent", width=10, height=10)
        acts.pack(side="right", padx=10)
        if reply:
            button(acts, "📇 Ver y mover", lambda: LeadDialog(self.app, lead), height=32, font=F(12, "bold")).pack(
                side="left", padx=2)
        else:
            button(acts, "✅ Hecho", lambda: self._done(lead), height=32, width=80, font=F(12, "bold")).pack(
                side="left", padx=2)
            button(acts, "+1 día", lambda: self._postpone(lead, 1), "ghost", height=32, width=64,
                   font=F(12)).pack(side="left", padx=2)
            button(acts, "+1 sem", lambda: self._postpone(lead, 7), "ghost", height=32, width=64,
                   font=F(12)).pack(side="left", padx=2)
            button(acts, "📇", lambda: LeadDialog(self.app, lead), "ghost", height=32, width=40).pack(side="left", padx=2)
        button(acts, "💬", lambda: self.app.open_chat(lead["phone"]), "ghost", height=32, width=40).pack(
            side="left", padx=2)

    def _done(self, lead):
        self.store.update(lead["phone"], follow="")
        self.store.add_note(lead["phone"], "Seguimiento realizado ✅")
        self._changed(f"✅ Seguimiento de {lead.get('name') or format_phone(lead['phone'])} marcado como hecho. "
                      "Si hay que volver a escribirle, ponle una nueva fecha en su ficha.")

    def _postpone(self, lead, days):
        base = max(date.today(), date.fromisoformat(lead["follow"])) if lead.get("follow") else date.today()
        new = base + timedelta(days=days)
        self.store.update(lead["phone"], follow=new.isoformat())
        self.store.add_note(lead["phone"], f"Seguimiento pospuesto al {new.strftime('%d/%m')}")
        self._changed(f"📅 Pospuesto al {new.strftime('%d/%m')}")

    def _changed(self, msg):
        self.refresh()
        self.app.update_steps()
        self.app.toast(msg, "ok", 4000)


class StageDialog(Dialog):
    """Crear o editar una etapa: nombre y color."""

    def __init__(self, app, stage, on_done):
        super().__init__(app, "Editar etapa" if stage else "Nueva etapa", 460, 330)
        self.store, self.stage_obj, self.on_done = app.crm, stage, on_done
        self.color = stage["color"] if stage else PALETTE[len(app.crm.stages) % len(PALETTE)]
        ctk.CTkLabel(self, text="✏️  Editar etapa" if stage else "➕  Nueva etapa", font=F(19, "bold")).pack(
            anchor="w", padx=24, pady=(20, 12))
        ctk.CTkLabel(self, text="Nombre de la etapa", font=F(12), text_color=C["muted"]).pack(anchor="w", padx=24)
        self.name = ctk.CTkEntry(self, height=42, font=F(15), fg_color=C["card"], border_color=C["card2"],
                                 placeholder_text="Ej.: Cotización enviada")
        self.name.pack(fill="x", padx=24, pady=(2, 14))
        if stage:
            self.name.insert(0, stage["name"])
        ctk.CTkLabel(self, text="Color", font=F(12), text_color=C["muted"]).pack(anchor="w", padx=24)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=24, pady=(4, 0))
        self.swatches = {}
        for column in PALETTE:
            b = ctk.CTkButton(row, text="", width=34, height=34, corner_radius=17, fg_color=column, hover_color=column,
                              border_width=3, border_color=C["side"], command=lambda c=column: self.pick(c))
            b.pack(side="left", padx=3)
            self.swatches[column] = b
        self.pick(self.color)
        button(self, "Guardar", self.save, height=44).pack(side="bottom", fill="x", padx=24, pady=18)
        self.name.bind("<Return>", lambda e: self.save())
        self.bind("<Escape>", lambda e: self.destroy())
        self.after(300, self.name.focus_set)

    def pick(self, color):
        self.color = color
        for c, b in self.swatches.items():
            b.configure(border_color="white" if c == color else C["side"])

    def save(self):
        name = self.name.get().strip()
        if not name:
            self.name.configure(border_color=C["red"])
            self.name.focus_set()
            return
        if self.stage_obj:
            self.store.update_stage(self.stage_obj["id"], name, self.color)
        else:
            self.store.add_stage(name, self.color)
        self.destroy()
        self.on_done()


class LeadDialog(Dialog):
    """Ficha del cliente: etapa, valor, etiquetas, seguimiento, notas e historial."""

    def __init__(self, app, lead):
        super().__init__(app, "Ficha del cliente" if lead else "Nuevo cliente", 680, 720)
        self.store = app.crm
        self.lead = lead
        self.follow = lead.get("follow", "") if lead else ""
        cur = app.currency()

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=24, pady=(18, 8))
        initial = ((lead or {}).get("name") or "?")[:1].upper()
        ctk.CTkLabel(head, text=initial, width=52, height=52, corner_radius=26, fg_color=C["bubble"],
                     font=F(22, "bold")).pack(side="left", padx=(0, 12))
        info = ctk.CTkFrame(head, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)
        self.name = ctk.CTkEntry(info, height=38, font=F(17, "bold"), fg_color=C["card"], border_color=C["card2"],
                                 placeholder_text="Nombre del cliente")
        self.name.pack(fill="x")
        if lead:
            self.name.insert(0, lead.get("name", ""))
            ctk.CTkLabel(info, text=format_phone(lead["phone"]), font=F(13), text_color=C["muted"], anchor="w").pack(
                fill="x", pady=(2, 0))
            self.phone = None
        else:
            self.phone = ctk.CTkEntry(info, height=36, font=F(14), fg_color=C["card"], border_color=C["card2"],
                                      placeholder_text="Número de WhatsApp (ej.: 987654321)")
            self.phone.pack(fill="x", pady=(6, 0))

        if lead and lead.get("unread"):  # respuesta nueva: se muestra y se sugiere la etapa, pero decide el usuario
            rep = lead.get("last_reply") or {}
            banner = card(self, border_width=2, border_color=C["green"])
            banner.pack(fill="x", padx=24, pady=(4, 4))
            label = {"si": "✅ Dijo SÍ", "baja": "🚫 Pidió BAJA"}.get(rep.get("kind"), "💬 Nueva respuesta")
            ctk.CTkLabel(banner, text=f"{label}:  «{rep.get('text', '')}»", font=F(13, "bold"), anchor="w",
                         justify="left", wraplength=600).pack(fill="x", padx=14, pady=(10, 2))
            sug = self.store.suggested_stage(lead)
            row = ctk.CTkFrame(banner, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=(0, 10))
            ctk.CTkLabel(row, text="¿A qué etapa lo mueves? Elige abajo en «Etapa» o:", font=F(12),
                         text_color=C["muted"]).pack(side="left")
            if sug:
                button(row, f"➡️ Mover a «{sug['name']}»", lambda s=sug: self._quick_move(s), height=30,
                       font=F(12, "bold")).pack(side="left", padx=8)
            self.store.mark_read(lead["phone"])
            app.after(100, app.crm_changed)

        grid = card(self)
        grid.pack(fill="x", padx=24, pady=(6, 8))
        grid.grid_columnconfigure((1, 3), weight=1)
        ctk.CTkLabel(grid, text="Etapa", font=F(12), text_color=C["muted"]).grid(row=0, column=0, padx=(14, 6),
                                                                               pady=(12, 4), sticky="w")
        names = [s["name"] for s in self.store.stages]
        self.stage = ctk.CTkComboBox(grid, values=names, state="readonly", font=F(13), dropdown_font=F(13),
                                     button_color=C["teal"], border_color=C["card2"], fg_color=C["side"])
        current = self.store.stage(lead["stage"]) if lead else self.store.stages[0]
        self.stage.set(current["name"])
        self.stage.grid(row=0, column=1, sticky="ew", pady=(12, 4))
        ctk.CTkLabel(grid, text=f"Valor ({cur})", font=F(12), text_color=C["muted"]).grid(row=0, column=2,
                                                                                         padx=(14, 6), pady=(12, 4))
        self.value = ctk.CTkEntry(grid, font=F(13), fg_color=C["side"], border_color=C["card2"],
                                  placeholder_text="0")
        if lead and lead.get("value"):
            self.value.insert(0, f"{lead['value']:g}")
        self.value.grid(row=0, column=3, sticky="ew", padx=(0, 14), pady=(12, 4))
        ctk.CTkLabel(grid, text="Etiquetas", font=F(12), text_color=C["muted"]).grid(row=1, column=0, padx=(14, 6),
                                                                                   pady=4, sticky="w")
        self.tags = ctk.CTkEntry(grid, font=F(13), fg_color=C["side"], border_color=C["card2"],
                                 placeholder_text="Ej.: vip, mayorista, Lima")
        if lead and lead.get("tags"):
            self.tags.insert(0, ", ".join(lead["tags"]))
        self.tags.grid(row=1, column=1, columnspan=3, sticky="ew", padx=(0, 14), pady=4)
        ctk.CTkLabel(grid, text="Seguimiento", font=F(12), text_color=C["muted"]).grid(row=2, column=0,
                                                                                     padx=(14, 6), pady=(4, 12), sticky="w")
        frow = ctk.CTkFrame(grid, fg_color="transparent")
        frow.grid(row=2, column=1, columnspan=3, sticky="ew", padx=(0, 14), pady=(4, 12))
        self.follow_lbl = ctk.CTkLabel(frow, text="", font=F(13, "bold"), width=120, anchor="w")
        self.follow_lbl.pack(side="left")
        for label, days in (("Hoy", 0), ("Mañana", 1), ("3 días", 3), ("1 semana", 7)):
            ctk.CTkButton(frow, text=label, width=64, height=28, font=F(11), fg_color=C["card2"],
                          hover_color=C["hover"], text_color=C["text"], command=lambda d=days: self.set_follow(d)).pack(side="left", padx=2)
        ctk.CTkButton(frow, text="✕", width=30, height=28, fg_color="transparent", hover_color=C["red"], text_color=C["text"],
                      command=lambda: self.set_follow(None)).pack(side="left", padx=2)
        self._paint_follow()

        ctk.CTkLabel(self, text="📝  Agregar nota", font=F(13, "bold"), anchor="w").pack(fill="x", padx=26, pady=(6, 2))
        nrow = ctk.CTkFrame(self, fg_color="transparent")
        nrow.pack(fill="x", padx=24)
        self.note = ctk.CTkTextbox(nrow, height=60, font=F(13), fg_color=C["card"], border_width=1,
                                   border_color=C["card2"], wrap="word")
        self.note.pack(side="left", fill="x", expand=True)
        button(nrow, "Agregar", self.add_note, "ghost", width=90, height=60, font=F(12)).pack(side="left", padx=(6, 0))

        ctk.CTkLabel(self, text="🕑  Historial", font=F(13, "bold"), anchor="w").pack(fill="x", padx=26, pady=(10, 2))
        self.hist = ctk.CTkTextbox(self, font=F(12), fg_color=C["card"], wrap="word", height=150)
        self.hist.pack(fill="both", expand=True, padx=24)
        self.hist.tag_config("date", foreground=col("muted"))
        self._paint_history()

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=24, pady=14)
        button(foot, "💾  Guardar", self.save, height=42).pack(side="right")
        if lead:
            button(foot, "💬 Abrir chat", lambda: app.open_chat(lead["phone"]), "ghost", height=42,
                   font=F(12)).pack(side="left")
            button(foot, "📤 Enviar mensaje", lambda: QuickSendDialog(app, lead), "ghost", height=42,
                   font=F(12)).pack(side="left", padx=6)
            button(foot, "🗑", self.delete, "flat", width=44, height=42).pack(side="left")
        self.bind("<Escape>", lambda e: self.destroy())

    def set_follow(self, days):
        self.follow = "" if days is None else (date.today() + timedelta(days=days)).isoformat()
        self._paint_follow()

    def _paint_follow(self):
        st = follow_state(self.follow)
        if not st:
            self.follow_lbl.configure(text="Sin fecha", text_color=C["muted"])
        else:
            color = {"overdue": C["red"], "today": C["amber"], "soon": C["green"]}[st]
            self.follow_lbl.configure(text=f"📅 {nice_date(self.follow)}", text_color=color)

    def _paint_history(self):
        self.hist.configure(state="normal")
        self.hist.delete("1.0", "end")
        acts = list(reversed((self.lead or {}).get("acts", [])))
        if not acts:
            self.hist.insert("end", "Todavía no hay actividad.", "date")
        for a in acts:
            when = datetime.fromtimestamp(a["ts"]).strftime("%d/%m/%Y %H:%M")
            self.hist.insert("end", f"{when}   ", "date")
            self.hist.insert("end", f"{ACT_ICONS.get(a['kind'], '•')} {a['text']}\n")
        self.hist.configure(state="disabled")

    def _resolve_phone(self):
        if self.lead:
            return self.lead["phone"]
        raw = self.phone.get().strip()
        cc = self.app._country_code()
        p = normalize_phone(raw, cc)
        if not p:
            hint = "con el código de país (ej.: +51 987654321)" if not cc and not has_country_code(raw) else \
                "completo y sin letras"
            ProblemDialog(self.app, "Número no válido", f"«{raw or '(vacío)'}» no parece un número de WhatsApp.",
                          f"Escríbelo {hint}.")
            return None
        return p

    def add_note(self):
        text = self.note.get("1.0", "end-1c").strip()
        if not text:
            return
        if not self.lead:
            if not self.save(close=False):
                return
        self.store.add_note(self.lead["phone"], text)
        self.note.delete("1.0", "end")
        self._paint_history()
        self.app.crm_changed()

    def _quick_move(self, stage):
        self.stage.set(stage["name"])
        self.save()

    def save(self, close=True):
        value = parse_money(self.value.get())
        if value is None:
            self.value.configure(border_color=C["red"])
            ProblemDialog(self.app, "Valor no válido", f"«{self.value.get()}» no es un monto.",
                          "Escribe solo números, por ejemplo 1500 o 99.90.")
            return False
        phone = self._resolve_phone()
        if not phone:
            return False
        sid = next((s["id"] for s in self.store.stages if s["name"] == self.stage.get()), self.store.stages[0]["id"])
        tags = [t.strip() for t in self.tags.get().split(",") if t.strip()]
        name = self.name.get().strip()
        if not self.lead:
            if self.store.get(phone):
                self.lead = self.store.get(phone)
                self.app.toast("Ese número ya estaba en el embudo: se actualizó su ficha.", "info")
            else:
                self.lead = self.store.upsert(phone, name, source="agregado a mano")
        self.store.update(phone, name=name, value=value, tags=tags, follow=self.follow, stage=sid)
        self.app.crm_changed()
        if close:
            self.destroy()
            self.app.toast("💾 Ficha guardada", "ok", 2000)
        return True

    def delete(self):
        if messagebox.askyesno("Wasap Masivo", "¿Quitar este cliente del embudo? Se borran sus notas.", parent=self):
            self.store.delete(self.lead["phone"])
            self.destroy()
            self.app.crm_changed()


class QuickSendDialog(Dialog):
    """Escribirle a un solo cliente desde su ficha."""

    def __init__(self, app, lead):
        super().__init__(app, "Enviar mensaje", 520, 360)
        self.lead = lead
        ctk.CTkLabel(self, text=f"📤  Mensaje para {lead.get('name') or format_phone(lead['phone'])}",
                     font=F(17, "bold"), anchor="w").pack(fill="x", padx=24, pady=(18, 8))
        self.box = ctk.CTkTextbox(self, font=F(14), fg_color=C["card"], border_width=1, border_color=C["card2"],
                                  wrap="word")
        self.box.pack(fill="both", expand=True, padx=24)
        name = (lead.get("name") or "").split()
        self.box.insert("1.0", f"Hola {name[0]}, " if name else "Hola, ")
        self.btn = button(self, "Enviar por WhatsApp", self.send, height=44)
        self.btn.pack(fill="x", padx=24, pady=16)
        self.after(300, lambda: (self.box.focus_set(), self.box.mark_set("insert", "end")))

    def send(self):
        text = self.box.get("1.0", "end-1c").strip()
        if not text:
            return
        if self.app.send_one(self.lead["phone"], text):
            self.destroy()
