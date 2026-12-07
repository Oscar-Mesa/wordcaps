# Wordcaps desktop editor for Windows

Edit caption text and timing against a video preview and audio waveform. Transcribe
locally with whisper.cpp, open existing SRT or Wordcaps JSON files, and save editing
projects with a link to the original video.

## Setup

Download [`Wordcaps-Setup.exe`](https://github.com/Oscar-Mesa/wordcaps/releases/latest/download/Wordcaps-Setup.exe) and double-click it on
64-bit Windows. Choose a folder on the drive you want and select **Install**.
The first installation requires an internet connection. Setup installs the
runtime and the multilingual Whisper base model into the selected folder and
creates a Start menu shortcut.

![The Windows installer with a destination chosen on drive E and a Browse button](../docs/windows-installer.png)

### Manual setup

Use 64-bit Python 3.11–3.13, a 64-bit FFmpeg build with FFprobe and `prores_ks`, and
a Windows build of whisper.cpp with Vulkan enabled and its DLLs. AMD AMF
(`h264_amf`) is required only for the GPU MP4 export option. The directories passed
below should contain the executable files directly.

From PowerShell in this directory:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Setup.ps1 -FFmpegDirectory 'D:\Tools\ffmpeg\bin' -WhisperDirectory 'D:\Tools\whisper-vulkan'
```

Pass `-Python 'D:\Path\python.exe'` if the Python executable is outside PATH.
The default model is multilingual `base`. Add `-Model large-v3` to set up the
larger model. Setup copies the command-line tools locally, installs the Python
packages and downloads the selected model. If the launcher is missing, setup
builds `Wordcaps.exe` with the C# compiler supplied by Windows .NET Framework.

Double-click `Wordcaps.exe` in this folder. The executable is a launcher, so keep
it next to the editor source and the environment created by setup. To build only
the launcher, run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Build-Launcher.ps1`.

## Editing and export

In **Transcribe**, use the download arrow beside a missing model. The progress
bar shows the download status, and **Start transcription** becomes available
after installation. If the download is interrupted, use the arrow to retry.

- Open a video or import captions. Select a phrase or click the audio waveform
  to seek. Move or trim phrases directly on the timeline. Double-click a
  caption to edit it in a field that expands as the text wraps and contracts
  as you shorten it. Press `Enter` to save or `Esc` to discard the edit.
- Save editing projects as `.wordcaps.json`. Keep the linked media available to
  reopen the project.
- Export a standard SRT or a karaoke SRT for DaVinci Resolve. A karaoke SRT
  carries per-word color changes. Font, outline, size and layout are managed by
  Resolve's subtitle track.
- Export a transparent ProRes 4444 MOV for the rendered appearance, or a
  captioned H.264 MP4 using AMD AMF. The MOV uses software encoding.

See the [keyboard shortcut reference](../README.md#keyboard-shortcuts) for
playback, project files, and timeline editing.

Runtime tools, environments, model weights, recovery files, generated media and
local editing projects are excluded from Git. Install those dependencies locally.

## Release files

Run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\desktop\Build-Release.ps1`
from the repository root to create the release files in `dist/`. The ZIP includes
the launcher, the setup scripts and the committed Python source. Extract the
archive, open `desktop/`, and follow the setup steps above before using the
launcher. An existing installation can use the separate `Wordcaps.exe` asset.

Pushing a tag such as `desktop-v0.1.0` to a repository with GitHub Actions enabled
builds and attaches `Wordcaps-Setup.exe`, the separate launcher, the manual setup
ZIP and the checksums to a draft release. Review it before publishing.
