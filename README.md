# TeamsMoM

Live Microsoft Teams meeting companion bridged directly to your signed in Antigravity CLI (`agy.exe`). Captures both your microphone (`YOU`) and Windows WASAPI system loopback audio (`TEAMS`), supports English, Hindi, Marathi, and mixed languages, and builds self contained editorial HTML Minutes of Meeting pages with a cross meeting **My open tasks** dashboard.

## Setup on a New Windows Laptop

1. Copy this folder (skip `.venv` and `config.json`).
2. Double click `setup.bat` once. It verifies Python, FFmpeg, and `agy.exe`, creates `.venv`, installs dependencies, and initializes `config.json` in Low CPU mode.
3. Run `teamsmom.bat`, press `S`, and add your **name**, **aliases**, **team glossary**, and **output folder**.

## Launch

```powershell
.\teamsmom.bat
```

Optional flags:

```powershell
.\teamsmom.bat --title "Sprint Standup" --output-dir "D:\Notes\Meetings"
.\teamsmom.bat --from-transcript "path\to\teams_recording.vtt"
```

## Two Transcription Modes (switchable in `S`)

- **Antigravity Audio (Low CPU, default):** Barely touches your laptop CPU (< 1%) during calls. Records lightweight audio, answers live `A` questions from the last ~2.5 minutes on demand, and transcribes + builds the MoM in **one `agy.exe` call** when you press `M`. Great for mixed English, Hindi, Marathi, and any other language.
- **Local Whisper (Offline live):** Runs `faster-whisper` locally with live rolling transcripts and zero raw audio leaving your machine.

## Features

- **My open tasks board** at the top of `index.html`, synced across every meeting page via `localStorage`.
- **Click to replay audio** inside HTML MoM pages when **Keep audio MP3** is enabled (32 kbps speech MP3 saved beside HTML; raw uncompressed `.wav` files auto cleaned after MoM creation).
- **Crash and sleep recovery** detects unfinished recordings on launch and lets you recover the MoM or discard.
- **Teams call reminder** gently nudges you when a Microsoft Teams meeting window is open.
- **Team glossary** in Settings (`S`) keeps colleague names, acronyms, and project codenames accurate.
- **Auto clear after meeting ends** resets the CLI panes, queue, and timer once you click Done or Open on the MoM summary modal.
- **No dash editorial UI** with automatic light/dark theme support, sortable/searchable action items, and one click copy for Teams follow up notes.

## Keyboard Shortcuts

- `R` Start or pause capture (Mic + Teams system audio)
- `A` Focus the live Antigravity bridge chat to ask what you missed
- `M` End the meeting and generate the interactive HTML MoM
- `L` Cycle language mode (`AUTO`, `EN`, `HI`, `MR`)
- `T` Edit meeting title
- `D` Pick microphone and WASAPI loopback devices (includes live **Test Devices** check)
- `S` Open settings (name, aliases, glossary, engine, output folder, replay MP3, Teams reminder)
- `O` Open `index.html` archive and open tasks board
- `X` Manage archive (open or delete saved meetings and rebuild `index.html`)
- `Q` Quit

## Updating Your Office Laptop

This folder is a Git repo with `.venv/`, `config.json`, and `meetings/` ignored. Once pushed to a private remote, pull updates anytime with `git pull` instead of re-copying files.
