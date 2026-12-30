# TeamsMoM

TeamsMoM is a Windows terminal tool that records Microsoft Teams calls locally (both your microphone and system audio), bridges to your signed in [Google Antigravity](https://antigravity.google) CLI (`agy.exe`), and generates self contained interactive HTML Minutes of Meeting pages when the call ends.

It was built for a narrow problem: zoning out during a meeting and walking away unsure what tasks were assigned to you.

## Screenshots

### Live CLI

Dual channel meters (`YOU` and `TEAMS`), live meeting controls, and a side panel to ask Antigravity what you missed mid call.

![TeamsMoM live terminal UI](docs/screenshots/cli.png)

### Meeting Notes Page

Single self contained HTML file per meeting. Light and dark themes follow the OS with a manual override inside Appearance. Assigned tasks stay pinned at the top with checkboxes saved in `localStorage`, timestamps jump to the matching transcript line and seek the replay MP3, and prose follows a strict no dash rule.

![TeamsMoM editorial HTML MoM page](docs/screenshots/mom-page.png)

### Archive and Open Tasks Board

`index.html` aggregates every unchecked `Assigned to you` task across all saved meetings into one board, synced with each individual meeting page.

![TeamsMoM archive and My open tasks board](docs/screenshots/archive-board.png)

## Two Transcription Modes

Switch anytime inside Settings (`S`).

| Mode | CPU load during call | Mid call Q&A (`A`) | End of call MoM (`M`) | Best for |
| :--- | :--- | :--- | :--- | :--- |
| **Antigravity Audio** (default) | Minimal (disk WAV write only, no model loaded) | Snapshots last ~2.5 min to MP3, 1 `agy` call on demand | Compresses to 32 kbps MP3, transcribes and builds MoM in 1 `agy` call (chunked automatically for long calls) | Office laptops without dedicated GPUs, mixed English/Hindi/Marathi or other languages, best speaker naming |
| **Local Whisper** | Moderate (CPU `int8`, capped at half logical cores, max 6 threads) | Uses local rolling transcript text | Sends local text transcript to `agy` (1 call) | Calls where raw audio must stay strictly on the machine |

## Cost and Privacy

* **Local components are free:** Audio capture (`PyAudioWPatch`), local transcription (`faster-whisper`), terminal UI (`textual`), MP3 compression (`ffmpeg`), and HTML archive require no paid APIs.
* **Antigravity usage:** Live Q&A and MoM generation run through your signed in `agy.exe` session using your existing account quota. No separate API key is needed.
* **Audio privacy:** In **Antigravity Audio** mode, compressed audio clips are read by `agy.exe` to transcribe and summarize. Check your workplace recording and AI policy before using it on confidential calls. Use **Local Whisper** mode (or `--from-transcript` with a Teams `.vtt` file) when raw audio cannot leave the device.
* **Nothing is pushed automatically:** Generated meetings, sidecar JSON files, MP3 recordings, and `config.json` stay inside ignored local folders.

## How It Works

```text
Mic (YOU) + WASAPI Loopback (TEAMS)
  -> Non blocking PyAudioWPatch callbacks (single shared PyAudio instance)
  -> FFmpeg libswresample anti aliased 16 kHz mono float32
  -> Either:
       [Antigravity Audio mode] lightweight WAV recorder -> 32 kbps MP3 -> agy.exe
       [Local Whisper mode]     faster-whisper (CPU int8) -> rolling transcript -> agy.exe
  -> JSON schema validation + strict no dash sanitizer (teamsmom/lint.py)
  -> Self contained HTML MoM + JSON sidecar + optional replay MP3 + index.html
```

## Setup on Any Windows Machine

Windows 10 or 11 is required for the root build because system audio capture uses **WASAPI loopback**. For **Apple Silicon macOS (MacBook Air M2, 16 GB)**, use the dedicated [`macos/`](macos/README.md) port (`sounddevice` + BlackHole 2ch + native `osascript` notifications). On Linux, live loopback is not built in, though `--from-transcript` works anywhere Python runs.

### 1. Prerequisites

Install these once:

* **Python 3.10 or newer** (Python 3.11 recommended): `winget install Python.Python.3.11` (or python.org, check **Add Python to PATH**).
* **FFmpeg** (needed for 32 kbps MP3 compression and HTML audio replay): `winget install Gyan.FFmpeg`.
* **Google Antigravity CLI (`agy`)**: install from [antigravity.google](https://antigravity.google), then sign in once:

```powershell
agy login
agy models
```

Confirm `agy models` prints your available models (TeamsMoM automatically picks the newest available model on `medium` effort when `model_preference` is set to `latest`).

### 2. Clone the Repository

```powershell
git clone https://github.com/MetriSomesh/teamsmom.git
cd teamsmom
```

### 3. Install Dependencies

**Option A (one step script):**

Double click `setup.bat` or run:

```powershell
.\setup.bat
```

It checks Python, FFmpeg, and `agy.exe`, creates `.venv`, installs dependencies, and copies `config.example.json` to `config.json`.

**Option B (manual install):**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
copy config.example.json config.json
```

### 4. First Run Configuration

Launch the CLI:

```powershell
.\teamsmom.bat
```

Press **`S`** to open Settings and fill in:

1. **Your name** and any **aliases** (used to populate the pinned **Assigned to you** checklist).
2. **Team glossary** (colleague names, acronyms, product codenames so transcripts spell them correctly).
3. **Output folder** for saved HTML MoM pages and `index.html`.
4. **Transcription engine** (`Antigravity Audio` for low CPU load, or `Local Whisper` for offline live transcript).
5. **Keep audio MP3 for replay** (saves a compact 32 kbps MP3 beside each HTML page) and **Teams call reminder**.

Then press **`D`** to pick your exact **Microphone** and **WASAPI Loopback** device, and click **Test Devices** to confirm both channels open and show signal levels before joining a call.

### 5. Updating Later on Another Machine

If you cloned with Git, pull updates without touching your local settings or recordings (`.venv/`, `config.json`, and `meetings/` are gitignored):

```powershell
git pull
.\.venv\Scripts\python.exe -m pip install -e .
```

### Note for Integrated GPU / Office Laptops

Default settings already target CPU only laptops (for example Intel i5 11th gen, 16 GB RAM, integrated graphics). In **Antigravity Audio** mode, recording uses under 1 percent CPU and leaves Microsoft Teams responsive. In **Local Whisper** mode, threads are capped automatically at `max(2, min(6, cpu_count // 2))` using `int8` quantization; `small` (~480 MB download) keeps up live comfortably, and `large-v3-turbo` improves mixed Hindi/Marathi accuracy at higher latency.

## Usage

### Interactive Live CLI

```powershell
.\teamsmom.bat
.\teamsmom.bat --title "Sprint Standup" --output-dir "D:\Notes\Meetings"
```

### Generate MoM From an Existing Transcript (No Recording)

Supports Microsoft Teams `.vtt`, TeamsMoM `.jsonl`, or plain `.txt` files:

```powershell
.\teamsmom.bat --from-transcript "path\to\meeting.vtt" --title "Design Review"
```

Add `--no-browser` to skip opening the generated HTML file automatically.

### Keyboard Shortcuts

| Key | Action |
| :--- | :--- |
| `R` | Start, pause, or resume recording |
| `A` | Focus the live Antigravity Q&A input |
| `M` | End meeting, flush remaining audio, and generate HTML MoM |
| `L` | Cycle language mode (`AUTO`, `EN`, `HI`, `MR`) |
| `T` | Edit the meeting title |
| `D` | Open Audio Devices selector and run live Test Devices check |
| `S` | Open Settings (identity, glossary, engine, model, effort, toggles) |
| `O` | Open `index.html` archive and open tasks board in browser |
| `X` | Manage archive (open or delete saved meetings and rebuild `index.html`) |
| `Esc` | Return focus from text inputs to single key command mode |
| `Q` | Quit cleanly |

Pressing `M` immediately when a call ends is safe: recording flushes the final partial utterance, Local Whisper drains every queued chunk before summarizing, and clicking **Done** or **Open** on the completion modal clears the CLI panes and timer for the next call while keeping saved files on disk.

## Features Included

* Dual channel Windows audio capture using non blocking PyAudioWPatch callbacks and anti aliased `libswresample` resampling via PyAV.
* Speaker diarization prompt support in Antigravity Audio mode (`YOU` for microphone, inferred names or `Speaker 2`/`Speaker 3` on `TEAMS`).
* Automatic map reduce summarization for long meetings (3 or more 20 minute MP3 slices) to avoid single call timeouts or skipped sections.
* Strict no dash prose sanitizer (`teamsmom/lint.py`) removing em dashes, en dashes, and prose hyphen clutter while preserving ISO dates and exact quote references.
* Crash and sleep recovery: leftover unfinished `.wav` sessions in `_sessions/` trigger a recovery prompt on next launch (**Recover MoM**, **Later**, or **Discard**).
* Automatic cleanup of large uncompressed `.wav` files after MoM generation completes.
* Click to replay audio inside generated HTML pages when MP3 retention is enabled.
* Lightweight Microsoft Teams call window watcher (polls every 6 seconds) with native Windows toast reminder and title prefill.
* Responsive, sortable, searchable action items table using native HTML `<dialog>`, Invoker Commands (with click fallback), and CSS `color-scheme` / `light-dark()` theming.

## Configuration Reference (`config.json`)

| Key | Default | Purpose |
| :--- | :--- | :--- |
| `user_name` | `""` | Primary name used for `Assigned to you` detection |
| `user_aliases` | `[]` | Nicknames or short names mapped to you |
| `glossary` | `[]` | Team names, acronyms, and project codenames passed to Antigravity |
| `output_dir` | `"./meetings"` | Destination folder for HTML MoM files, sidecars, MP3s, and `index.html` |
| `agy_path` | auto detected | Path to `agy.exe` (falls back to `~/.gemini/bin/agy.exe` and `PATH`) |
| `model_preference` | `"latest"` | `"latest"` picks the newest model at `effort`; or pin an exact ID from `agy models` |
| `effort` | `"medium"` | Reasoning effort passed to `agy.exe` (`low`, `medium`, `high`) |
| `transcription_mode` | `"antigravity"` | `"antigravity"` (Low CPU audio) or `"whisper"` (offline live) |
| `whisper_model` | `"small"` | `small`, `medium`, or `large-v3-turbo` (used in `whisper` mode) |
| `whisper_device` | `"cpu"` | `cpu` or `cuda` |
| `whisper_compute_type` | `"int8"` | CTranslate2 quantization type |
| `language_mode` | `"auto"` | `auto` (mixed languages), `en`, `hi`, or `mr` |
| `chunk_seconds` | `5.0` | Maximum utterance chunk size in Local Whisper mode |
| `silence_rms_threshold` | `0.008` | Energy gate for splitting speech from silence |
| `mic_device_index` | `null` | Specific microphone index (`null` uses default) |
| `loopback_device_index` | `null` | Specific WASAPI loopback index (`null` uses default) |
| `keep_audio_mp3` | `true` | Save mixed 32 kbps MP3 beside HTML for click to replay |
| `cleanup_raw_wav` | `true` | Remove raw `.wav` files after MoM finishes |
| `teams_watch` | `true` | Notify gently when an active Microsoft Teams call window is detected |

## Troubleshooting

* **`Stereo Mix` returns `[Errno -9999] Unanticipated host error`:** Windows exposes Realtek Stereo Mix as a virtual input that often rejects direct capture. Press `D` and select a real headset or laptop microphone for `YOU`. `TEAMS` loopback still records normally.
* **`agy.exe` not found:** Verify `agy models` works in a terminal, or set the absolute path to `agy.exe` under `agy_path` in `config.json`.
* **No audio replay bar in generated HTML:** Confirm `ffmpeg -version` works on `PATH` and `keep_audio_mp3` is `true` in `config.json`.
* **Local Whisper picks the wrong language on an English only call:** Press `L` once to switch from `AUTO` to `EN`.
* **Slow transcription in Local Whisper mode:** Switch `transcription_mode` back to `antigravity` in Settings (`S`) to offload processing from your CPU.

## Project Layout

```text
teamsmom/
  __main__.py        CLI entry point, --from-transcript mode, terminal reset guard
  config.py          Persistent config.json loader and agy.exe discovery
  audio.py           Dual channel callback capture, libswresample, MP3 export, device test, recovery
  transcriber.py     Local faster-whisper engine and .vtt/.jsonl/.txt parser
  bridge.py          agy.exe integration, speaker diarization, long call chunking, live Q&A
  lint.py            No dash prose sanitizer and validator
  mom_schema.json    JSON schema enforced via agy --json-schema
  html_renderer.py   Self contained HTML MoM generator, archive index, delete helper
  watcher.py         Lightweight Windows Teams call window detector and toast helper
  tui.py             Textual terminal interface and modals
tests/
  test_core.py       Unit tests for linting, model selection, HTML safety, recovery, archive ops
setup.bat            One step Windows setup script
teamsmom.bat         Windows launcher
config.example.json  Template copied to config.json on setup
```

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## License

MIT.
