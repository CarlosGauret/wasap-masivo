"""Importación y normalización de contactos (Excel, CSV, TXT o texto pegado)."""
import csv
import io
import os
import re
from dataclasses import dataclass, field, asdict

PHONE_HEADERS = ("telefono", "teléfono", "celular", "cel", "movil", "móvil", "numero", "número",
                 "phone", "whatsapp", "wasap", "wsp", "tel", "mobile")
NAME_HEADERS = ("nombre", "name", "cliente", "nombres", "nombre completo", "full name", "razon social")

COUNTRIES = [
    ("Argentina", "54"), ("México", "52"), ("Colombia", "57"), ("Chile", "56"), ("Perú", "51"),
    ("España", "34"), ("Venezuela", "58"), ("Ecuador", "593"), ("Uruguay", "598"), ("Paraguay", "595"),
    ("Bolivia", "591"), ("Brasil", "55"), ("Estados Unidos / Canadá", "1"), ("Rep. Dominicana", "1"),
    ("Guatemala", "502"), ("Honduras", "504"), ("El Salvador", "503"), ("Nicaragua", "505"),
    ("Costa Rica", "506"), ("Panamá", "507"), ("Cuba", "53"), ("Puerto Rico", "1"),
]
NO_COUNTRY = "Ninguno (los números ya tienen código)"

# Dígitos del número local (sin código de país) por país: (mínimo, máximo)
LOCAL_LEN = {"51": (9, 9), "54": (10, 10), "52": (10, 10), "57": (10, 10), "56": (9, 9), "34": (9, 9),
             "58": (10, 10), "593": (9, 9), "598": (8, 8), "595": (9, 9), "591": (8, 8), "55": (10, 11),
             "1": (10, 10), "502": (8, 8), "504": (8, 8), "503": (8, 8), "505": (8, 8), "506": (8, 8),
             "507": (7, 8), "53": (8, 8)}


def country_labels():
    return [NO_COUNTRY] + [f"{n} (+{c})" for n, c in COUNTRIES]


def code_from_label(label):
    m = re.search(r"\(\+(\d+)\)", label or "")
    return m.group(1) if m else ""


def country_from_phone(phone):
    """Etiqueta del país según el prefijo del número (p. ej. '51958...' -> 'Perú (+51)')."""
    for name, code in sorted(COUNTRIES, key=lambda nc: -len(nc[1])):
        if phone and phone.startswith(code):
            return f"{name} (+{code})"
    return None


def has_country_code(raw):
    """True si lo que escribió el usuario ya trae código de país (+..., 00... o número largo)."""
    s = str(raw or "").strip()
    if s.startswith("+") or s.startswith("00"):
        return True
    return len(re.sub(r"\D", "", s).lstrip("0")) > 10


def format_phone(phone):
    """'51987654321' -> '+51 987 654 321' (solo para mostrar)."""
    if not phone:
        return ""
    label = country_from_phone(phone)
    cc = code_from_label(label) if label else ""
    rest = phone[len(cc):]
    if cc == "54" and rest.startswith("9"):
        cc, rest = "54 9", rest[1:]
    if len(rest) == 10:
        grouped = f"{rest[:3]} {rest[3:6]} {rest[6:]}"
    else:
        parts = []
        while rest:
            parts.insert(0, rest[-3:])
            rest = rest[:-3]
        grouped = " ".join(parts)
    return f"+{cc} {grouped}" if cc else f"+{grouped}"


