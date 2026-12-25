# Skyglass

A fast, lightweight Windows desktop AI companion supporting **Google Gemini, OpenAI, Anthropic Claude, OpenRouter, Groq, Ollama (local), and any OpenAI-compatible server** — with a clean floating pop-up HUD, compact Voice Pill, click-through screen guidance, two Voice Modes, instant local app/hotkey fast-path, and warm persistent PowerShell. Runs silently in the background with no console window.

## Requirements

- **Windows 10 (2004+) or Windows 11** *(macOS and Linux are not supported yet — relies on Win32 capture exclusion, `pywin32`, DPAPI, and PowerShell).*
- **Python 3.10+** with **Add python.exe to PATH** checked.
- Microphone & speakers are optional (typed control and screen Q&A work without them). Natural Edge neural voices require internet and fall back automatically to Windows SAPI when offline.

## Quick Start (Windows)

1. **Install Python 3.10+** from [python.org](https://www.python.org/downloads/) (check **Add python.exe to PATH**).
2. **Install / update libraries** — double-click [`install.bat`](install.bat).
3. **Start Skyglass** — double-click [`start.bat`](start.bat) (or [`Skyglass.vbs`](Skyglass.vbs) for zero command-prompt flash).
4. **Choose your AI provider** — click the top-left status badge (or `⚙` Settings), pick a provider (**Google Gemini**, **OpenAI**, **Anthropic Claude**, **OpenRouter**, **Groq**, **Ollama (Local)**, or **Custom OpenAI-compatible**), paste your API key (or leave blank for local Ollama / LM Studio), click **Test Key & Discover Models**, then **Save Settings**.
5. **Close Skyglass** — double-click [`stop.bat`](stop.bat), or right-click the system tray icon → **Quit Skyglass**.

### Launcher Files Explained

| File | What it does |
|---|---|
| `install.bat` | Checks Python 3.10+, upgrades `pip`, installs/updates every package in `requirements.txt`, and verifies imports (including `soundfile` MP3 decoding). |
| `start.bat` | Launches Skyglass silently in the background via `pythonw.exe`. Relaunching while already running simply pops up the existing window (single-instance). |
| `Skyglass.vbs` | Same as `start.bat`, with no brief command-prompt window flash. |
| `run.bat` | Compatibility wrapper that simply calls `start.bat`. |
| `stop.bat` | Finds and stops any running Skyglass background process (`pythonw.exe` / `python.exe`). |

Optional CLI flags for `main.py` / `start.bat`: `--background` (start hidden in tray), `--voice` (start Quick Voice Command), `--live` (start Live Voice Mode).

---

## Supported AI Providers & Feature Matrix

Choose your provider in **Settings → AI Provider & API Key**. Every saved key is stored separately and encrypted locally with Windows DPAPI. You can also keep a **Google Gemini** key saved alongside another provider so **Live Voice** still works seamlessly. All non-Gemini providers use lightweight `httpx` SSE streaming with no extra heavy SDKs.

| Provider | Vision & PC Control (`Do`/`Guide`/`Ask`) | Streaming Tools | Model Discovery | Quick Voice (`Speak`) | Live Voice (`Live`) | API Key Required |
|---|---|---|---|---|---|---|
| **Google Gemini** | Yes | Yes | Yes | Yes (native audio + screen) | Yes (Gemini Live API) | Yes (`GEMINI_API_KEY`) |
| **OpenAI** | Yes | Yes | Yes | Yes (`whisper-1`) | Uses saved Gemini key if set | Yes (`OPENAI_API_KEY`) |
| **Anthropic Claude** | Yes | Yes | Yes | No native STT endpoint | Uses saved Gemini key if set | Yes (`ANTHROPIC_API_KEY`) |
| **OpenRouter** | Yes (vision models) | Yes | Yes | No native STT endpoint | Uses saved Gemini key if set | Yes (`OPENROUTER_API_KEY`) |
| **Groq** | Yes (vision models) | Yes | Yes | Yes (`whisper-large-v3-turbo`) | Uses saved Gemini key if set | Yes (`GROQ_API_KEY`) |
| **Ollama (Local)** | Yes (e.g. `qwen2.5vl`) | Yes | Yes | No native STT endpoint | Uses saved Gemini key if set | No (local `http://localhost:11434/v1`) |
| **Custom (OpenAI-compat.)** | Yes (vision+tools model) | Yes | Yes | No native STT endpoint | Uses saved Gemini key if set | Optional (LM Studio, vLLM, etc.) |

---

## Fast App Launching & Instant Local Fast-Path

In **`Do`** mode, single unambiguous typed commands run **locally with zero LLM call** (works across **every** provider):

- **Cached Windows app index** (`skyglass/app_index.py`) — pre-warmed at startup and cached for 5 minutes. Scans your Start Menu shortcuts (`.lnk` / `.appref-ms`), Desktop shortcuts, Registry `App Paths`, `%LOCALAPPDATA%\Programs`, and `PATH`. Normalized + prefix matching resolves names like `open opencode`, `open open code`, `open vscode`, or `open blender` directly without searching menus or waiting on the model.
- **Sites & URLs** — `open youtube`, `gmail`, `github`, `reddit`, `chatgpt`, `whatsapp`, `netflix`, `x`, `google`, or any `https://...` URL.
- **Graceful close** — `close chrome`, `close edge`, `close notepad`, `close paint`, `close vscode`, `close spotify`, `close discord`, `close word`/`excel`/`powerpoint`, etc. (uses `CloseMainWindow()`, so it never force-kills unsaved work).
- **Exact hotkeys & media keys** — `show desktop`, `minimize all`, `switch window`, `new tab`, `close tab`, `screenshot`, `copy`, `paste`, `undo`, `redo`, `save`, `refresh`, `play`/`pause`, `mute`/`unmute`, `volume up`, `volume down`, `next track`, `previous track`.
- **Smart handoff** — Compound or screen-aware prompts (like `"open paint and draw a house"` or `"what's on my screen?"`) skip the fast-path and go straight to your active AI provider using streaming tool calls.

---

## Every Feature: How to Turn On & Stop

| Feature | How to Turn On / Use | How to Turn Off / Stop |
|---|---|---|
| **Pop-up HUD** | Left-click tray icon, press `Ctrl+Space`, or right-click tray → **Open Pop-up HUD** | Click `✕` (hides to tray — keeps running in background), press `Ctrl+Space`, or run `stop.bat` |
| **Floating Pill** | Click `—` in the HUD header, or right-click tray → **Floating Pill** | Click `⌄` on the pill to expand back to the full HUD |
| **Do mode** *(default)* | Click **`Do`** in the top bar (cobalt) or tray → **Mode → Do** *(full PC control + Q&A + pointers)* | Switch to **`Guide`** or **`Ask`** |
| **Guide mode** *(visual coaching)* | Click **`Guide`** in the top bar (emerald) or tray → **Mode → Guide** *(draws rings, boxes, arrows & labels; never clicks)* | Switch back to **`Do`** or **`Ask`**; click **Marks** to clear drawings |
| **Ask mode** *(read-only Q&A)* | Click **`Ask`** in the top bar or tray → **Mode → Ask**. Clicking the **What's on my screen?** quick prompt switches to `Ask` for the current session without overwriting your saved default | Click **`Do`** (or **`Guide`**) in the top bar or tray to leave read-only mode |
| **Typed Agent task** | Type in the input box and press `Enter` or click **`Run →`** (`Up`/`Down` arrows recall prompt history) | Click **`Stop`**, press `Esc` (when focused), or press **`Ctrl+Alt+Shift+X`** globally |
| **Quick Voice Command** | Click **`● Speak`** (or **`Speak`** on the pill), press **`Ctrl+Alt+V`**, or tray → **Voice Command**. Records 16 kHz audio, sends it with a screenshot (native WAV on Gemini, Whisper on OpenAI/Groq), runs actions, and replies aloud | Automatically submits after **1.25 s of silence**; click **`■ Stop Rec`** / **`Send`** or press `Ctrl+Alt+V` to send early; click **`Stop`** / `Ctrl+Alt+Shift+X` to cancel |
| **Live Voice Mode** | Click **`● Live`** (or **`Live`** on the pill), press **`Ctrl+Alt+L`**, or tray → **Live Voice Mode**. Streams continuous mic audio + changed screen frames over the Gemini Live API with barge-in *(works with any active provider as long as a Gemini key is saved)* | Click **`■ End Live`** / **`End`**, press `Ctrl+Alt+L`, click **`Stop`**, or press `Ctrl+Alt+Shift+X` |
| **Mute Mic (Live Voice)** | Click **`Mute`** (appears next to `End Live` while Live is active) | Click **`Unmute`** |
| **Natural Voice replies (Speak)** | On by default using **Microsoft Edge Neural voices** (Aria, Ava, Andrew, Brian, Emma, Guy, Hollie, Oliver, Neerja, Prabhat). Pick & audition with **Preview** in **Settings → Models & Voice → Natural voice (Speak)** | Uncheck **Speak reply aloud in Voice Command mode** in **Settings → Background App & Voice** → **Save Settings** *(stops current speech on **Stop** or new prompt)* |
| **Mouse override** *(off by default)* | Click **`Mouse override: Off`** in the toolbar right below `Do \| Guide \| Ask` (turns cobalt **On**), check **Mouse override (pause on move)** in the tray menu, or check **Pause if I move the mouse** in Settings. Interrupts runs if you move your mouse >220 px from Skyglass's last click | Click **`Mouse override: On`** to turn **Off**, uncheck it in the tray menu, or uncheck it in Settings. *(Off by default so normal mouse movement never disrupts actions.)* |
| **On-screen marks / highlights** | Automatic in **`Guide`** mode or when Skyglass points/highlights in **`Do`** mode | Auto-fades after ~8 s, or click **Marks** in the toolbar / tray → **Clear On-Screen Marks** |
| **Click ripples & screen border** | On by default (`Show click ripples & glowing screen frame` in **Settings → Safety & Behavior**) | Uncheck **Show click ripples & glowing screen frame** → **Save Settings** |
| **Smooth mouse glide** | Off by default (instant cursor snap for max speed) | Check **Smooth mouse glide (slower animations)** in Settings → **Save Settings** |
| **Speed profile (`Lightning` default)** | **Settings → Screen & Speed → Speed profile**: `Lightning` (`MEDIA_RESOLUTION_LOW`, 896 px CV2 JPEG, 1-frame history, minimal thinking, **streaming tool execution**, **instant local app/hotkey fast-path** across all providers, warm Gemini client / `httpx` streaming, warm persistent PowerShell) | Switch to `Turbo`, `Balanced`, or `Deep` → **Save Settings** |
| **Safety confirmation prompts** | **Settings → Safety & Behavior → Prompts**: `Destructive only` *(default — normal PowerShell auto-runs; irreversible commands pause)*, `Strict` *(asks on every PowerShell & overwrite)* | Set **Prompts** to **`Off — never ask (Turbo)`**, or click **`Always allow`** right on a confirmation bar (`Allow once` / `Deny` also available) |
| **Hide Skyglass from screenshots** | On by default (`WDA_EXCLUDEFROMCAPTURE` so the AI never sees or clicks the HUD) | Uncheck **Hide Skyglass from screenshots sent to AI** in Settings → **Save Settings** |
| **Always on top** | On by default | Uncheck **Keep Skyglass always on top** in Settings → **Save Settings** |
| **Start silently in tray** | Check **Start silently in system tray (background mode)** in Settings → **Save Settings** (or pass `--background`) | Uncheck it in Settings → **Save Settings** |
| **Start with Windows** | Check **Launch Skyglass automatically with Windows** in Settings → **Save Settings**, or check **Start with Windows** in the tray menu *(HKCU `Run`, no admin needed)* | Uncheck either checkbox |
| **Desktop shortcut** | Click **Create Desktop Shortcut** in **Settings → Background App & Voice** | Delete `Skyglass.lnk` from your Desktop |
| **Clear chat feed** | Click **Clear chat** in the toolbar | *(One-shot reset back to the welcome screen)* |
| **Emergency stop** | Press **`Ctrl+Alt+Shift+X`** from anywhere, press **`Esc`** when focused on Skyglass, click **`Stop`**, tray → **Emergency Stop**, or flick the cursor to a screen corner `(0, 0)` | Start a new prompt or voice session whenever ready |
| **Quit completely** | — | Double-click **`stop.bat`**, or right-click the tray icon → **Quit Skyglass** |

---

## Global Hotkeys

| Shortcut | Action |
|---|---|
| `Ctrl+Space` | Pop up / hide Skyglass HUD |
| `Ctrl+Alt+V` | Start / send Quick Voice Command |
| `Ctrl+Alt+L` | Start / end Live Voice + screen stream (opens compact pill if hidden) |
| `Ctrl+Alt+Shift+X` | Emergency stop (cancels active run, Live session, recording, and speech) |

---

## Privacy & API Key Security

- **No API keys are stored in this repository.**
- Keys entered in **Settings** are encrypted locally with Windows DPAPI inside `%APPDATA%\Skyglass\config.json` (never committed to Git).
- Setting environment variables (`GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`, or `GROQ_API_KEY`) also works and takes precedence (see [`.env.example`](.env.example)).
- To wipe your saved key locally on your PC:
  ```powershell
  Remove-Item "$env:APPDATA\Skyglass\config.json" -Force
  ```
- Windowless logs are written locally to `%APPDATA%\Skyglass\skyglass.log`.

## Troubleshooting

- **App doesn't appear on launch** — Check `%APPDATA%\Skyglass\skyglass.log` or click the taskbar `^` overflow tray arrow.
- **`Ctrl+Space` doesn't open Skyglass** — Another app (e.g., PowerToys or an IME switcher) may already own `Ctrl+Space`; left-click the Skyglass tray icon instead.
- **Live Voice says it needs a Gemini key** — Switch **Provider → Google Gemini** in Settings once to save a Gemini key alongside your active provider, or use **Speak** (Gemini, OpenAI, or Groq) / typed commands.
- **Quick Voice says no STT endpoint** — Anthropic, OpenRouter, Ollama, and Custom endpoints have no built-in speech-to-text endpoint; switch to Gemini, OpenAI, or Groq for **Speak**, or type your request.
- **Live Voice disconnects or errors** — Use **Quick Voice Command** (`Speak` / `Ctrl+Alt+V`), or click **Test Key & Discover Models** in Settings and choose another Live model.
- **Skyglass says it is in read-only mode** — Check the top mode bar and click **`Do`** (you are in `Ask` mode).
- **Actions stop when you touch the mouse** — Click **`Mouse override: On`** in the toolbar so it reads **`Mouse override: Off`**.

## Optional Smoke Test

```powershell
python tests\smoke_test.py
```
