"""Plantillas de mensaje: variables {nombre}, saludos automáticos y spintax {Hola|Buenas}."""
import random
import re
from datetime import datetime

SPIN_RE = re.compile(r"\{([^{}]*\|[^{}]*)\}")
VAR_RE = re.compile(r"\{([\wáéíóúñÁÉÍÓÚÑ]+)\}")

BUILTIN_VARS = ("nombre", "primer_nombre", "telefono", "saludo", "fecha")


def greeting(now=None):
    h = (now or datetime.now()).hour
    if 5 <= h < 12:
        return "Buenos días"
    if 12 <= h < 20:
        return "Buenas tardes"
    return "Buenas noches"


def spin(text, rng=random):
    """Resuelve {opción1|opción2|...} eligiendo una al azar (admite anidados)."""
    for _ in range(50):
        new = SPIN_RE.sub(lambda m: rng.choice(m.group(1).split("|")), text)
        if new == text:
            break
        text = new
    return text


def variables_for(contact):
    name = (contact.name or "").strip() if contact else ""
    v = {
        "nombre": name,
        "primer_nombre": name.split()[0] if name else "",
        "telefono": "+" + contact.phone if contact else "",
        "saludo": greeting(),
        "fecha": datetime.now().strftime("%d/%m/%Y"),
    }
    if contact:
        for k, val in contact.fields.items():
            v.setdefault(k.lower(), "" if val is None else str(val))
    return v


def render(template, contact, rng=random):
    text = spin(template, rng)
    values = variables_for(contact)

    def repl(m):
        key = m.group(1).lower()
        return values[key] if key in values else m.group(0)

    text = VAR_RE.sub(repl, text)
    # limpia espacios dobles que quedan cuando una variable está vacía ("Hola , ...")
    text = re.sub(r"[ \t]+([,.!?])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()
