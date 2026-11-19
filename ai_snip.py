"""
AI Snip (Windows) - press one key or a mouse side button, drag-select part of
your screen, and the snip is copied and pasted into the AI chat you choose.

Runs quietly in the system tray, can start with Windows, and steps aside
while a full-screen app (game, F11 video, etc.) is in the foreground.
"""
import ctypes
import io
import json
import os
import queue
import sys
import time
import tkinter as tk
import webbrowser
import winreg
from ctypes import wintypes
from tkinter import messagebox, ttk

import pystray
import win32clipboard
from PIL import Image, ImageDraw, ImageGrab, ImageTk
from pynput import keyboard, mouse

# Must happen before any window is created so coordinates are real pixels.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

APP_NAME = "AI Snip"
ORANGE = "#D97757"  # selection border colour

CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "AISnip")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

# name -> (url, text expected in the browser window title once loaded)
PROVIDERS = {
    "Claude": ("https://claude.ai/new", "Claude"),
    "ChatGPT": ("https://chatgpt.com/", "ChatGPT"),
    "Gemini": ("https://gemini.google.com/app", "Gemini"),
    "Microsoft Copilot": ("https://copilot.microsoft.com/", "Copilot"),
    "Perplexity": ("https://www.perplexity.ai/", "Perplexity"),
    "Custom URL": ("", ""),
}

DEFAULTS = {
    "provider": "Claude",
    "custom_url": "",
    "hotkey": {"type": "mouse", "button": "x2"},
    "autostart": True,
    "pause_in_fullscreen": True,
    "auto_paste": True,
    "paste_delay": 2.5,
}

MOUSE_NAMES = {
    "x1": "Mouse Back button (side)",
    "x2": "Mouse Forward button (side)",
    "middle": "Middle mouse button",
}

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


# ----------------------------------------------------------------- config
def load_config():
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def autostart_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    py = sys.executable
    if py.lower().endswith("python.exe"):
        py = py[:-10] + "pythonw.exe"
    return f'"{py}" "{os.path.abspath(__file__)}"'


def set_autostart(enabled):
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE)
        if enabled:
            winreg.SetValueEx(key, "AISnip", 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, "AISnip")
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
    except Exception:
        pass


# ------------------------------------------------------------ win32 helpers
class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]


