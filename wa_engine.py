"""Motor que controla WhatsApp Web con Selenium.

Modo principal: inyecta la librería WA-JS (WPPConnect) y envía con su API interna
(rápido, sin recargar la página, admite imágenes, videos, audios y documentos).
Modo compatible: si WA-JS no carga, abre cada chat y simula los clics de una persona.
"""
import base64
import hashlib
import os
import subprocess
import sys
import threading
import time
import urllib.request

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys

WA_URL = "https://web.whatsapp.com/"
WAJS_URLS = (
    "https://github.com/wppconnect-team/wa-js/releases/latest/download/wppconnect-wa.js",
    "https://cdn.jsdelivr.net/npm/@wppconnect/wa-js@latest/dist/wppconnect-wa.js",
)

MIME = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif",
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".3gp": "video/3gpp",
    ".mov": "video/quicktime", ".avi": "video/x-msvideo", ".mkv": "video/x-matroska", ".webm": "video/webm",
    ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".wav": "audio/wav", ".amr": "audio/amr",
    ".pdf": "application/pdf", ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".txt": "text/plain", ".csv": "text/csv", ".zip": "application/zip", ".rar": "application/vnd.rar",
}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
VIDEO_EXT = {".mp4", ".m4v", ".3gp"}            # formatos que WhatsApp reproduce como video
AUDIO_EXT = {".mp3", ".ogg", ".opus", ".m4a", ".aac", ".wav", ".amr"}


