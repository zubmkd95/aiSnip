"""
AI Snip (Windows) - press one key or a mouse side button, drag-select part of
your screen, and the snip is copied and pasted into the AI chat you choose.

Runs quietly in the system tray, can start with Windows, and steps aside
while a full-screen app (game, F11 video, etc.) is in the foreground.
"""

# ============================================================================
# 1. IMPORTS
# "import" loads code that other people (or Python itself) already wrote,
# so we don't have to write everything from scratch.
# ============================================================================
import ctypes          # lets Python talk to Windows' built-in functions
import io              # lets us treat memory like a file (for image data)
import json            # reads/writes settings in a simple text format
import os              # file paths and environment info
import queue           # a safe "mailbox" for passing messages between threads
import sys             # info about how the program was started
import time            # timing and waiting
import tkinter as tk   # builds windows and buttons (comes with Python)
import webbrowser      # opens web pages in your default browser
import winreg          # reads/writes the Windows registry (used for auto-start)
from ctypes import wintypes        # Windows data types (like window handles)
from tkinter import messagebox, ttk  # popup boxes and nicer-looking widgets

import pystray         # puts an icon in the system tray (near the clock)
import win32clipboard  # lets us put an image on the Windows clipboard
from PIL import Image, ImageDraw, ImageGrab, ImageTk  # Pillow: images + screenshots
from pynput import keyboard, mouse  # watches keys and mouse buttons globally

# ============================================================================
# 2. DPI SETTING
# On high-resolution screens Windows can "scale" apps and make coordinates
# wrong. This tells Windows "I'll handle real pixels myself", so our
# screenshot lines up exactly with what you see.
# "try/except" means: try this, and if it fails, don't crash - do the backup.
# ============================================================================
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

# ============================================================================
# 3. CONSTANTS (values that never change while the program runs)
# By convention, CAPITAL_LETTERS means "this is a constant".
# ============================================================================
APP_NAME = "AI Snip"
ORANGE = "#D97757"  # selection border colour (Claude orange)

# Where the settings file lives: C:\Users\you\AppData\Roaming\AISnip\config.json
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "AISnip")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

# The registry location Windows checks for programs to start at login
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

# A "dictionary": each name points to a value.
# Here: AI name -> (web address, word we expect in the browser window title)
PROVIDERS = {
    "Claude": ("https://claude.ai/new", "Claude"),
    "ChatGPT": ("https://chatgpt.com/", "ChatGPT"),
    "Gemini": ("https://gemini.google.com/app", "Gemini"),
    "Microsoft Copilot": ("https://copilot.microsoft.com/", "Copilot"),
    "Perplexity": ("https://www.perplexity.ai/", "Perplexity"),
    "Custom URL": ("", ""),
}

# The settings a brand-new user starts with
DEFAULTS = {
    "provider": "Claude",
    "custom_url": "",
    "hotkey": {"type": "mouse", "button": "x2"},  # x2 = the "Forward" side button
    "autostart": True,
    "pause_in_fullscreen": True,
    "auto_paste": True,
    "paste_delay": 2.5,
    "reuse_open_chat": True,  # paste into a chat that's already open
}

# Friendly names to show on screen for each mouse button
MOUSE_NAMES = {
    "x1": "Mouse Back button (side)",
    "x2": "Mouse Forward button (side)",
    "middle": "Middle mouse button",
}

# Programs we treat as "a browser" when looking for a chat that is already open
BROWSER_EXES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
                "opera.exe", "vivaldi.exe"}

# Shortcuts to Windows' built-in function libraries
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


# ============================================================================
# 4. SETTINGS: load, save, and auto-start
# "def" creates a function: a named block of code you can run whenever needed.
# ============================================================================
def load_config():
    # Start from the defaults (json trick = make a fully separate copy)
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        # Read the saved settings file and layer them on top of the defaults
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass  # no file yet (first run) - just use the defaults
    return cfg


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)  # make the folder if it's missing
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)  # write settings as readable text