@dataclass
class Contact:
    phone: str
    name: str = ""
    fields: dict = field(default_factory=dict)
    status: str = "Pendiente"
    detail: str = ""
    raw: str = ""          # el número tal como se escribió (para recalcular si cambia el país)
    fix: str = ""          # qué hacer cuando hubo un problema con este número
    sent_ts: float = 0.0   # momento del envío (para leer solo las respuestas posteriores)

    def to_dict(self):
        return asdict(self)

    @property
    def advice(self):
        """La recomendación solo tiene sentido si el número tuvo un problema."""
        return self.fix if self.status in ("Error", "No tiene WhatsApp") else ""

    @staticmethod
    def from_dict(d):
        return Contact(phone=d.get("phone", ""), name=d.get("name", ""), fields=d.get("fields") or {},
                       status=d.get("status", "Pendiente"), detail=d.get("detail", ""), raw=d.get("raw", ""),
                       fix=d.get("fix", ""), sent_ts=d.get("sent_ts", 0.0))


# ------------------------------------------------------------------ respuestas SÍ / BAJA
REPLY_BLOCK = ("\n\n👉 Responde *SI* si quieres seguir recibiendo nuestras ofertas.\n"
               "👉 Responde *BAJA* si ya no quieres recibir más mensajes.")
_OPT_OUT = ("baja", "stop", "cancelar", "cancela", "no molestar", "no me escriban", "no me escribas", "no quiero",
            "eliminar", "eliminame", "borrame", "no gracias", "no deseo", "unsubscribe", "no mas", "ya no")
_OPT_IN = ("si", "sii", "siii", "quiero", "me interesa", "ok", "dale", "claro", "info", "informacion", "yes",
           "por supuesto", "de acuerdo", "si quiero", "si gracias", "interesado", "interesada")


def _plain(text):
    import unicodedata
    t = unicodedata.normalize("NFD", (text or "").lower())
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")   # sin tildes
    t = re.sub(r"[^a-z0-9ñ ]+", " ", t)                                # sin emojis ni signos
    return re.sub(r"\s+", " ", t).strip()


def classify_reply(texts):
    """Lee las respuestas de un contacto. Devuelve 'baja', 'si', 'otro' o None si no respondió."""
    texts = [t for t in texts if (t or "").strip()]
    if not texts:
        return None
    for t in texts:  # pedir la baja tiene prioridad: es lo que más importa respetar
        p = _plain(t)
        if p == "no" or any(p == k or p.startswith(k + " ") or f" {k} " in f" {p} " for k in _OPT_OUT):
            return "baja"
    for t in texts:
        p = _plain(t)
        if any(p == k or p.startswith(k + " ") for k in _OPT_IN):
            return "si"
    return "otro"


def normalize_phone(raw, default_cc=""):
    """Devuelve solo dígitos con código de país, o None si no parece un teléfono."""
    if raw is None:
        return None
    s = clean_pasted(str(raw)).strip()
    if re.fullmatch(r"\d+\.0", s):  # números leídos de Excel como float
        s = s[:-2]
    if re.fullmatch(r"\d+(\.\d+)?[eE]\+\d+", s):  # notación científica de Excel
        try:
            s = str(int(float(s)))
        except ValueError:
            pass
    has_intl = s.startswith("+") or s.startswith("00")
    digits = re.sub(r"\D", "", s)
    if s.startswith("00"):
        digits = digits[2:]
    if not digits:
        return None

    if not has_intl and default_cc:
        local = digits.lstrip("0")
        if len(local) <= 10:
            lo, hi = LOCAL_LEN.get(default_cc, (6, 10))
            if not lo <= len(local) <= hi:
                return None
            if default_cc == "54":
                # Argentina: celulares se escriben 54 9 + área + número (sin el 15)
                if len(local) == 10:
                    digits = "549" + local
                else:
                    digits = default_cc + local
            else:
                digits = default_cc + local
    # Argentina con código pero sin el 9 de celular
    if digits.startswith("54") and not digits.startswith("549") and len(digits) == 12:
        digits = "549" + digits[2:]

    if not 8 <= len(digits) <= 15:
        return None
    return digits


def _looks_like_phone(value):
    d = re.sub(r"\D", "", str(value or ""))
    return 7 <= len(d) <= 16