def resource_path(rel):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def guess_kind(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    return "document"


def mime_of(path):
    return MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream")


def file_key(path):
    st = os.stat(path)
    return hashlib.sha1(f"{os.path.abspath(path)}|{st.st_size}|{st.st_mtime}".encode()).hexdigest()[:16]


class EngineError(Exception):
    pass


STATE_JS = r"""
const out = {state: 'loading', me: null, qr: null, wpp: false};
try {
  if (window.WPP && WPP.isReady) {
    out.wpp = true;
    try {
      if (WPP.conn.isMainReady()) { out.state = 'ready'; }
      else if (WPP.conn.isAuthenticated()) { out.state = 'syncing'; }
      const me = WPP.conn.getMyUserId();
      if (me) out.me = me.user || String(me).split('@')[0];
    } catch (e) {}
  }
  if (out.state !== 'ready' && document.querySelector('#pane-side, [data-testid="chat-list"], div[aria-label="Lista de chats"], div[aria-label="Chat list"]')) {
    out.state = 'ready';
  }
  if (out.state === 'loading') {
    const c = document.querySelector('div[data-ref] canvas, canvas[aria-label], [data-testid="qrcode"] canvas');
    if (c) { out.state = 'qr'; try { out.qr = c.toDataURL('image/png'); } catch (e) {} }
  }
  // "WhatsApp está abierto en otra ventana" -> pulsar "Usar aquí"
  for (const b of document.querySelectorAll('div[role="dialog"] button, div[data-animate-modal-popup] button')) {
    const t = (b.innerText || '').trim().toLowerCase();
    if (t === 'usar aquí' || t === 'use here') { b.click(); break; }
  }
} catch (e) {}
return out;
"""

SEND_JS = r"""
const [chatId, text, files, mode, done] = arguments;
const timeout = (p, ms, label) => Promise.race([p, new Promise((_, rej) =>
  setTimeout(() => rej(new Error('Tiempo agotado (' + label + ')')), ms))]);
const confirm = async (r) => {
  try {
    if (r && r.sendMsgResult && typeof r.sendMsgResult.then === 'function')
      await timeout(r.sendMsgResult, 60000, 'confirmación');
  } catch (e) {}
};
(async () => {
  try {
    const sendText = async () => {
      if (!text) return;
      await confirm(await timeout(WPP.chat.sendTextMessage(chatId, text, {createChat: true}), 45000, 'texto'));
    };
    let captionUsed = false;
    if (!files.length || mode === 'before') await sendText();
    for (const f of files) {
      const data = (window.__wm_files || {})[f.key];
      if (!data) throw new Error('MISSING_FILE');
      const o = {type: f.type, createChat: true, filename: f.name};
      if (mode === 'caption' && !captionUsed && text && f.type !== 'audio') { o.caption = text; captionUsed = true; }
      // los videos grandes tardan en subir: más margen que para el texto
      await confirm(await timeout(WPP.chat.sendFileMessage(chatId, data, o), f.type === 'video' ? 180000 : 90000, f.name));
    }
    if (files.length && (mode === 'after' || (mode === 'caption' && !captionUsed))) await sendText();
    done({ok: true});
  } catch (e) {
    done({ok: false, error: String((e && (e.message || e.code)) || e)});
  }
})();
"""

EXISTS_JS = r"""
const [phone, done] = arguments;
(async () => {
  try {
    const r = await Promise.race([WPP.contact.queryExists(phone + '@c.us'),
      new Promise((_, rej) => setTimeout(() => rej(new Error('Tiempo agotado (verificación)')), 20000))]);
    done({ok: true, wid: r ? (r.wid._serialized || String(r.wid)) : null});
  } catch (e) { done({ok: false, error: String((e && e.message) || e)}); }
})();
"""


REPLIES_JS = r"""
const [chatId, since, done] = arguments;
(async () => {
  try {
    const chat = WPP.chat.get(chatId);
    if (!chat) { done({ok: true, msgs: []}); return; }
    const msgs = await Promise.race([WPP.chat.getMessages(chatId, {count: 20}),
      new Promise((_, rej) => setTimeout(() => rej(new Error('Tiempo agotado (respuestas)')), 20000))]);
    const out = (msgs || []).filter(m => !(m.id && m.id.fromMe) && (m.t || 0) >= since)
                            .map(m => m.body || m.caption || '');
    done({ok: true, msgs: out});
  } catch (e) { done({ok: false, error: String((e && e.message) || e)}); }
})();
"""


INBOX_JS = r"""
// Instala (una vez por carga de página) un oyente de mensajes nuevos y devuelve los acumulados.
if (window.WPP && WPP.isReady && !window.__wm_listen) {
  window.__wm_listen = true;
  window.__wm_inbox = window.__wm_inbox || [];
  WPP.on('chat.new_message', async (m) => {
    try {
      if (!m || (m.id && m.id.fromMe) || m.isNewMsg === false) return;
      const from = m.from || (m.id && m.id.remote);
      const server = from && from.server;
      if (!from || (server !== 'c.us' && server !== 'lid')) return;   // ni grupos ni estados
      let pn = server === 'c.us' ? from.user : null;
      if (!pn) {  // WhatsApp ahora identifica a algunos contactos con un «LID»: se traduce a número
        try { const e = await WPP.contact.getPnLidEntry(from); pn = e && e.phoneNumber && e.phoneNumber.user; }
        catch (e) {}
      }
      if (!pn) return;
      window.__wm_inbox.push({phone: pn, body: m.body || m.caption || '', type: m.type || '',
                              t: m.t || Math.floor(Date.now() / 1000)});
      if (window.__wm_inbox.length > 500) window.__wm_inbox.shift();
    } catch (e) {}
  });
}
const out = window.__wm_inbox || [];
window.__wm_inbox = [];
return out;
"""


class WhatsAppEngine:
    def __init__(self, data_dir, log=print):
        self.data_dir = data_dir
        self.log = log
        self.driver = None
        self.browser = None
        self.wajs_code = None
        self.mode = None          # "wajs" o "dom"
        self.hidden = False
        self._uploaded = set()
        self._wajs_lock = threading.Lock()

    # ------------------------------------------------------------------ navegador
    def start(self, browser="auto"):
        order = {"auto": ["chrome", "edge"], "chrome": ["chrome"], "edge": ["edge"]}[browser]
        errors = []
        for b in order:
            try:
                self.log(f"Abriendo {'Google Chrome' if b == 'chrome' else 'Microsoft Edge'}…")
                self.driver = self._launch(b)
                self.browser = b
                break
            except Exception as e:  # noqa: BLE001
                msg = str(e).splitlines()[0][:200]
                errors.append(f"{b}: {msg}")
                self.log(f"No se pudo abrir {b}: {msg}", "warn")
        if not self.driver:
            hint = ""
            if any("already in use" in e or "user data directory" in e or "instance exited" in e.lower()
                   for e in errors):
                hint = "\nCierra otras ventanas del navegador abiertas por este programa y vuelve a intentar."
            raise EngineError("No se pudo abrir el navegador.\n" + "\n".join(errors) + hint)
        self.driver.set_script_timeout(600)
        self.driver.get(WA_URL)
        self.mode = None
        self._uploaded.clear()

    def kill_leftovers(self):
        """Cierra navegadores que quedaron abiertos con el perfil del programa (de una sesión anterior).

        Solo toca procesos cuyo comando contiene la carpeta de perfiles del programa: el Chrome/Edge
        normal del usuario nunca se cierra.
        """
        if sys.platform != "win32":
            return
        marker = os.path.join(self.data_dir, "perfil_").replace("'", "''")
        script = (f"Get-CimInstance Win32_Process | Where-Object {{ $_.CommandLine -and "
                  f"$_.CommandLine.Contains('{marker}') }} | ForEach-Object {{ "
                  f"try {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop }} catch {{}} }}")
        try:
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=20,
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            time.sleep(1)
        except Exception:  # noqa: BLE001
            pass

    def _launch(self, b, retry=True):
        profile = os.path.join(self.data_dir, f"perfil_{b}")
        os.makedirs(profile, exist_ok=True)
        try:
            return self._launch_once(b, profile)
        except Exception as e:  # noqa: BLE001
            low = str(e).lower()
            # perfil ocupado por un navegador que quedó abierto de antes: se cierra y se reintenta una vez
            if retry and ("instance exited" in low or "already in use" in low or "user data directory" in low
                          or "devtoolsactiveport" in low):
                self.log("Había una ventana anterior del navegador abierta; se cierra y se reintenta…", "warn")
                self.kill_leftovers()
                return self._launch(b, retry=False)
            raise

    def _launch_once(self, b, profile):
        if b == "chrome":
            opts, Service, Driver = webdriver.ChromeOptions(), webdriver.ChromeService, webdriver.Chrome
        else:
            opts, Service, Driver = webdriver.EdgeOptions(), webdriver.EdgeService, webdriver.Edge
        for arg in (f"--user-data-dir={profile}", "--profile-directory=Default", "--no-first-run",
                    "--no-default-browser-check", "--window-size=1100,860", "--window-position=60,40",
                    "--disable-blink-features=AutomationControlled",
                    "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
                    "--disable-renderer-backgrounding", "--lang=es"):
            opts.add_argument(arg)
        opts.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
        opts.add_experimental_option("useAutomationExtension", False)
        service = Service()
        if sys.platform == "win32":
            service.creation_flags = subprocess.CREATE_NO_WINDOW
        return Driver(options=opts, service=service)

    @property
    def alive(self):
        if not self.driver:
            return False
        try:
            self.driver.window_handles  # noqa: B018
            return True
        except Exception:  # noqa: BLE001
            return False

    def close(self):
        had_driver = self.driver is not None
        if self.driver:
            try:
                self.driver.quit()
            except Exception:  # noqa: BLE001
                pass
        self.driver = None
        self.mode = None
        if had_driver:  # por si el navegador no terminó de cerrarse
            self.kill_leftovers()

    def set_hidden(self, hidden):
        if not self.alive:
            return
        try:
            if hidden:
                self.driver.set_window_position(-32000, 0)
            else:
                self.driver.set_window_position(60, 40)
                self.driver.switch_to.window(self.driver.current_window_handle)
            self.hidden = hidden
        except WebDriverException:
            pass

    def logout(self):
        try:
            self.driver.execute_script("if (window.WPP && WPP.conn) WPP.conn.logout();")
        except WebDriverException:
            pass

    # ------------------------------------------------------------------ estado
    def state(self):
        if not self.alive:
            return {"state": "closed"}
        try:
            return self.driver.execute_script(STATE_JS) or {"state": "loading"}
        except WebDriverException:
            return {"state": "loading"}

    # ------------------------------------------------------------------ WA-JS
    def _load_wajs_code(self):
        with self._wajs_lock:
            if self.wajs_code:
                return self.wajs_code
            cache = os.path.join(self.data_dir, "wppconnect-wa.js")
            fresh = os.path.exists(cache) and time.time() - os.path.getmtime(cache) < 6 * 3600
            if not fresh:
                for url in WAJS_URLS:
                    try:
                        req = urllib.request.Request(url, headers={"User-Agent": "WasapMasivo"})
                        data = urllib.request.urlopen(req, timeout=40).read()
                        if len(data) > 100_000 and b"WPP" in data:
                            with open(cache + ".tmp", "wb") as f:
                                f.write(data)
                            os.replace(cache + ".tmp", cache)
                            self.log("Motor de envío actualizado a la última versión.")
                            break
                    except Exception as e:  # noqa: BLE001
                        self.log(f"No se pudo descargar el motor desde {url.split('/')[2]}: {e}", "warn")
            for path in (cache, resource_path(os.path.join("vendor", "wppconnect-wa.js"))):
                if os.path.exists(path):
                    with open(path, "r", encoding="utf-8") as f:
                        self.wajs_code = f.read()
                    return self.wajs_code
            return None

    def ensure_wajs(self, timeout=90):
        """Inyecta WA-JS si hace falta y espera a que esté listo. Devuelve True si se puede usar."""
        d = self.driver
        try:
            if d.execute_script("return !!(window.WPP && window.WPP.isReady)"):
                return True
            code = self._load_wajs_code()
            if not code:
                return False
            if not d.execute_script("return !!window.WPP"):
                d.execute_cdp_cmd("Runtime.evaluate", {"expression": code + "\n;0"})
                self._uploaded.clear()
            end = time.time() + timeout
            while time.time() < end:
                if d.execute_script("return !!(window.WPP && window.WPP.isReady)"):
                    return True
                time.sleep(0.5)
        except WebDriverException as e:
            self.log(f"Error cargando el motor: {str(e).splitlines()[0]}", "warn")
        return False

    def prepare(self, prefer="auto"):
        """Deja listo el envío. Usa WA-JS si carga; si no, el envío por clics. Nunca falla."""
        self.mode = "wajs" if self.ensure_wajs() else "dom"
        return self.mode

    # ------------------------------------------------------------------ archivos
    def _upload(self, attachments):
        """Carga los archivos en la página una sola vez (se reutilizan para todos los contactos)."""
        present = set(self.driver.execute_script("return Object.keys(window.__wm_files || {})") or [])
        self._uploaded &= present
        for a in attachments:
            if a["key"] in self._uploaded:
                continue
            with open(a["path"], "rb") as f:
                b64 = base64.b64encode(f.read()).decode("ascii")
            mime = a.get("mime") or mime_of(a["path"])
            self.driver.execute_script(
                "(window.__wm_files = window.__wm_files || {})[arguments[0]] = arguments[1];",
                a["key"], f"data:{mime};base64,{b64}")
            self._uploaded.add(a["key"])

    # ------------------------------------------------------------------ operaciones
    def my_number(self):
        st = self.state()
        return st.get("me")

    def check_number(self, phone):
        """Devuelve (existe: bool|None, chat_id). None = no se pudo comprobar."""
        if not self.ensure_wajs(20):
            return None, f"{phone}@c.us"
        self.mode = "wajs"
        r = self.driver.execute_async_script(EXISTS_JS, phone) or {}
        if not r.get("ok"):
            return None, f"{phone}@c.us"
        return (r["wid"] is not None), (r["wid"] or f"{phone}@c.us")

    def poll_inbox(self):
        """Mensajes recibidos desde la última consulta: [{phone, body, type, t}]. Barato: se llama seguido."""
        if not self.alive:
            return []
        try:
            if not self.driver.execute_script("return !!(window.WPP && window.WPP.isReady)"):
                return []
            return self.driver.execute_script(INBOX_JS) or []
        except WebDriverException:
            return []

    def open_chat(self, phone):
        """Abre el chat del número en la ventana de WhatsApp Web del programa."""
        if self.ensure_wajs(20):
            r = self.driver.execute_async_script(
                "const [id, done] = arguments; (async () => { try { await WPP.chat.find(id); "
                "await WPP.chat.openChatBottom(id); done(true); } catch (e) { done(String(e)); } })();",
                f"{phone}@c.us")
            if r is True:
                return True
        self.driver.get(f"{WA_URL}send?phone={phone}")  # respaldo: abrir por enlace
        self._uploaded.clear()
        return True

    def get_replies(self, phone, since_ts):
        """Textos que el contacto escribió después de since_ts. None si no se pudo leer."""
        if not self.ensure_wajs(20):
            return None
        r = self.driver.execute_async_script(REPLIES_JS, f"{phone}@c.us", int(since_ts or 0)) or {}
        return r.get("msgs") if r.get("ok") else None

    def send(self, phone, text, attachments, text_mode="caption", chat_id=None):
        """attachments: [{path, name, type, key, mime}]. Lanza EngineError si falla.

        Elige el método solo en cada mensaje: WA-JS si está disponible (se reinyecta si WhatsApp Web se
        recargó) y, si no, el envío por clics. Así el usuario nunca tiene que elegir nada.
        """
        if not self.ensure_wajs(25):
            self.mode = "dom"
            return self._send_dom(phone, text, attachments, text_mode)
        self.mode = "wajs"
        files = [{"key": a["key"], "type": a["type"], "name": a["name"]} for a in attachments]
        for attempt in range(2):
            self._upload(attachments)
            r = self.driver.execute_async_script(SEND_JS, chat_id or f"{phone}@c.us", text, files, text_mode) or {}
            if r.get("ok"):
                return True
            if r.get("error") == "MISSING_FILE" and attempt == 0:
                self._uploaded.clear()
                continue
            raise EngineError(r.get("error") or "Error desconocido")
        return True

    # ------------------------------------------------------------------ modo compatible (clics)
    def _find(self, selectors, root=None):
        root = root or self.driver
        for sel in selectors:
            try:
                for el in root.find_elements(By.CSS_SELECTOR, sel):
                    if el.is_displayed():
                        return el
            except WebDriverException:
                continue
        return None

    def _wait(self, fn, timeout, step=0.4):
        end = time.time() + timeout
        while time.time() < end:
            try:
                r = fn()
                if r:
                    return r
            except WebDriverException:
                pass
            time.sleep(step)
        return None

    def _type(self, el, text):
        """Escribe texto (con emojis y saltos de línea) en un cuadro de WhatsApp."""
        el.click()
        lines = text.split("\n")
        for i, line in enumerate(lines):
            if line:
                self.driver.execute_script("document.execCommand('insertText', false, arguments[0]);", line)
            if i < len(lines) - 1:
                ActionChains(self.driver).key_down(Keys.SHIFT).send_keys(Keys.ENTER).key_up(Keys.SHIFT).perform()
        time.sleep(0.3)

    COMPOSE = ('footer div[contenteditable="true"]', 'div[contenteditable="true"][data-tab="10"]')
    SEND_BTN = ('span[data-icon="send"]', 'span[data-icon="wds-ic-send-filled"]', 'button[aria-label="Enviar"]',
                'div[aria-label="Enviar"]', 'button[aria-label="Send"]', 'div[aria-label="Send"]')
    ATTACH_BTN = ('footer span[data-icon="plus-rounded"]', 'footer span[data-icon="plus"]',
                  'footer span[data-icon="clip"]', 'footer span[data-icon="attach-menu-plus"]',
                  'footer button[title="Adjuntar"]', 'footer div[title="Adjuntar"]',
                  'footer button[aria-label="Adjuntar"]', 'footer button[title="Attach"]',
                  'footer div[title="Attach"]')

    def _open_chat(self, phone):
        self.driver.get(f"{WA_URL}send?phone={phone}")
        self._uploaded.clear()

        def ready():
            if self._find(self.COMPOSE):
                return "ok"
            popup = self._find(('div[role="dialog"]', 'div[data-animate-modal-popup="true"]'))
            if popup:
                t = popup.text.lower()
                if "inválid" in t or "invalid" in t or "no está en whatsapp" in t or "isn't on whatsapp" in t:
                    return "invalid"
            return None

        r = self._wait(ready, 60)
        if r == "invalid":
            raise EngineError("El número no tiene WhatsApp")
        if not r:
            raise EngineError("No se pudo abrir el chat (tiempo agotado)")
        time.sleep(1)

    def _send_dom(self, phone, text, attachments, text_mode):
        self._open_chat(phone)
        caption_pending = bool(text) and text_mode == "caption"
        if text and (text_mode == "before" or not attachments):
            self._type(self._find(self.COMPOSE), text)
            ActionChains(self.driver).send_keys(Keys.ENTER).perform()
            time.sleep(1.5)
        for a in attachments:
            btn = self._find(self.ATTACH_BTN)
            if not btn:
                raise EngineError("No se encontró el botón de adjuntar")
            self.driver.execute_script("(arguments[0].closest('button,div[role=button]') || arguments[0]).click();", btn)
            inputs = self._wait(lambda: self.driver.find_elements(By.CSS_SELECTOR, 'input[type="file"]'), 8)
            if not inputs:
                raise EngineError("No se encontró el selector de archivos")
            want_media = a["type"] in ("image", "video")
            target = None
            for inp in inputs:
                accept = (inp.get_attribute("accept") or "")
                is_media = "image" in accept or "video" in accept
                if is_media == want_media:
                    target = inp
                    break
            target = target or inputs[-1]
            target.send_keys(os.path.abspath(a["path"]))
            send = self._wait(lambda: self._find(self.SEND_BTN), 60)
            if not send:
                raise EngineError(f"No se pudo preparar {a['name']}")
            time.sleep(1)
            if caption_pending and a["type"] != "audio":
                active = self.driver.switch_to.active_element
                if active.get_attribute("contenteditable") == "true":
                    self._type(active, text)
                    caption_pending = False
            send = self._find(self.SEND_BTN)
            self.driver.execute_script("(arguments[0].closest('button,div[role=button]') || arguments[0]).click();", send)
            # espera a que se cierre la vista previa y vuelva el cuadro de texto
            self._wait(lambda: self._find(self.COMPOSE), 120)
            time.sleep(2)
        if text and attachments and (text_mode == "after" or caption_pending):
            self._type(self._find(self.COMPOSE), text)
            ActionChains(self.driver).send_keys(Keys.ENTER).perform()
            time.sleep(1.5)
        # espera a que no queden mensajes con reloj (pendientes)
        self._wait(lambda: not self.driver.find_elements(By.CSS_SELECTOR, 'span[data-icon="msg-time"]'), 120, 1)
        return True