def autostart_command():
    # The exact command Windows should run at login to start this app
    if getattr(sys, "frozen", False):
        # Running as the packaged .exe: just run that file
        return f'"{sys.executable}"'
    # Running as a .py script: use pythonw.exe (Python without a black console window)
    py = sys.executable
    if py.lower().endswith("python.exe"):
        py = py[:-10] + "pythonw.exe"
    return f'"{py}" "{os.path.abspath(__file__)}"'


def set_autostart(enabled):
    # Add or remove this app from the list of programs that start with Windows
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE)
        if enabled:
            winreg.SetValueEx(key, "AISnip", 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, "AISnip")
            except FileNotFoundError:
                pass  # it wasn't in the list, so nothing to remove
        winreg.CloseKey(key)
    except Exception:
        pass


# ============================================================================
# 5. WINDOWS HELPERS
# Small tools that ask Windows questions (what window is active? etc.)
# ============================================================================

# A "class" is a blueprint. These two describe data shapes Windows uses.
class RECT(ctypes.Structure):
    # A rectangle: positions of the left, top, right and bottom edges
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class MONITORINFO(ctypes.Structure):
    # Info about one monitor, including its full screen rectangle
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


# Tell Python what kind of inputs/outputs each Windows function uses,
# so numbers and handles are passed correctly on 64-bit Windows.
user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def foreground_is_fullscreen():
    """True if the active window covers its whole monitor (games, F11 video...)."""
    try:
        hwnd = user32.GetForegroundWindow()  # the window you're using right now
        if not hwnd:
            return False
        # Ignore the desktop and taskbar - they cover the screen but aren't "apps"
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return False
        # Get the window's size and the size of the monitor it's on
        rect = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        mon = user32.MonitorFromWindow(hwnd, 2)  # 2 = "nearest monitor"
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(mon, ctypes.byref(info))
        m = info.rcMonitor
        # Full screen = the window is at least as big as the whole monitor
        return (rect.left <= m.left and rect.top <= m.top
                and rect.right >= m.right and rect.bottom >= m.bottom)
    except Exception:
        return False  # if anything goes wrong, assume "not full screen"


def foreground_title():
    # The title text of the active window (e.g. "Claude - Google Chrome")
    try:
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(user32.GetForegroundWindow(), buf, 512)
        return buf.value
    except Exception:
        return ""


# Describes the kind of function Windows calls once for every open window
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]


def window_program(hwnd):
    # Name of the program that owns a window, e.g. "chrome.exe"
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # 0x1000 = read-only info
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        size = wintypes.DWORD(520)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def find_chat_window(keyword):
    # Windows lists windows front-most first, so the first match is the one
    # you used most recently. We keep the first browser window whose title
    # contains the keyword (e.g. "Claude").
    found = []

    def check(hwnd, lparam):
        # Called once per window. Return True to keep looking, False to stop.
        if user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buf, 512)
            if keyword.lower() in buf.value.lower() and window_program(hwnd) in BROWSER_EXES:
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(EnumWindowsProc(check), 0)
    return found[0] if found else None


def focus_window(hwnd):
    # Bring a window to the front (un-minimising it first if needed)
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # 9 = restore
    user32.SetForegroundWindow(hwnd)
    if user32.GetForegroundWindow() != hwnd:
        # Windows sometimes refuses; a quick tap of the Alt key unlocks it
        user32.keybd_event(0x12, 0, 0, 0)  # Alt down
        user32.keybd_event(0x12, 0, 2, 0)  # Alt up
        user32.SetForegroundWindow(hwnd)


def virtual_screen_origin():
    # Top-left corner of the combined area of ALL monitors.
    # It can be negative if you have a monitor to the left of your main one.
    return user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)


def key_name(vk):
    # Turn a key's number code ("vk") into a readable name like "F8"
    sc = user32.MapVirtualKeyW(vk, 0)
    buf = ctypes.create_unicode_buffer(64)
    if sc and user32.GetKeyNameTextW(sc << 16, buf, 64):
        return buf.value
    return f"Key {vk}"


def describe(hk):
    # Turn the saved trigger setting into text we can show the user
    if hk["type"] == "mouse":
        return MOUSE_NAMES.get(hk["button"], hk["button"])
    return key_name(hk["vk"])