def foreground_is_fullscreen():
    """True if the active window covers its whole monitor (games, F11 video...)."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return False
        rect = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        mon = user32.MonitorFromWindow(hwnd, 2)  # nearest monitor
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(mon, ctypes.byref(info))
        m = info.rcMonitor
        return (rect.left <= m.left and rect.top <= m.top
                and rect.right >= m.right and rect.bottom >= m.bottom)
    except Exception:
        return False


def foreground_title():
    try:
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(user32.GetForegroundWindow(), buf, 512)
        return buf.value
    except Exception:
        return ""


def virtual_screen_origin():
    return user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)


def key_name(vk):
    sc = user32.MapVirtualKeyW(vk, 0)
    buf = ctypes.create_unicode_buffer(64)
    if sc and user32.GetKeyNameTextW(sc << 16, buf, 64):
        return buf.value
    return f"Key {vk}"


def describe(hk):
    if hk["type"] == "mouse":
        return MOUSE_NAMES.get(hk["button"], hk["button"])
    return key_name(hk["vk"])


def copy_image(img):
    bmp = io.BytesIO()
    img.save(bmp, "BMP")
    dib = bmp.getvalue()[14:]  # strip BMP file header -> DIB
    png = io.BytesIO()
    img.save(png, "PNG")
    png_fmt = win32clipboard.RegisterClipboardFormat("PNG")
    for _ in range(20):
        try:
            win32clipboard.OpenClipboard()
            break
        except Exception:
            time.sleep(0.05)
    else:
        raise RuntimeError("Clipboard is busy")
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_DIB, dib)
        win32clipboard.SetClipboardData(png_fmt, png.getvalue())
    finally:
        win32clipboard.CloseClipboard()


def make_icon():
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((4, 4, 60, 60), radius=14, fill=ORANGE)
    for x, y, dx, dy in ((16, 16, 1, 1), (48, 16, -1, 1), (16, 48, 1, -1), (48, 48, -1, -1)):
        d.line((x, y, x + 14 * dx, y), fill="white", width=4)
        d.line((x, y, x, y + 14 * dy), fill="white", width=4)
    return im


# --------------------------------------------------- global trigger (hooks)
class State:
    capturing = False   # setup is waiting for the user to press a trigger
    busy = False        # selection overlay is open
    paused = False
    swallow = set()     # buttons whose "down" we blocked; block the "up" too


state = State()
cfg = load_config()
cmd_q = queue.Queue()
hooks = {}


def hotkey_ident():
    hk = cfg["hotkey"]
    return ("mouse", hk["button"]) if hk["type"] == "mouse" else ("key", hk["vk"])


def handle(ident, down, listener):
    """Runs inside the low-level hook: keep it fast, never block."""
    if not down:
        if ident in state.swallow:
            state.swallow.discard(ident)
            listener.suppress_event()
        return

    if state.capturing:
        state.capturing = False
        state.swallow.add(ident)
        cmd_q.put(("capture_cancel",) if ident == ("key", 0x1B) else ("captured", ident))
        listener.suppress_event()

    if ident != hotkey_ident():
        return
    if ident in state.swallow:          # key auto-repeat
        listener.suppress_event()
    if state.paused:
        return
    if state.busy:                       # overlay is open: hotkey closes it
        state.swallow.add(ident)
        cmd_q.put(("cancel_snip",))
        listener.suppress_event()
    if cfg["pause_in_fullscreen"] and foreground_is_fullscreen():
        return                           # let the app have its normal button
    state.swallow.add(ident)
    cmd_q.put(("snip",))
    listener.suppress_event()


def mouse_filter(msg, data):
    if msg not in (0x207, 0x208, 0x20B, 0x20C) or (data.flags & 1):
        return False
    if msg in (0x207, 0x208):
        btn = "middle"
    else:
        hi = (data.mouseData >> 16) & 0xFFFF
        btn = {1: "x1", 2: "x2"}.get(hi)
        if btn is None:
            return False
    handle(("mouse", btn), msg in (0x207, 0x20B), hooks["m"])
    return False


def key_filter(msg, data):
    if msg not in (0x100, 0x101, 0x104, 0x105) or (data.flags & 0x10):
        return False
    handle(("key", data.vkCode), msg in (0x100, 0x104), hooks["k"])
    return False


# ---------------------------------------------------------- selection overlay
class Overlay:
    def __init__(self, root, img, origin, on_done):
        self.img, self.on_done, self.start = img, on_done, None
        self.done = False
        vx, vy = origin
        self.W, self.H = img.size
        t = self.top = tk.Toplevel(root)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.geometry(f"{self.W}x{self.H}+{vx}+{vy}")
        c = self.c = tk.Canvas(t, width=self.W, height=self.H, bd=0,
                               highlightthickness=0, cursor="crosshair")
        c.pack()
        self.photo = ImageTk.PhotoImage(img)
        c.create_image(0, 0, image=self.photo, anchor="nw")
        dim = dict(fill="black", stipple="gray50", outline="")
        self.dims = [c.create_rectangle(0, 0, self.W, self.H, **dim)]
        self.dims += [c.create_rectangle(0, 0, 0, 0, **dim) for _ in range(3)]
        self.border = c.create_rectangle(0, 0, 0, 0, outline=ORANGE, width=3, state="hidden")

        px, py = root.winfo_pointerx() - vx, root.winfo_pointery() - vy
        self.hint = [c.create_rectangle(0, 0, 0, 0, fill="#222", outline=""),
                     c.create_text(px + 18, py + 22, text="Drag to select  ·  press your trigger again or Esc to cancel",
                                   fill="white", anchor="w", font=("Segoe UI", 10))]
        x0, y0, x1, y1 = c.bbox(self.hint[1])
        c.coords(self.hint[0], x0 - 6, y0 - 4, x1 + 6, y1 + 4)

        c.bind("<ButtonPress-1>", self.press)
        c.bind("<B1-Motion>", self.drag)
        c.bind("<ButtonRelease-1>", self.release)
        for seq in ("<Escape>", "<ButtonPress-3>"):
            t.bind(seq, lambda e: self.finish(None))
        t.focus_force()

    def press(self, e):
        self.start = (e.x, e.y)
        for h in self.hint:
            self.c.delete(h)
        self.c.itemconfigure(self.border, state="normal")
        self.drag(e)

    def drag(self, e):
        if not self.start:
            return
        x0, x1 = sorted((self.start[0], e.x))
        y0, y1 = sorted((self.start[1], e.y))
        c, W, H = self.c, self.W, self.H
        c.coords(self.dims[0], 0, 0, W, y0)
        c.coords(self.dims[1], 0, y1, W, H)
        c.coords(self.dims[2], 0, y0, x0, y1)
        c.coords(self.dims[3], x1, y0, W, y1)
        c.coords(self.border, x0, y0, x1, y1)

    def release(self, e):
        if not self.start:
            return
        x0, x1 = sorted((self.start[0], e.x))
        y0, y1 = sorted((self.start[1], e.y))
        if x1 - x0 < 5 or y1 - y0 < 5:
            self.finish(None)
        else:
            self.finish(self.img.crop((x0, y0, x1, y1)))

    def finish(self, result):
        if self.done:
            return
        self.done = True
        self.top.destroy()
        self.on_done(result)


# ------------------------------------------------------------------- the app
class App:
    def __init__(self):
        first_run = not os.path.exists(CONFIG_PATH)
        self.root = tk.Tk()
        self.root.withdraw()
        self.settings = None
        self.overlay = None
        self.pending_hotkey = None

        self.icon = pystray.Icon(APP_NAME, make_icon(), APP_NAME, menu=pystray.Menu(
            pystray.MenuItem("Snip now", lambda: cmd_q.put(("snip",)), default=True),
            pystray.MenuItem("Settings…", lambda: cmd_q.put(("settings",))),
            pystray.MenuItem("Pause", lambda: cmd_q.put(("pause",)),
                             checked=lambda item: state.paused),
            pystray.MenuItem("Quit", lambda: cmd_q.put(("quit",))),
        ))
        self.icon.run_detached()

        hooks["m"] = mouse.Listener(win32_event_filter=mouse_filter)
        hooks["k"] = keyboard.Listener(win32_event_filter=key_filter)
        hooks["m"].start()
        hooks["k"].start()
        self.kb = keyboard.Controller()

        self.root.after(100, self.poll)
        if first_run:
            save_config(cfg)
            set_autostart(cfg["autostart"])
            self.on_settings()

    def run(self):
        self.root.mainloop()

    def poll(self):
        try:
            while True:
                cmd = cmd_q.get_nowait()
                getattr(self, "on_" + cmd[0])(*cmd[1:])
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def notify(self, msg):
        try:
            self.icon.notify(msg, APP_NAME)
        except Exception:
            pass

    # ---- snip flow
    def on_snip(self):
        if state.busy:
            return
        state.busy = True
        try:
            img = ImageGrab.grab(all_screens=True).convert("RGB")
            self.overlay = Overlay(self.root, img, virtual_screen_origin(), self.snip_done)
        except Exception as e:
            state.busy = False
            self.notify(f"Couldn't capture the screen: {e}")

    def on_cancel_snip(self):
        if self.overlay is not None:
            self.overlay.finish(None)

    def snip_done(self, img):
        state.busy = False
        self.overlay = None
        if img is not None:
            self.deliver(img)

    def target(self):
        name = cfg["provider"]
        if name == "Custom URL":
            return cfg["custom_url"].strip(), ""
        return PROVIDERS.get(name, PROVIDERS["Claude"])

    def deliver(self, img):
        try:
            copy_image(img)
        except Exception as e:
            self.notify(f"Couldn't copy the snip: {e}")
            return
        url, keyword = self.target()
        if not url:
            self.notify("Snip copied to the clipboard. Set a chat in Settings to open it automatically.")
            return
        webbrowser.open(url)
        if cfg["auto_paste"]:
            self.wait_then_paste(keyword, time.time())
        else:
            self.notify("Snip copied. Press Ctrl+V in the chat.")

    def wait_then_paste(self, keyword, t0):
        elapsed = time.time() - t0
        title_ok = (not keyword) or keyword.lower() in foreground_title().lower()
        if elapsed >= cfg["paste_delay"] and title_ok:
            k = self.kb
            k.press(keyboard.Key.ctrl)
            k.press("v")
            k.release("v")
            k.release(keyboard.Key.ctrl)
        elif elapsed > 15:
            self.notify("Couldn't find the chat window. The snip is on your clipboard: press Ctrl+V.")
        else:
            self.root.after(250, self.wait_then_paste, keyword, t0)

    # ---- tray commands
    def on_pause(self):
        state.paused = not state.paused
        self.icon.update_menu()

    def on_quit(self):
        for h in hooks.values():
            h.stop()
        self.icon.stop()
        self.root.destroy()

    # ---- settings / setup window
    def on_settings(self):
        if self.settings is not None and self.settings.winfo_exists():
            self.settings.lift()
            return
        w = self.settings = tk.Toplevel(self.root)
        w.title(f"{APP_NAME} – Setup")
        w.resizable(False, False)
        w.attributes("-topmost", True)
        self.pending_hotkey = dict(cfg["hotkey"])
        pad = dict(padx=12, pady=6)

        ttk.Label(w, text="1. Trigger (one key or mouse side button)",
                  font=("Segoe UI", 10, "bold")).grid(row=0, column=0, columnspan=2, sticky="w", **pad)
        self.hk_var = tk.StringVar(value=describe(self.pending_hotkey))
        ttk.Label(w, textvariable=self.hk_var, width=34).grid(row=1, column=0, sticky="w", **pad)
        ttk.Button(w, text="Change…", command=self.start_capture).grid(row=1, column=1, **pad)

        ttk.Label(w, text="2. Which AI do you use?",
                  font=("Segoe UI", 10, "bold")).grid(row=2, column=0, columnspan=2, sticky="w", **pad)
        self.prov_var = tk.StringVar(value=cfg["provider"])
        combo = ttk.Combobox(w, textvariable=self.prov_var, values=list(PROVIDERS),
                             state="readonly", width=30)
        combo.grid(row=3, column=0, columnspan=2, sticky="w", **pad)
        self.url_var = tk.StringVar(value=cfg["custom_url"])
        self.url_entry = ttk.Entry(w, textvariable=self.url_var, width=40)
        self.url_entry.grid(row=4, column=0, columnspan=2, sticky="w", **pad)
        combo.bind("<<ComboboxSelected>>", lambda e: self.sync_url_entry())
        self.sync_url_entry()

        ttk.Label(w, text="3. Options",
                  font=("Segoe UI", 10, "bold")).grid(row=5, column=0, columnspan=2, sticky="w", **pad)
        self.auto_var = tk.BooleanVar(value=cfg["autostart"])
        self.fs_var = tk.BooleanVar(value=cfg["pause_in_fullscreen"])
        self.paste_var = tk.BooleanVar(value=cfg["auto_paste"])
        self.delay_var = tk.DoubleVar(value=cfg["paste_delay"])
        ttk.Checkbutton(w, text="Start with Windows", variable=self.auto_var).grid(
            row=6, column=0, columnspan=2, sticky="w", padx=12)
        ttk.Checkbutton(w, text="Step aside while a full-screen app is active",
                        variable=self.fs_var).grid(row=7, column=0, columnspan=2, sticky="w", padx=12)
        ttk.Checkbutton(w, text="Paste the snip into the chat automatically",
                        variable=self.paste_var).grid(row=8, column=0, columnspan=2, sticky="w", padx=12)
        row = ttk.Frame(w)
        row.grid(row=9, column=0, columnspan=2, sticky="w", padx=12, pady=4)
        ttk.Label(row, text="Wait for the page to load (seconds):").pack(side="left")
        ttk.Spinbox(row, from_=1, to=10, increment=0.5, width=5,
                    textvariable=self.delay_var).pack(side="left", padx=6)

        btns = ttk.Frame(w)
        btns.grid(row=10, column=0, columnspan=2, sticky="e", padx=12, pady=12)
        ttk.Button(btns, text="Cancel", command=self.close_settings).pack(side="right", padx=4)
        ttk.Button(btns, text="Save", command=self.save_settings).pack(side="right")
        w.protocol("WM_DELETE_WINDOW", self.close_settings)

    def sync_url_entry(self):
        self.url_entry.configure(state="normal" if self.prov_var.get() == "Custom URL" else "disabled")

    def start_capture(self):
        state.capturing = True
        self.hk_var.set("Press a key or mouse button now…  (Esc to cancel)")

    def on_captured(self, ident):
        if self.settings is None or not self.settings.winfo_exists():
            return
        if ident[0] == "key" and (0x30 <= ident[1] <= 0x5A or ident[1] in (0x08, 0x0D, 0x20)):
            messagebox.showwarning(
                APP_NAME, "That key is used for typing. Pick a mouse side button, "
                          "an F-key, Pause, or Scroll Lock instead.", parent=self.settings)
        else:
            self.pending_hotkey = ({"type": "mouse", "button": ident[1]} if ident[0] == "mouse"
                                   else {"type": "key", "vk": ident[1]})
        self.hk_var.set(describe(self.pending_hotkey))

    def on_capture_cancel(self):
        if self.settings is not None and self.settings.winfo_exists():
            self.hk_var.set(describe(self.pending_hotkey))

    def close_settings(self):
        state.capturing = False
        if self.settings is not None:
            self.settings.destroy()
            self.settings = None

    def save_settings(self):
        cfg["hotkey"] = self.pending_hotkey
        cfg["provider"] = self.prov_var.get()
        cfg["custom_url"] = self.url_var.get()
        cfg["autostart"] = self.auto_var.get()
        cfg["pause_in_fullscreen"] = self.fs_var.get()
        cfg["auto_paste"] = self.paste_var.get()
        try:
            cfg["paste_delay"] = float(self.delay_var.get())
        except Exception:
            pass
        save_config(cfg)
        set_autostart(cfg["autostart"])
        self.close_settings()
        self.notify(f"Ready. Press: {describe(cfg['hotkey'])}")


def main():
    mutex = kernel32.CreateMutexW(None, False, "AISnipSingleInstance")  # noqa: F841
    if kernel32.GetLastError() == 183:  # already running
        sys.exit(0)
    App().run()


if __name__ == "__main__":
    main()