def _rows_to_contacts(rows, default_cc):
    """rows: lista de listas (primera fila puede ser encabezado)."""
    rows = [[("" if c is None else str(c).strip()) for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []

    header = [h.lower().strip() for h in rows[0]]
    has_header = not any(_looks_like_phone(c) for c in rows[0]) and any(header)
    data = rows[1:] if has_header else rows
    width = max(len(r) for r in rows)

    phone_col = name_col = None
    if has_header:
        for i, h in enumerate(header):
            if phone_col is None and any(k == h or k in h for k in PHONE_HEADERS):
                phone_col = i
            elif name_col is None and any(k == h or k in h for k in NAME_HEADERS):
                name_col = i
    if phone_col is None:  # la columna con más valores tipo teléfono
        scores = [sum(1 for r in data if i < len(r) and _looks_like_phone(r[i])) for i in range(width)]
        phone_col = max(range(width), key=lambda i: scores[i]) if width else 0
    if name_col is None:
        for i in range(width):
            if i != phone_col and any(i < len(r) and r[i] and not _looks_like_phone(r[i]) for r in data):
                name_col = i
                break

    keys = []
    for i in range(width):
        k = header[i] if has_header and i < len(header) and header[i] else f"columna{i + 1}"
        keys.append(re.sub(r"\s+", "_", k))

    entries = []
    for r in data:
        r = r + [""] * (width - len(r))
        name = r[name_col] if name_col is not None else ""
        fields = {keys[i]: r[i] for i in range(width) if i not in (phone_col,)}
        entries.append((r[phone_col], name, fields))
    return entries


def is_example(name):
    """Filas de ejemplo de la plantilla: se omiten aunque el usuario olvide borrarlas."""
    n = (name or "").lower()
    return n.startswith("ejemplo") or "borra esta fila" in n


def build_contacts(entries, default_cc=""):
    """entries [(tel_original, nombre, campos)] -> [(etiqueta, Contact | None, motivo)].

    motivo: '' si es válido, 'bad' si no es un número, 'example' si es una fila de ejemplo.
    """
    out = []
    for raw, name, fields in entries:
        label = f"{raw} {name}".strip()
        if is_example(name):
            out.append((label, None, "example"))
            continue
        phone = normalize_phone(raw, default_cc)
        out.append((label, Contact(phone=phone, name=name, fields=fields, raw=raw), "") if phone
                   else (label or "(vacío)", None, "bad"))
    return out


def read_file(path):
    """Lee un archivo y devuelve una función cc -> [(etiqueta, Contact | None, motivo)].

    Así el país se puede elegir (y cambiar) en la vista previa antes de confirmar.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        # enteros grandes de Excel -> texto sin decimales
        rows = [[(str(int(c)) if isinstance(c, float) and c.is_integer() else c) for c in r] for r in rows]
        entries = _rows_to_contacts(rows, "")
        return lambda cc: build_contacts(entries, cc)
    if ext == ".xls":
        raise ValueError("El formato .xls antiguo no es compatible. Ábrelo en Excel y guárdalo como .xlsx o .csv")
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if ext == ".csv":
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        entries = _rows_to_contacts(list(csv.reader(io.StringIO(text), dialect)), "")
        return lambda cc: build_contacts(entries, cc)
    return lambda cc: [(line, c, "" if c else "bad") for line, c in parse_text_detailed(text, cc)]


def load_file(path, default_cc=""):
    rows = read_file(path)(default_cc)
    contacts = [c for _, c, _ in rows if c]
    return contacts, len(rows) - len(contacts)


PHONE_IN_TEXT = re.compile(r"\+?\d[\d \-().]{5,}\d")   # sin tabulador: separa columnas copiadas de Excel

# WhatsApp, webs y Word copian los números con caracteres invisibles: espacios especiales y marcas de dirección
_INVISIBLE = dict.fromkeys(map(ord, "​‌‍‎‏‪‫‬‭‮⁦⁧"
                                    "⁨⁩﻿­"), None)
_SPACES = dict.fromkeys(map(ord, "      　"), " ")
_DASHES = dict.fromkeys(map(ord, "‐‑‒–—−"), "-")
_FULLWIDTH = {0xFF10 + i: str(i) for i in range(10)}
_FULLWIDTH[0xFF0B] = "+"


def clean_pasted(text):
    return text.translate(_INVISIBLE).translate(_SPACES).translate(_DASHES).translate(_FULLWIDTH)


def parse_text_detailed(text, default_cc=""):
    """Analiza texto pegado. Devuelve [(línea, Contact | None)].

    Acepta un número por línea, varios separados por comas/punto y coma, y un nombre al lado:
    '987654321', 'Juan 987654321', '987654321, 912345678', '+51 987 654 321 - María'.
    """
    out = []
    for line in clean_pasted(text).splitlines():
        line = line.strip()
        if not line:
            continue
        matches = list(PHONE_IN_TEXT.finditer(line))
        if not matches:
            out.append((line, None))
            continue
        if len(matches) == 1:
            m = matches[0]
            phone = normalize_phone(m.group(0), default_cc)
            rest = line[:m.start()] + "\t" + line[m.end():]
            # copiado de varias columnas de Excel: el nombre es la primera columna con letras
            parts = [p.strip(" ,;:-|") for p in rest.split("\t")]
            name = next((p for p in parts if re.search(r"[^\W\d_]", p)), "")
            out.append((line, Contact(phone=phone, name=name, raw=m.group(0).strip()) if phone else None))
            continue
        for m in matches:  # varios números en la misma línea
            phone = normalize_phone(m.group(0), default_cc)
            out.append((m.group(0).strip(), Contact(phone=phone, raw=m.group(0).strip()) if phone else None))
    return out


def parse_text(text, default_cc=""):
    rows = parse_text_detailed(text, default_cc)
    contacts = [c for _, c in rows if c]
    return contacts, len(rows) - len(contacts)


TEMPLATE_EXAMPLES = [("987654321", "EJEMPLO - Juan Pérez (borra esta fila)"),
                     ("912345678", "EJEMPLO - María López (borra esta fila)")]


def write_template(path):
    import openpyxl
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Contactos"
    ws.append(["telefono", "nombre"])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF", size=12)
        cell.fill = PatternFill("solid", fgColor="128C7E")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24
    ws["A1"].comment = Comment("Un número por fila, SIN código de país.\nEjemplo: 987654321\n"
                               "El país se elige en el programa al importar.", "Wasap Masivo")
    ws["B1"].comment = Comment("Opcional. Se usa en el mensaje como {nombre}.", "Wasap Masivo")

    example_font = Font(italic=True, color="9C6500")
    example_fill = PatternFill("solid", fgColor="FFF2CC")
    dashed = Side(style="dashed", color="BF9000")
    for phone, name in TEMPLATE_EXAMPLES:
        ws.append([phone, name])
        for cell in ws[ws.max_row]:
            cell.font = example_font
            cell.fill = example_fill
            cell.border = Border(top=dashed, bottom=dashed, left=dashed, right=dashed)

    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 46
    for r in range(2, 5002):
        ws.cell(row=r, column=1).number_format = "@"   # como texto: Excel no borra ceros ni redondea
    ws.freeze_panes = "A2"

    info = wb.create_sheet("Cómo usar")
    lines = [
        ("Cómo llenar la plantilla", True),
        ("", False),
        ("1. En la hoja «Contactos», borra las filas amarillas de ejemplo.", False),
        ("2. Escribe o pega un contacto por fila: el teléfono en la columna A y el nombre en la B (opcional).", False),
        ("3. Escribe los números SIN código de país: 987654321 en vez de +51 987654321.", False),
        ("4. Guarda el archivo. En el programa pulsa «Importar Excel / CSV», elige el país y confirma.", False),
        ("", False),
        ("Extra: puedes agregar más columnas (por ejemplo «empresa») y usarlas en el mensaje como {empresa}.", False),
    ]
    for text, bold in lines:
        info.append([text])
        if bold:
            info.cell(row=info.max_row, column=1).font = Font(bold=True, size=14, color="128C7E")
    info.column_dimensions["A"].width = 105
    wb.active = 0
    wb.save(path)


def export_report(path, contacts):
    ext = os.path.splitext(path)[1].lower()
    extra = []
    for c in contacts:
        for k in c.fields:
            if k not in extra and k.lower() != "nombre":
                extra.append(k)
    header = ["Teléfono", "Nombre", "Estado", "Fecha / motivo", "Qué hacer"] + extra
    rows = [[format_phone(c.phone), c.name, c.status, c.detail, c.advice] + [c.fields.get(k, "") for k in extra]
            for c in contacts]
    if ext == ".csv":
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(header)
            w.writerows(rows)
        return
    import openpyxl
    from datetime import datetime
    from openpyxl.styles import Font, PatternFill
    green = PatternFill("solid", fgColor="128C7E")
    colors = {"Enviado": "C8F7D4", "Error": "F9D0D0", "No tiene WhatsApp": "FCE8B2", "Respondió SÍ": "A7F3D0",
              "Respondió": "DBEAFE", "Pidió BAJA": "E9D5FF", "No molestar": "E5E7EB"}
    wb = openpyxl.Workbook()

    summary = wb.active
    summary.title = "Resumen"
    summary.append(["Resumen del envío"])
    summary["A1"].font = Font(bold=True, size=16, color="128C7E")
    summary.append([f"Generado el {datetime.now():%d/%m/%Y a las %H:%M}"])
    summary["A2"].font = Font(italic=True, color="7F7F7F")
    summary.append([])
    count = lambda s: sum(1 for c in contacts if c.status == s)  # noqa: E731
    delivered = sum(count(s) for s in ("Enviado", "Respondió SÍ", "Respondió", "Pidió BAJA"))
    for label, value, color in (("Total de contactos", len(contacts), None),
                                ("✔ Enviados", delivered, colors["Enviado"]),
                                ("   ✅ Respondieron SÍ", count("Respondió SÍ"), colors["Respondió SÍ"]),
                                ("   💬 Respondieron otra cosa", count("Respondió"), colors["Respondió"]),
                                ("   🚫 Pidieron BAJA", count("Pidió BAJA"), colors["Pidió BAJA"]),
                                ("✖ Con error", count("Error"), colors["Error"]),
                                ("⚠ Sin WhatsApp", count("No tiene WhatsApp"), colors["No tiene WhatsApp"]),
                                ("🚫 En «No molestar» (no se les envió)", count("No molestar"), colors["No molestar"]),
                                ("⏳ Sin enviar", sum(1 for c in contacts if c.status in ("Pendiente", "Tiene WhatsApp")),
                                 None)):
        summary.append([label, value])
        r = summary.max_row
        summary.cell(row=r, column=1).font = Font(bold=True, size=12)
        summary.cell(row=r, column=2).font = Font(bold=True, size=12)
        if color:
            for col in (1, 2):
                summary.cell(row=r, column=col).fill = PatternFill("solid", fgColor=color)
    summary.append([])
    summary.append(["El detalle de cada número está en la hoja «Detalle»."])
    summary.column_dimensions["A"].width = 34
    summary.column_dimensions["B"].width = 12

    ws = wb.create_sheet("Detalle")
    ws.append(header)
    for r in rows:
        ws.append(r)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = green
    for i, ct in enumerate(contacts, start=2):
        color = colors.get(ct.status)
        if color:
            ws.cell(row=i, column=3).fill = PatternFill("solid", fgColor=color)
    for col, w in zip("ABCDE", (20, 26, 18, 40, 70)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(path)