def copy_image(img):
    # Put the picture on the clipboard in two formats, so more apps accept it
    bmp = io.BytesIO()           # BytesIO = a "file" that lives in memory
    img.save(bmp, "BMP")
    dib = bmp.getvalue()[14:]    # cut off the 14-byte BMP header to get raw bitmap data
    png = io.BytesIO()
    img.save(png, "PNG")
    png_fmt = win32clipboard.RegisterClipboardFormat("PNG")
    # The clipboard can be busy (another app using it), so retry up to 20 times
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
        win32clipboard.CloseClipboard()  # "finally" always runs, even after an error


def make_icon():
    # Draw the tray icon ourselves: an orange square with white "selection corners"
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((4, 4, 60, 60), radius=14, fill=ORANGE)
    # Each tuple is (corner x, corner y, direction x, direction y)
    for x, y, dx, dy in ((16, 16, 1, 1), (48, 16, -1, 1), (16, 48, 1, -1), (48, 48, -1, -1)):
        d.line((x, y, x + 14 * dx, y), fill="white", width=4)  # horizontal bar
        d.line((x, y, x, y + 14 * dy), fill="white", width=4)  # vertical bar
    return im


# ============================================================================
# 6. GLOBAL TRIGGER: watching your mouse and keyboard
# "Hooks" let us hear button presses even when another app is in front.
# ============================================================================

# Holds the app's current status, shared by all the code below
class State:
    capturing = False   # setup is waiting for the user to press a trigger
    busy = False        # selection overlay is open
    paused = False
    swallow = set()     # buttons whose "down" we blocked; block the "up" too


state = State()          # make one copy of the status
cfg = load_config()      # the user's settings, loaded at startup
cmd_q = queue.Queue()    # mailbox: hooks drop messages here, the main window reads them
hooks = {}               # will hold the mouse and keyboard listeners


def hotkey_ident():
    # Turn the saved trigger into a simple ID like ("mouse", "x2") or ("key", 119)
    hk = cfg["hotkey"]
    return ("mouse", hk["button"]) if hk["type"] == "mouse" else ("key", hk["vk"])


def handle(ident, down, listener):
    """Runs inside the low-level hook: keep it fast, never block."""
    # "down" is True when a button is pressed, False when it's released.

    # --- Releasing a button we already blocked: block the release too ---
    if not down:
        if ident in state.swallow:
            state.swallow.discard(ident)
            listener.suppress_event()  # stops Windows from seeing this event
        return

    # --- Setup is listening for a new trigger: grab whatever was pressed ---
    if state.capturing:
        state.capturing = False
        state.swallow.add(ident)
        # Esc means "cancel"; anything else is the new trigger
        cmd_q.put(("capture_cancel",) if ident == ("key", 0x1B) else ("captured", ident))
        listener.suppress_event()

    # --- From here on: normal use. Ignore buttons that aren't our trigger ---
    if ident != hotkey_ident():
        return
    if ident in state.swallow:          # key auto-repeat
        listener.suppress_event()
    if state.paused:
        return                           # paused from the tray: button works normally
    if state.busy:                       # overlay is open: hotkey closes it
        state.swallow.add(ident)
        cmd_q.put(("cancel_snip",))
        listener.suppress_event()
    if cfg["pause_in_fullscreen"] and foreground_is_fullscreen():
        return                           # let the app have its normal button
    # All checks passed: start a snip
    state.swallow.add(ident)
    cmd_q.put(("snip",))                 # drop a "snip" message in the mailbox
    listener.suppress_event()


def mouse_filter(msg, data):
    # Windows calls this for every mouse event. "msg" says what happened.
    # 0x207/0x208 = middle button down/up, 0x20B/0x20C = side button down/up
    if msg not in (0x207, 0x208, 0x20B, 0x20C) or (data.flags & 1):
        return False  # not a button we care about (or a fake click made by software)
    if msg in (0x207, 0x208):
        btn = "middle"
    else:
        # For side buttons, the top half of mouseData says which one: 1=Back, 2=Forward
        hi = (data.mouseData >> 16) & 0xFFFF
        btn = {1: "x1", 2: "x2"}.get(hi)
        if btn is None:
            return False
    handle(("mouse", btn), msg in (0x207, 0x20B), hooks["m"])
    return False


