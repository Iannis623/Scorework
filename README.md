# Scorework

**Local music transcription, sheet editing and vocal experiments for Linux.** Import a recording or piano MIDI, edit the notation, then compare the performance with the original on the same timeline.

**0.1.0-alpha** · [Install](docs/INSTALL.md) · [User guide](Scorework/Guide.md) · [Development and tests](CONTRIBUTING.md) · [Model credits](THIRD_PARTY.md)

![Scorework showing the editable two-hand piano score for Daybreak, an original demo](docs/images/sheet.png)

## Try it on Linux

Scorework targets **x86-64 Linux** with a desktop session. The installer has been tested on Ubuntu 26.04. Allow about **4 GiB free** for the base install and its working files. The audio worker uses CPU. The song engine can also use Vulkan.

From the extracted source directory, run the following as your regular user.

```sh
./install --system
~/.local/bin/scorework
```

On Ubuntu, `--system` asks apt to install the desktop and media dependencies using sudo. If those are already installed, run `./install` instead. The installer sets up a private Python worker, an application menu entry, Basic Pitch and a small playback sound bank. Downloads happen during setup. Processing and playback run locally without an account.

**Try a recording without downloading any extra packs.** Run `python3 examples/demo.py` to create two original example files in `~/Music/Scorework demo`. Open **Daybreak.wav**, select **Single instrument**, leave **Listen to** on **Full mix**, set **Tempo** to **120** and press **Transcribe**. You can also try **Daybreak.mid** after adding **Piano scores**.

## Choose a workflow

| What you want to do | Choose in Models | What you get |
| --- | --- | --- |
| Transcribe a solo instrument | Included in the base install | Editable notation, PDF, MusicXML, MIDI and playback |
| Score a piano recording or performance MIDI | Piano scores | Two staves, estimated rhythm, dynamics and pedal |
| Isolate an instrument | Separate instruments | Six audio tracks and a comparison mix |
| Follow a song | Song with lyrics | Melody, chords, English lyrics, timing and separated tracks |
| Reconstruct a song | Stereo reconstruction | Generated parts, arrangement data and a stereo performance |
| Change words in a generated take | Edit sung words | Short previews, reusable pronunciations and separate saved edits |

Open **Models → This computer** to check the installation. The three shortcuts under **Quick setup** group related packs and reuse installed files. The window shows sizes and links to the terms before you download.

![Quick setup showing the additional packs for stereo reconstruction](docs/images/models.png)

## Edit and listen

- **On the sheet**, right-click an empty position to add a note. Drag a note to change pitch or timing. Drag across several notes to select a group, then right-click for actions. Click an empty beat to seek.
- **In Mixer**, press **A** for the original or **B** for the selected mix. Choose a generated take, separated tracks, MIDI or the current sheet when available. Loop a passage, match levels and solo individual parts.
- **In Edit vocals**, try a short change with **Review timing → Compare clip**. Keep the pronunciation on **Auto**, record a guide, import a file or select a word from the song. Each occurrence can use a different take.

![The local mixer comparing Daybreak with its six separated tracks](docs/images/mixer.png)

## What to expect

Transcription and separation are estimates. Check dense chords, overlapping singers and drum hits by ear. **Vocal replacement is experimental.** Short words, high notes and large syllable changes can still sound unnatural. A voice similarity score is sensitive to the surrounding audio. It does not certify identity or intelligibility.

Separated tracks contain audio from the recording. Stereo reconstruction uses the original performance as a spectral reference. Some edit modes can reuse recordings or phrases. Check the mix report and the [guide](Scorework/Guide.md) before sharing audio.

Scorework saves projects under `~/Music/Scorework` by default. Keep recordings, stems, inferred lyrics, private voice profiles and session files outside the repository. The screenshots use the original demo.

## Development

```sh
./install --test                 # Isolated tests, no model packs
./install --doctor               # Check this installation
python3 tools/check_source.py    # Check the Git index before committing
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the optional asset tests and [the setup guide](docs/INSTALL.md) for offline operation, updates and troubleshooting.

## License

Original Scorework code is licensed under [GNU GPL v3 only](LICENSE). Third-party code and model terms vary. The [DuET weights](https://huggingface.co/Wayne42/DuET) and [SheetSage2 weights](https://huggingface.co/audio-cpp/SheetSage2-GGUF) require attribution and noncommercial use. Use music and voices you have permission to use.

**Powered by Stability AI** when using the optional YingMusic phrase singer. Guide Vocal: CHiAKi (DiffSinger) v1.8.1 for CHiAKi-based conversion. See [third-party credits and terms](THIRD_PARTY.md) before choosing or distributing any model.
