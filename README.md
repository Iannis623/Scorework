# Scorework

**Local music transcription, sheet editing and vocal experiments for Windows and Linux.** Import a recording or piano MIDI, edit the notation, then compare the performance with the original on the same timeline.

[**Download Scorework 0.5.0**](https://github.com/Iannis623/Scorework/releases/latest) · [Windows setup](docs/WINDOWS.md) · [Linux setup](docs/INSTALL.md) · [User guide](Scorework/Guide.md) · [Development and tests](CONTRIBUTING.md) · [Model credits](THIRD_PARTY.md)

![Scorework showing the editable two-hand piano score for Daybreak, an original demo](docs/images/sheet.png)

## Install

| Platform | Download | First launch |
| --- | --- | --- |
| Windows 10 or 11 x64 | [Windows setup (.exe)](https://github.com/Iannis623/Scorework/releases/download/v0.5.0/Scorework-0.5.0-Windows-x64.exe) | Double-click the installer with your usual account. Scorework opens after setup. |
| Ubuntu or Kubuntu x86-64 | [Linux package (.deb)](https://github.com/Iannis623/Scorework/releases/download/v0.5.0/scorework_0.5.0_amd64.deb) | Install in Discover or your software center, then open Scorework from the application menu. |
| Linux x86-64 per-user setup | [Linux installer (.run)](https://github.com/Iannis623/Scorework/releases/download/v0.5.0/Scorework-0.5.0-Linux-x86_64.run) | In the download folder run `python3 Scorework-0.5.0-Linux-x86_64.run`. |

Setup downloads the audio runtime and playback sounds. Allow about 5 GiB of free space. On Ubuntu and Kubuntu, the package manager handles system libraries. The Windows installer is unsigned and runs without administrator access. The Windows port is still experimental.

Use **Help → Check for updates…** or click the version beside the Scorework logo. Check the release notes, download the verified installer and choose **Install and restart**. Scorework keeps your projects, models and preferences. Update checks are manual. Processing stays local.

See the [Windows guide](docs/WINDOWS.md) or [Linux guide](docs/INSTALL.md) for system requirements and source installation. The app can run offline after setup.

## Try the included demo

Click **Try the 16-second demo** on the welcome screen, then **Transcribe**. Open the sheet, drag a note and choose **Preview**. You can also generate a fresh copy with `python3 examples/demo.py` from the source directory.

Use **Open music** for your own recording. To reopen saved work, drop a project folder onto Scorework or search **Projects** (Ctrl+H). **Find a tool** (Ctrl+K) lets you search for a task such as *pronunciation* or *export*. Press F1 for help and Ctrl+, for larger text, higher contrast and startup preferences.

## Choose a workflow

| What you want to do | Choose in Models | What you get |
| --- | --- | --- |
| Transcribe a solo instrument | Included in the base install | Editable notation, PDF, MusicXML, MIDI and playback |
| Score a piano recording or performance MIDI | Piano scores | Two staves, estimated rhythm, dynamics and pedal |
| Isolate an instrument | Separate instruments | Six audio tracks and a comparison mix |
| Follow a song | Song with lyrics | Melody, chords, English lyrics, timing and separated tracks |
| Reconstruct a song | Stereo reconstruction | Generated parts, arrangement data and a stereo performance |
| Change words in a generated take | Edit sung words | Short previews, reusable pronunciations and separate saved edits |

You can go straight to a tool. If it needs a model, Scorework shows the missing packs, sizes and terms. Choose **Install and continue** to resume after setup. Clear **Include optional models** to skip extras. Cancelling leaves your work open.

For English lyrics, **Cross-check lyrics** can use the optional Qwen3 **Lyric reader** for words and Whisper for timing. Choose **Help → Settings → Run models on** to select Auto, GPU or CPU. **Clean vocals for lyrics** is a separate, optional 457 MB model for Vulkan GPUs. Leave it off to use the usual vocal track. [How to try these options on a saved song](Scorework/Guide.md#transcribe-a-full-song)

Use **Models → This computer** to check the installation. **Quick setup** reuses installed files. **All models** downloads the whole set together. Allow 30 GiB or more for a full setup.

If a pack stops working, choose it in **Models** and run **Verify** offline. You can also check all packs from **Models → This computer → Verify installed models**. **Repair…** can replace damaged files and keep a local backup. If a tool shows **Check files…**, that button opens the affected pack.

To free space, open **Models → On disk**, choose an individual pack and click **Remove…**. Check the estimated size before confirming. Other packs that need this model are listed first. **Move aside** keeps a local copy for offline recovery. **Delete saved copy…** frees the space used by that copy. Your songs and projects stay in place.

![Quick setup showing the additional packs for stereo reconstruction](docs/images/models.png)

## Edit and listen

- **Master volume** sits beside the playback time. Drag the slider or use its arrow keys. Click the speaker to mute and click again to restore the previous level. Scorework remembers this setting across songs, comparisons and previews. Recordings and exports keep their own levels.
- **On the sheet**, right-click an empty position to add a note. Drag a note to change pitch or timing. Drag across several notes to select a group, then right-click for actions. Click an empty beat to seek.
- **Band arrangement** starts with **Main notes**, which hides quiet details in busy passages. Choose **Essentials** for one line per pitched instrument and a simpler rhythm, or **All notes** for every detail. Scorework remembers the detail level. The draft and playback keep all notes.
- Click a purple bar number or press **D** to expand one bar in the band sheet. Click again to return.
- Under **All parts**, pick one instrument or use **Choose parts…** to read several together. Click a staff name to focus on it and click again to return. **Ctrl+A** selects only visible notes. **Export… → Visible sheet** prints the current view as PDF and MusicXML. **Full band** saves the entire arrangement with audio and MIDI.
- Select **Keys** or **Piano** by itself, then **Sheet tools → Show on two staves** to separate the high and low notes. **Show lyrics above the sheet** follows the current line. Click a highlighted word to hear it from that position.
- **Listen to lyrics** follows playback. Press **Ctrl+F** to search and **F3** or **Shift+F3** to cycle through matching lines. Choose **Repeat line** and press **Enter** to loop a passage. **Repeat using** compares vocals and mixes without switching the main track. **Show on sheet** selects the line’s notes.
- For a long vowel, shout or growl, open **Lyrics → Held words**. The green range shows how long the voice seems to last. The purple line marks the lyric cue. Choose **Hear hold** to check it, or drag over the waveform to measure a different range. [How to read vocal timing](Scorework/Guide.md#find-a-held-word)
- **Lyrics** can pick out a sustained scream and a short guttural grunt even when the words are identical. Search for *scream* or *grunt* to hear each one. The pencil lets you add a personal label.
- In **Edit vocals**, press **F8** to hear the next flagged word or **Shift+F8** to go back. Switch between vocals and the mix beside **Play line** to hear the same passage again.
- In **Match lyrics**, select one or more consecutive lines and press **Ctrl+Space** to hear them together. Use the arrow beside **Play line** for repeat, speed and track choices.
- In **Edit vocals → Pronunciation**, select one word and choose **Hear spoken example**. For a word such as *live*, choose a dictionary reading or type a spelling in **Sing as…**. The lyric on the sheet stays the same. **Keep and review timing → Compare clip** lets you hear it sung.
- After **Check clip**, open **Readings…** to loop the mix, the vocals or just the word. **Compare with Qwen3** asks an optional second local reader what it heard.
- In **Pronunciation**, Ctrl-click two unchanged words. **Swap words** exchanges both lyrics and generated vocals. Its arrow lets you use the isolated singer or exchange only the text and leave the singing on Auto.
- On the sheet, press **L** to repeat the current bar or all bars covered by selected notes. Change speed or switch playback tracks to compare the same bars. Press **L** again to stop.
- Use **Sheet tools → Practice bars…** to print a passage or save a WAV from a selected track. **Save clip…** is also available for a repeated lyric line. **Ctrl+S** saves the selected line from **Listen to lyrics**.
- In **Generate music → Play the transcribed notes**, use **Try a second take for unclear words** with a supported singer. The local lyric reader checks the first take and retries unclear lines on the same notes.
- **In Compare audio**, press **A** for the original or **B** for the selected mix. Choose a generated take, separated tracks, MIDI or the current sheet when available. Open **Track levels, mute and solo** to adjust individual parts.

![The local mixer comparing Daybreak with its six separated tracks](docs/images/mixer.png)

## Correct a transcription

Already have the words? Choose **Song with vocals → Full mix → Provide lyrics** before transcribing. Paste the lyrics with each repeat written out or open a TXT or LRC file. Scorework corrects clear differences while keeping the recording’s timing.

In an existing project, press **Ctrl+K** and choose **Match lyrics**. **Review** shows the current lyrics on the left and the editable result on the right. Click either wording in the table or type directly in **Result**. Use **Ctrl+F** to find a phrase in either pane. Click a time to change it, or select consecutive lines and choose **Merge lines**. Apply the result, then choose **Save lyrics**. You can undo the batch with **Ctrl+Z** before saving. [How to review uncertain lines](Scorework/Guide.md#compare-and-correct-lyrics)

To adjust timing without providing lyrics, go straight to **Edit vocals**. Choose **Edit time** or **Merge lines** above the list of lyrics. [Timing and phrase controls](Scorework/Guide.md#change-a-start-time-or-merge-lines)

## Change a lyric

1. Open a song and choose **Edit vocals**. If the editor offers **Generate music** or **Prepare tracks**, use that first to set up a vocal take.
2. Select a line and type the new words. To change one repeat, use **Find and replace** (Ctrl+F), step through matches with Enter and choose **Replace**. **Save lyrics** updates the timed text and editable lead sheets. Choose **Sheet music → Export** for a new PDF or **Render changes** for a separate audio mix.
3. Open **Pronunciation** to keep **Auto**, record your voice, import audio, select a word from this song or generate a spoken guide. Reuse a source for repeated words or give each occurrence a different delivery.
4. Choose **Timing and preview → Compare clip** to hear a short passage. **Auto blend** uses each detected scream or grunt when singing the new words. To change one, select its row and open **Voice and mix settings → Blend**. **Apply timing** keeps the settings for the render. **Back** and Esc return one page.

![Pronunciation sources for an example lyric change in the vocal editor](docs/images/pronunciation.png)

## What to expect

Transcription and separation are estimates. Check dense chords, overlapping singers and drum hits by ear. **Vocal replacement is experimental.** Short words, high notes and large syllable changes can still sound unnatural. A voice similarity score is sensitive to the surrounding audio. It does not certify identity or intelligibility.

Separated tracks contain audio from the recording. Stereo reconstruction uses the original performance as a spectral reference. Some edit modes can reuse recordings or phrases. Check the mix report and the [guide](Scorework/Guide.md) before sharing audio.

Scorework saves projects in **Music → Scorework** by default. Keep recordings, stems, inferred lyrics, private voice profiles and session files outside the repository. The screenshots use the original demo and example lyric data.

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