def key_filter(msg, data):
    # Same idea as mouse_filter, but for keyboard keys
    # 0x100/0x104 = key down, 0x101/0x105 = key up; flag 0x10 = fake key press
    if msg not in (0x100, 0x101, 0x104, 0x105) or (data.flags & 0x10):
        return False
    handle(("key", data.vkCode), msg in (0x100, 0x104), hooks["k"])
    return False


# ============================================================================
# 7. THE SELECTION OVERLAY (the dimmed screen where you drag a box)
# ============================================================================
class Overlay:
    # __init__ runs automatically when we create an Overlay. It builds the screen.
    def __init__(self, root, img, origin, on_done):
        self.img, self.on_done, self.start = img, on_done, None
        self.done = False   # makes sure we only finish once
        vx, vy = origin
        self.W, self.H = img.size

        # A borderless window, always on top, covering every monitor
        t = self.top = tk.Toplevel(root)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.geometry(f"{self.W}x{self.H}+{vx}+{vy}")

        # A canvas is a drawing board. We put the frozen screenshot on it.
        c = self.c = tk.Canvas(t, width=self.W, height=self.H, bd=0,
                               highlightthickness=0, cursor="crosshair")
        c.pack()
        self.photo = ImageTk.PhotoImage(img)
        c.create_image(0, 0, image=self.photo, anchor="nw")

        # Four see-through black rectangles dim everything OUTSIDE your selection.
        # At first, the first one covers the whole screen and the others are empty.
        dim = dict(fill="black", stipple="gray50", outline="")
        self.dims = [c.create_rectangle(0, 0, self.W, self.H, **dim)]
        self.dims += [c.create_rectangle(0, 0, 0, 0, **dim) for _ in range(3)]
        # The orange border (hidden until you start dragging)
        self.border = c.create_rectangle(0, 0, 0, 0, outline=ORANGE, width=3, state="hidden")

        # A small hint label that appears next to your mouse pointer
        px, py = root.winfo_pointerx() - vx, root.winfo_pointery() - vy
        self.hint = [c.create_rectangle(0, 0, 0, 0, fill="#222", outline=""),
                     c.create_text(px + 18, py + 22,
                                   text="Drag to select  ·  press your trigger again or Esc to cancel",
                                   fill="white", anchor="w", font=("Segoe UI", 10))]
        x0, y0, x1, y1 = c.bbox(self.hint[1])
        c.coords(self.hint[0], x0 - 6, y0 - 4, x1 + 6, y1 + 4)  # dark box behind the text

        # "bind" connects a user action to a function that handles it
        c.bind("<ButtonPress-1>", self.press)      # left button pressed
        c.bind("<B1-Motion>", self.drag)           # mouse moves while left is held
        c.bind("<ButtonRelease-1>", self.release)  # left button released
        for seq in ("<Escape>", "<ButtonPress-3>"):  # Esc key or right-click
            t.bind(seq, lambda e: self.finish(None))  # cancel
        t.focus_force()  # make sure this window receives the keyboard

    def press(self, e):
        # You pressed the left button: remember where the box starts
        self.start = (e.x, e.y)
        for h in self.hint:
            self.c.delete(h)  # remove the hint label
        self.c.itemconfigure(self.border, state="normal")  # show the orange border
        self.drag(e)

    def drag(self, e):
        # Called as you move the mouse: redraw the box and the dimmed areas
        if not self.start:
            return
        x0, x1 = sorted((self.start[0], e.x))  # sorted() so it works dragging any direction
        y0, y1 = sorted((self.start[1], e.y))
        c, W, H = self.c, self.W, self.H
        c.coords(self.dims[0], 0, 0, W, y0)    # dim strip above the box
        c.coords(self.dims[1], 0, y1, W, H)    # dim strip below
        c.coords(self.dims[2], 0, y0, x0, y1)  # dim strip on the left
        c.coords(self.dims[3], x1, y0, W, y1)  # dim strip on the right
        c.coords(self.border, x0, y0, x1, y1)  # the orange border

    def release(self, e):
        # You let go of the button: crop the picture to your box
        if not self.start:
            return
        x0, x1 = sorted((self.start[0], e.x))
        y0, y1 = sorted((self.start[1], e.y))
        if x1 - x0 < 5 or y1 - y0 < 5:
            self.finish(None)  # box too small (accidental click) - cancel
        else:
            self.finish(self.img.crop((x0, y0, x1, y1)))

    def finish(self, result):
        # Close the overlay and hand back the cropped image (or None if cancelled)
        if self.done:
            return
        self.done = True
        self.top.destroy()
        self.on_done(result)


