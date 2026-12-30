# TeamsMoM for macOS (Apple Silicon M2)

Self contained macOS port of TeamsMoM tuned for a **MacBook Air M2 (16 GB unified memory)**. It records your microphone (`YOU`) and Microsoft Teams system audio (`TEAMS`, via BlackHole 2ch), bridges to your signed in [Google Antigravity](https://antigravity.google) CLI (`agy`), and outputs the same editorial, no dash HTML Minutes of Meeting pages and `index.html` open tasks board as the Windows version.

## Why It Fits a Fanless MacBook Air M2

* **Antigravity Audio mode (default):** Zero local speech model runs during the call. Recording writes lightweight 16 kHz mono WAV tracks (< 1 percent CPU), keeping the fanless M2 cool and battery usage flat.
* **Local Whisper mode (optional offline):** CTranslate2 runs CPU `int8` capped at **4 threads** (matching the M2's 4 performance cores) so Microsoft Teams and browser tabs do not stutter. With 16 GB unified memory, `small` (~480 MB) keeps up comfortably and `large-v3-turbo` (~1.6 GB) improves mixed Hindi and Marathi accuracy.

## Setup on MacBook Air M2 (16 GB)

### 1. Install Prerequisites

```bash
brew install python@3.11 ffmpeg blackhole-2ch
```

Install the Antigravity CLI from [antigravity.google](https://antigravity.google), then sign in once:

```bash
agy login
agy models
```

### 2. Route Teams System Audio Through BlackHole 2ch (One Time)

macOS does not expose a built in loopback input like Windows WASAPI. **BlackHole 2ch** is a free, open source virtual audio driver that captures system output cleanly:

1. Open **Audio MIDI Setup** (Spotlight: `Audio MIDI Setup`).
2. Click **`+`** in the bottom left and select **Create Multi-Output Device**.
3. Check **both**:
   * Your listening device (MacBook Air Speakers, AirPods, or wired headphones)
   * **BlackHole 2ch**
4. Turn **Drift Correction** ON for **BlackHole 2ch** (keep your speakers/headphones first in the list).
5. In **System Settings > Sound > Output** (or inside Microsoft Teams **Settings > Devices > Speaker**), choose **Multi-Output Device**.

You will still hear the meeting normally, and TeamsMoM will capture the `TEAMS` track cleanly from **BlackHole 2ch**. *(Note: macOS disables hardware volume keys while a Multi-Output Device is active; adjust volume directly inside Teams or via Audio MIDI Setup, or use a quick utility like SoundSource/Background Music if desired.)*

### 3. Install TeamsMoM macOS

```bash
git clone https://github.com/MetriSomesh/teamsmom.git
cd teamsmom/macos
chmod +x setup.sh teamsmom.sh
./setup.sh
```

### 4. Grant macOS Permissions

On first launch, macOS may prompt for:

* **Microphone** access for Terminal / iTerm2 (needed to record `YOU` and read **BlackHole 2ch** input).
* **Automation / Accessibility** access for **System Events** (only if you enable the optional Microsoft Teams call reminder toast; TeamsMoM works normally if you decline it).

### 5. Launch and Configure

```bash
./teamsmom.sh
```

1. Press **`S`** (Settings) and enter your **name**, **aliases**, **team glossary**, and **output folder**.
2. Press **`D`** (Devices), confirm your **Microphone** (`YOU`) and **BlackHole 2ch** (`TEAMS`), and click **Test Devices** to verify both channels open cleanly.
3. Press **`R`** to start/pause, **`A`** to ask what you missed mid call, and **`M`** when the meeting ends to generate the interactive HTML MoM.

## Usage

```bash
./teamsmom.sh
./teamsmom.sh --title "Sprint Standup" --output-dir "$HOME/Documents/Meetings"
./teamsmom.sh --from-transcript "/path/to/meeting.vtt" --title "Design Review"
```

## Keyboard Shortcuts

| Key | Action |
| :--- | :--- |
| `R` | Start, pause, or resume recording |
| `A` | Ask Antigravity what you missed (uses last ~2.5 min audio in Low CPU mode) |
| `M` | End meeting, export replay MP3, and generate HTML MoM |
| `L` | Cycle language mode (`AUTO`, `EN`, `HI`, `MR`) |
| `T` | Edit meeting title |
| `D` | Select Microphone + BlackHole 2ch and run Test Devices |
| `S` | Open Settings (name, aliases, glossary, engine, MP3 replay, call reminder) |
| `O` | Open `index.html` archive and open tasks board |
| `X` | Manage archive (open or delete saved meetings) |
| `Q` | Quit cleanly |

## Differences From the Windows Build

* Uses **`sounddevice`** (CoreAudio non blocking callbacks) instead of `PyAudioWPatch`.
* Captures system audio via **`BlackHole 2ch`** (auto detected alongside Soundflower/Loopback) instead of WASAPI loopback.
* Uses native macOS **`open`** and **`osascript`** Notification Center banners instead of `os.startfile` and PowerShell toasts.
* Caps Local Whisper CPU threads at **4** for the M2's 4 performance cores.
* Verified cross platform unit tests from Windows; live CoreAudio hardware capture (`BlackHole 2ch` and `osascript` notifications) should be checked once with **Test Devices** (`D`) on the MacBook itself.

## Updating Later

```bash
cd teamsmom
git pull
cd macos
.venv/bin/python -m pip install -e .
```

## Running Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```
