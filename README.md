# Screen Recorder

A simple, free screen recorder for Windows: full screen or a selected area, microphone + computer sound, webcam bubble, mouse-click highlights, screenshots and global hotkeys.

## Download & install

1. Open the **[Releases](../../releases/latest)** page and download `ScreenRecorder-Setup-x.y.z.exe`.
2. Double-click it and follow the steps. No administrator password is needed.
3. Start **Screen Recorder** from the Start menu or the desktop icon.

> **"Windows protected your PC"?** Windows shows this for new programs it hasn't seen many people install yet.
> Click **More info → Run anyway**. The app is open source: you can read every line of code in this repository.

**Requirements:** Windows 10 or 11, 64-bit. Nothing else to install: everything (including ffmpeg) is built in.

## Where are my files?

| What | Folder |
|---|---|
| Videos | `Videos\Screen Recorder` |
| Screenshots | `Pictures\Screen Recorder` |
| Settings | `%APPDATA%\Screen Recorder` |

Uninstalling (Settings → Apps) never deletes your videos or screenshots.

## Hotkeys (work while the app is in the background)

| Key | Action |
|---|---|
| F9 | Start / stop recording |
| F10 | Pause / resume |
| F8 | Camera on / off |
| F7 | Mute / unmute mic |
| F6 | Screenshot |

Also Ctrl+Alt + R (start), P (pause), S (stop), C (camera), M (mic), X (screenshot).

## Build the installer yourself

Needs Python 3.10+ (64-bit) and [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`).

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1 -Version 1.0.0
```

The installer appears in `dist\`. To check a build on any PC: `ScreenRecorder.exe --selftest C:\temp\test` records 3 seconds and writes `selftest.json`.

Pushing a tag such as `v1.0.1` to GitHub builds the installer automatically and attaches it to a new Release.

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org).

Only installers built by this repository's [GitHub Actions workflow](.github/workflows/release.yml) from the public source code are signed, and each release is approved by hand before signing.

Team roles:

- Committers and reviewers: [AbdullahGujjarr](https://github.com/AbdullahGujjarr)
- Approvers: [AbdullahGujjarr](https://github.com/AbdullahGujjarr)

## Privacy policy

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.

Screen Recorder works fully offline. Recordings, screenshots and settings stay on your computer.

## License

[MIT](LICENSE)

## Run from source

```powershell
pip install -r requirements.txt
python app.py
```