# ============================================================================
# 8. THE APP ITSELF (ties everything together)
# ============================================================================
class App:
    def __init__(self):
        # Is this the very first time the app has run?
        first_run = not os.path.exists(CONFIG_PATH)

        # Tkinter needs one main window. We hide it - only the pop-ups show.
        self.root = tk.Tk()
        self.root.withdraw()
        self.settings = None
        self.overlay = None
        self.pending_hotkey = None

        # Create the tray icon and its right-click menu.
        # "lambda" is a tiny one-line function. Each menu item drops a message
        # in the mailbox, and the main loop (poll) carries it out.
        self.icon = pystray.Icon(APP_NAME, make_icon(), APP_NAME, menu=pystray.Menu(
            pystray.MenuItem("Snip now", lambda: cmd_q.put(("snip",)), default=True),
            pystray.MenuItem("Settings…", lambda: cmd_q.put(("settings",))),
            pystray.MenuItem("Pause", lambda: cmd_q.put(("pause",)),
                             checked=lambda item: state.paused),
            pystray.MenuItem("Quit", lambda: cmd_q.put(("quit",))),
        ))
        self.icon.run_detached()  # run the tray icon in the background

        # Start listening to the mouse and keyboard
        hooks["m"] = mouse.Listener(win32_event_filter=mouse_filter)
        hooks["k"] = keyboard.Listener(win32_event_filter=key_filter)
        hooks["m"].start()
        hooks["k"].start()
        self.kb = keyboard.Controller()  # lets us "type" Ctrl+V later

        # Every 100 ms, check the mailbox for new messages
        self.root.after(100, self.poll)
        if first_run:
            # First launch: save defaults, set up auto-start, show the setup window
            save_config(cfg)
            set_autostart(cfg["autostart"])
            self.on_settings()

    def run(self):
        self.root.mainloop()  # keeps the app alive and responsive

    def poll(self):
        # Read every message in the mailbox and run the matching "on_..." function.
        # For example the message ("snip",) runs self.on_snip().
        try:
            while True:
                cmd = cmd_q.get_nowait()
                getattr(self, "on_" + cmd[0])(*cmd[1:])
        except queue.Empty:
            pass  # mailbox is empty - nothing to do
        self.root.after(100, self.poll)  # schedule the next check

    def notify(self, msg):
        # Show a small pop-up message from the tray icon
        try:
            self.icon.notify(msg, APP_NAME)
        except Exception:
            pass

    # ---- the snip flow ----------------------------------------------------
    def on_snip(self):
        if state.busy:
            return  # a snip is already in progress
        state.busy = True
        try:
            # Take a screenshot of ALL monitors, then show the selection overlay
            img = ImageGrab.grab(all_screens=True).convert("RGB")
            self.overlay = Overlay(self.root, img, virtual_screen_origin(), self.snip_done)
        except Exception as e:
            state.busy = False
            self.notify(f"Couldn't capture the screen: {e}")

    def on_cancel_snip(self):
        # The trigger was pressed again while the overlay is open: close it
        if self.overlay is not None:
            self.overlay.finish(None)

    def snip_done(self, img):
        # Called when the overlay closes. img is the crop, or None if cancelled.
        state.busy = False
        self.overlay = None
        if img is not None:
            self.deliver(img)

    def target(self):
        # Which web address should we open for the chosen AI?
        name = cfg["provider"]
        if name == "Custom URL":
            return cfg["custom_url"].strip(), ""
        return PROVIDERS.get(name, PROVIDERS["Claude"])

    def deliver(self, img):
        # Copy the snip, open the chat, and (optionally) paste
        try:
            copy_image(img)
        except Exception as e:
            self.notify(f"Couldn't copy the snip: {e}")
            return
        url, keyword = self.target()
        # Is this chat already open in a browser? If so, use that window
        # instead of opening a new tab. (Custom URLs have no keyword, so skip.)
        if cfg["reuse_open_chat"] and keyword:
            hwnd = find_chat_window(keyword)
            if hwnd:
                focus_window(hwnd)
                if cfg["auto_paste"]:
                    self.root.after(500, self.paste)  # short wait for it to come forward
                else:
                    self.notify("Snip copied. Press Ctrl+V in the chat.")
                return
        if not url:
            self.notify("Snip copied to the clipboard. Set a chat in Settings to open it automatically.")
            return
        webbrowser.open(url)
        if cfg["auto_paste"]:
            self.wait_then_paste(keyword, time.time())
        else:
            self.notify("Snip copied. Press Ctrl+V in the chat.")

    def paste(self):
        # Press and release Ctrl+V, just like typing it yourself
        k = self.kb
        k.press(keyboard.Key.ctrl)
        k.press("v")
        k.release("v")
        k.release(keyboard.Key.ctrl)

    def wait_then_paste(self, keyword, t0):
        # Wait for the chat page to load, then press Ctrl+V.
        # t0 = the time we opened the page; elapsed = seconds since then.
        elapsed = time.time() - t0
        # Is the browser window in front, and does its title match the chosen AI?
        title_ok = (not keyword) or keyword.lower() in foreground_title().lower()
        if elapsed >= cfg["paste_delay"] and title_ok:
            self.paste()  # ready: press Ctrl+V
        elif elapsed > 15:
            # Gave up waiting - the snip is still on the clipboard
            self.notify("Couldn't find the chat window. The snip is on your clipboard: press Ctrl+V.")
        else:
            # Not ready yet: check again in 250 ms
            self.root.after(250, self.wait_then_paste, keyword, t0)

    # ---- tray menu commands ----------------------------------------------
    def on_pause(self):
        state.paused = not state.paused  # flip between paused and not paused
        self.icon.update_menu()

    def on_quit(self):
        for h in hooks.values():
            h.stop()  # stop listening to mouse/keyboard
        self.icon.stop()
        self.root.destroy()

    # ---- settings / setup window -----------------------------------------
    def on_settings(self):
        # If the window is already open, just bring it to the front
        if self.settings is not None and self.settings.winfo_exists():
            self.settings.lift()
            return
        w = self.settings = tk.Toplevel(self.root)
        w.title(f"{APP_NAME} – Setup")
        w.resizable(False, False)
        w.attributes("-topmost", True)
        self.pending_hotkey = dict(cfg["hotkey"])  # a copy we can change, then save
        pad = dict(padx=12, pady=6)  # shared spacing for the widgets below

        # Section 1: the trigger. ".grid(row, column)" places widgets in a table layout.
        ttk.Label(w, text="1. Trigger (one key or mouse side button)",
                  font=("Segoe UI", 10, "bold")).grid(row=0, column=0, columnspan=2, sticky="w", **pad)
        self.hk_var = tk.StringVar(value=describe(self.pending_hotkey))
        ttk.Label(w, textvariable=self.hk_var, width=34).grid(row=1, column=0, sticky="w", **pad)
        ttk.Button(w, text="Change…", command=self.start_capture).grid(row=1, column=1, **pad)

        # Section 2: which AI to use (a dropdown, plus a box for a custom URL)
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

        # Section 3: on/off options. Each "Var" remembers the current value.
        ttk.Label(w, text="3. Options",
                  font=("Segoe UI", 10, "bold")).grid(row=5, column=0, columnspan=2, sticky="w", **pad)
        self.auto_var = tk.BooleanVar(value=cfg["autostart"])
        self.fs_var = tk.BooleanVar(value=cfg["pause_in_fullscreen"])
        self.paste_var = tk.BooleanVar(value=cfg["auto_paste"])
        self.reuse_var = tk.BooleanVar(value=cfg["reuse_open_chat"])
        self.delay_var = tk.DoubleVar(value=cfg["paste_delay"])
        ttk.Checkbutton(w, text="Start with Windows", variable=self.auto_var).grid(
            row=6, column=0, columnspan=2, sticky="w", padx=12)
        ttk.Checkbutton(w, text="Step aside while a full-screen app is active",
                        variable=self.fs_var).grid(row=7, column=0, columnspan=2, sticky="w", padx=12)
        ttk.Checkbutton(w, text="Paste the snip into the chat automatically",
                        variable=self.paste_var).grid(row=8, column=0, columnspan=2, sticky="w", padx=12)
        ttk.Checkbutton(w, text="Use a chat that's already open (most recent one)",
                        variable=self.reuse_var).grid(row=9, column=0, columnspan=2, sticky="w", padx=12)
        row = ttk.Frame(w)  # a Frame is a box that groups widgets together
        row.grid(row=10, column=0, columnspan=2, sticky="w", padx=12, pady=4)
        ttk.Label(row, text="Wait for the page to load (seconds):").pack(side="left")
        ttk.Spinbox(row, from_=1, to=10, increment=0.5, width=5,
                    textvariable=self.delay_var).pack(side="left", padx=6)

        # Save and Cancel buttons
        btns = ttk.Frame(w)
        btns.grid(row=11, column=0, columnspan=2, sticky="e", padx=12, pady=12)
        ttk.Button(btns, text="Cancel", command=self.close_settings).pack(side="right", padx=4)
        ttk.Button(btns, text="Save", command=self.save_settings).pack(side="right")
        w.protocol("WM_DELETE_WINDOW", self.close_settings)  # the X button = Cancel

    def sync_url_entry(self):
        # The custom URL box only works when "Custom URL" is selected
        self.url_entry.configure(state="normal" if self.prov_var.get() == "Custom URL" else "disabled")

    def start_capture(self):
        # "Change…" was clicked: the hook will grab the very next key/button pressed
        state.capturing = True
        self.hk_var.set("Press a key or mouse button now…  (Esc to cancel)")

    def on_captured(self, ident):
        # The hook caught a button press while we were waiting for a new trigger
        if self.settings is None or not self.settings.winfo_exists():
            return
        # Reject letters, digits, Backspace, Enter and Space - you'd lose them for typing
        if ident[0] == "key" and (0x30 <= ident[1] <= 0x5A or ident[1] in (0x08, 0x0D, 0x20)):
            messagebox.showwarning(
                APP_NAME, "That key is used for typing. Pick a mouse side button, "
                          "an F-key, Pause, or Scroll Lock instead.", parent=self.settings)
        else:
            self.pending_hotkey = ({"type": "mouse", "button": ident[1]} if ident[0] == "mouse"
                                   else {"type": "key", "vk": ident[1]})
        self.hk_var.set(describe(self.pending_hotkey))

    def on_capture_cancel(self):
        # Esc was pressed while choosing a trigger: show the old one again
        if self.settings is not None and self.settings.winfo_exists():
            self.hk_var.set(describe(self.pending_hotkey))

    def close_settings(self):
        state.capturing = False
        if self.settings is not None:
            self.settings.destroy()
            self.settings = None

    def save_settings(self):
        # Copy everything from the window into cfg, then save it to disk
        cfg["hotkey"] = self.pending_hotkey
        cfg["provider"] = self.prov_var.get()
        cfg["custom_url"] = self.url_var.get()
        cfg["autostart"] = self.auto_var.get()
        cfg["pause_in_fullscreen"] = self.fs_var.get()
        cfg["auto_paste"] = self.paste_var.get()
        cfg["reuse_open_chat"] = self.reuse_var.get()
        try:
            cfg["paste_delay"] = float(self.delay_var.get())
        except Exception:
            pass  # if the box has junk in it, keep the old value
        save_config(cfg)
        set_autostart(cfg["autostart"])
        self.close_settings()
        self.notify(f"Ready. Press: {describe(cfg['hotkey'])}")


# ============================================================================
# 9. START THE PROGRAM
# ============================================================================
def main():
    # Make sure only ONE copy of the app runs at a time (a "mutex" is a Windows lock)
    mutex = kernel32.CreateMutexW(None, False, "AISnipSingleInstance")  # noqa: F841
    if kernel32.GetLastError() == 183:  # 183 = "this lock already exists"
        sys.exit(0)                     # another copy is running, so quit quietly
    App().run()


# This line means "only run main() if this file was started directly"
if __name__ == "__main__":
    main()
