# Scorework

**Local music transcription, sheet editing and vocal experiments for Windows and Linux.** Import a recording or piano MIDI, edit the notation, then compare the performance with the original on the same timeline.

[**Download Scorework 0.1.1**](https://github.com/Iannis623/Scorework/releases/latest) · [Windows setup](docs/WINDOWS.md) · [Linux setup](docs/INSTALL.md) · [User guide](Scorework/Guide.md) · [Development and tests](CONTRIBUTING.md) · [Model credits](THIRD_PARTY.md)

![Scorework showing the editable two-hand piano score for Daybreak, an original demo](docs/images/sheet.png)

## Install

| Platform | Download | First launch |
| --- | --- | --- |
| Windows 10 or 11 x64 | [Windows setup (.exe)](https://github.com/Iannis623/Scorework/releases/download/v0.1.1/Scorework-0.1.1-Windows-x64.exe) | Double-click the installer with your usual account. Scorework opens after setup. |
| Ubuntu or Kubuntu x86-64 | [Linux package (.deb)](https://github.com/Iannis623/Scorework/releases/download/v0.1.1/scorework_0.1.1_amd64.deb) | Install in Discover or your software center, then open Scorework from the application menu. |
| Linux x86-64 per-user setup | [Linux installer (.run)](https://github.com/Iannis623/Scorework/releases/download/v0.1.1/Scorework-0.1.1-Linux-x86_64.run) | In the download folder run `python3 Scorework-0.1.1-Linux-x86_64.run`. |

Setup downloads the audio runtime and playback sounds. Allow about 5 GiB of free space. On Ubuntu and Kubuntu, the package manager handles system libraries. The Windows installer is unsigned and runs without administrator access. The Windows port is still experimental.

Use **Help → Check for updates…** or click the version beside the Scorework logo. Check the release notes, download the verified installer and choose **Install and restart**. Scorework keeps your projects, models and preferences. Update checks are manual. Processing stays local.

See the [Windows guide](docs/WINDOWS.md) or [Linux guide](docs/INSTALL.md) for system requirements and source installation. The app can run offline after setup.

## Try the included demo

Click **Try the 16-second demo** on the welcome screen, then **Transcribe**. Open the sheet, drag a note and choose **Hear edits**. You can also generate a fresh copy with `python3 examples/demo.py` from the source directory.

## Choose a workflow

| What you want to do | Choose in Models | What you get |
| --- | --- | --- |
| Transcribe a solo instrument | Included in the base install | Editable notation, PDF, MusicXML, MIDI and playback |
| Score a piano recording or performance MIDI | Piano scores | Two staves, estimated rhythm, dynamics and pedal |
| Isolate an instrument | Separate instruments | Six audio tracks and a comparison mix |
| Follow a song | Song with lyrics | Melody, chords, English lyrics, timing and separated tracks |
| Reconstruct a song | Stereo reconstruction | Generated parts, arrangement data and a stereo performance |
| Change words in a generated take | Edit sung words | Short previews, reusable pronunciations and separate saved edits |

Open **Models → This computer** to check the installation. The shortcuts under **Quick setup** reuse installed files. Choose **All models** to download the whole set together. Allow 30 GiB or more for a full setup. The window shows sizes and links to the terms before you download.

![Quick setup showing the additional packs for stereo reconstruction](docs/images/models.png)

## Edit and listen

- **On the sheet**, right-click an empty position to add a note. Drag a note to change pitch or timing. Drag across several notes to select a group, then right-click for actions. Click an empty beat to seek.
- **In Mixer**, press **A** for the original or **B** for the selected mix. Choose a generated take, separated tracks, MIDI or the current sheet when available. Loop a passage, match levels and solo individual parts.
- **In Edit vocals**, try a short change with **Review timing → Compare clip**. Keep the pronunciation on **Auto**, record a guide, import a file or select a word from the song. Each occurrence can use a different take.

![The local mixer comparing Daybreak with its six separated tracks](docs/images/mixer.png)

## What to expect

Transcription and separation are estimates. Check dense chords, overlapping singers and drum hits by ear. **Vocal replacement is experimental.** Short words, high notes and large syllable changes can still sound unnatural. A voice similarity score is sensitive to the surrounding audio. It does not certify identity or intelligibility.

Separated tracks contain audio from the recording. Stereo reconstruction uses the original performance as a spectral reference. Some edit modes can reuse recordings or phrases. Check the mix report and the [guide](Scorework/Guide.md) before sharing audio.

Scorework saves projects in **Music → Scorework** by default. Keep recordings, stems, inferred lyrics, private voice profiles and session files outside the repository. The screenshots use the original demo.

## Development

On Windows, run `Install.cmd --test` or `Install.cmd --doctor` in Command Prompt. On Linux, use the commands below.

```sh
./install --test                 # Isolated tests, no model packs
./install --doctor               # Check this installation
python3 tools/check_source.py    # Check the Git index before committing
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the optional asset tests and [the setup guide](docs/INSTALL.md) for offline operation, updates and troubleshooting.

## License

Original Scorework code is licensed under [GNU GPL v3 only](LICENSE). Third-party code and model terms vary. The [DuET weights](https://huggingface.co/Wayne42/DuET) and [SheetSage2 weights](https://huggingface.co/audio-cpp/SheetSage2-GGUF) require attribution and noncommercial use. Use music and voices you have permission to use.

**Powered by Stability AI** when using the optional YingMusic phrase singer. Guide Vocal: CHiAKi (DiffSinger) v1.8.1 for CHiAKi-based conversion. See [third-party credits and terms](THIRD_PARTY.md) before choosing or distributing any model.
