# AI Snip

Press one key or a mouse side button, drag-select part of your screen, and the snip is pasted straight into the AI chat you use (Claude, ChatGPT, Gemini and more). Windows only.

It works like the screenshot shortcut in the Claude app for Mac, but you choose which AI it sends to.

## Features

- **One-button trigger:** use a mouse side button (Back or Forward), the middle button, or a single key such as F8. The button is blocked from its normal job while AI Snip is active.
- **Drag-select overlay:** the screen freezes and dims, and your selection gets a Claude-orange border. Works across multiple monitors. Press your trigger again, Esc, or right-click to cancel.
- **Pick your AI:** Claude, ChatGPT, Gemini, Microsoft Copilot, Perplexity, or any custom URL.
- **Reuses an open chat:** if your chat is already open in a browser, it jumps to that window (the most recently used one) instead of opening a new tab.
- **Runs quietly in the background:** lives in the system tray, uses almost no CPU, and can start with Windows.
- **Steps aside for full-screen apps:** if a game or F11 video is active, your button works normally.
- **Clipboard only:** snips are copied to the clipboard and never saved as files.

## Install

1. Install [Python 3.10+](https://www.python.org/downloads/) (tick "Add Python to PATH").
2. Download this repo and open a terminal in its folder.
3. Install the requirements:

   ```
   pip install -r requirements.txt
   ```

4. Run it:

   ```
   python ai_snip.py
   ```

### Build a standalone app (optional)

Double-click `build_exe.bat`. When it finishes, your app is at `dist\AISnip.exe`. Move it somewhere permanent (for example `C:\Tools\`) before you run it, because "Start with Windows" remembers its location.

Windows SmartScreen or antivirus may warn about the .exe, since the app uses global mouse and keyboard hooks. Choose **More info**, then **Run anyway**, or run the .py file directly.

## Using it

1. On first launch the setup window opens. Press **Change…**, then press your mouse side button (or a key).
2. Choose your AI and press **Save**.
3. Press your trigger anywhere, drag over what you want, and release. Your browser opens the chat and the snip is pasted in. Type your question and send.

Right-click the orange tray icon (click the ^ arrow near the clock if you don't see it) for **Snip now**, **Settings**, **Pause** and **Quit**.

## Settings

| Setting | What it does |
| --- | --- |
| Trigger | The key or mouse button that starts a snip. |
| AI | Which chat opens. Pick *Custom URL* for any other site. |
| Start with Windows | Launches AI Snip at login. |
| Step aside in full-screen apps | Ignores the trigger while a full-screen app is active. |
| Use a chat that's already open | Pastes into the most recently used browser window showing your chosen AI, instead of opening a new tab. |
| Paste automatically | Presses Ctrl+V once the chat page has loaded. If off, press Ctrl+V yourself. |
| Wait for the page to load | Seconds to wait before pasting. Raise it on a slow connection. |

Settings are stored in `%APPDATA%\AISnip\config.json`.

## How it works

AI Snip takes a screenshot, shows it in a full-screen overlay so you can select a region, and copies the cropped image to the clipboard. It then opens the chat in your default browser, waits until the browser window title shows the right site, and sends Ctrl+V. If the window can't be found within 15 seconds, the snip stays on your clipboard and you get a notification.

## Limitations

- Windows only.
- It works with web chats in a browser, not desktop apps.
- It can only find an open chat when it is the **active tab** of a browser window, because Windows only shows the active tab's title. Chats in background tabs are not detected, so a new tab opens instead.
- Some sites (ChatGPT in particular) may not put their name in the tab title, so an open chat there may not be detected.
- If the cursor isn't in the message box of the chat you jump to, click the box and press Ctrl+V.
- Exclusive full-screen games can't show the overlay, which is why full-screen apps are skipped by default.
- Chat sites change often. If a paste lands in the wrong place, raise the page-load wait or turn off auto-paste.

## Uninstall

Turn off **Start with Windows** in Settings, choose **Quit** from the tray menu, then delete the app and the `%APPDATA%\AISnip` folder.

## Built with

Python, Tkinter, [pynput](https://github.com/moses-palmer/pynput), [pystray](https://github.com/moses-palmer/pystray), Pillow and pywin32.
