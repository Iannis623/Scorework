# Scorework • Local transcription studio

On Windows, open **Scorework** from Start or double-click **Scorework.cmd**. On Linux, use the application menu or type `scorework`. Processing and playback run locally. Once the required packs are installed, you can work offline.

## Find your way around

- Choose **Open music** or drag in a recording or piano MIDI. Pick a task, review its settings and use the main button at the bottom. **Advanced settings** holds the less common controls.
- **Projects** (Ctrl+H) lists your recent projects first, followed by other projects in your save folder. Search by name or folder, use ↑ or ↓ and press Enter. You can also drop a project folder or its `Session.json` onto Scorework. Open one project at a time.
- Select several recordings to queue them. Click the **queued** count to change their order, remove a waiting file or clear the queue. Use Alt+↑ or Alt+↓ to move a recording and Delete to take it out of the queue. Your files stay on disk.
- **Sheet music** and **Project files** change what you see. The tools below them depend on the kind of project. **Transcribe again** lets you try new settings in a separate project.
- Press **Ctrl+F** on a song sheet to search timed lyrics. The list opens near the current playback time. Use ↑ and ↓ to step through matches. Enter plays from that line. **Show on sheet** selects the lyric notes at that time and highlights timed words over rests. In **Project files**, Ctrl+F focuses the file search.
- In **Project files**, choose a file type or search for a name or description such as *isolated track*. Hover over a filename to see its folder. Press Enter to open the selected file. **Load in player** keeps your place as you switch tracks.
- **Master volume** is beside the playback time. Click or drag the slider to change the listening level. Click the speaker to mute and click it again to restore the previous volume. The player, Compare audio and vocal previews share this setting, even after restarting Scorework. It leaves recordings, track levels and exports unchanged.
- In **Listen to lyrics**, **Follow playback** keeps the current line in view. Click a line to read ahead, then turn following back on to return. Press **Ctrl+F** to search and **F3** or **Shift+F3** to cycle through matching lines. While searching, the play marker moves independently of your selection.
- To hear a passage again, choose **Repeat line** and press **Enter** or **Play line**. Playback repeats up to the next cue. A backing response in parentheses can overlap a lead line. A blank timestamp ends it. Pause, select a different line or close the window to stop the loop.
- When other tracks are available, use **Repeat using** to switch between isolated vocals and mixes. Switching restarts the same passage and leaves the main track selected. A rendered score can run on a different clock, so its loop stays on that track.
- To keep a short audio example, select a lyric and press **Ctrl+S**. With **Repeat line** on, you can also click **Save clip…**. This saves one pass of the selected audio as a stereo WAV, at normal speed and the track's own level. Choose a new filename to keep the original safe.
- Use **Find a tool** (Ctrl+K) to search by task. Try *lyrics*, *microphone* or *export*. In a project with a band arrangement, try *fewer notes*, *band parts* or *loop measures*. If something is unavailable, the selected result explains what you need.
- Press **F1** for searchable help. **Help → Settings** (Ctrl+,) lets you enlarge text, increase contrast, choose whether to reopen the last project and run supported models on the GPU or CPU.
- Inside **Edit vocals**, the heading shows where you are. **Back** or Esc returns one page. Use the main button to keep a page’s changes. If you have unsaved lyric text, Scorework asks before closing the editor.

## Getting started and updates

Click **Try the 16-second demo** on the welcome screen and press **Transcribe**. The sample uses the base audio engine and playback sounds.

Click the version in the top bar or use **Help → Check for updates…**. This requests the latest public release on GitHub. Review the notes, download the installer and choose **Install and restart** after it passes the SHA-256 check. Finish active jobs and close any other windows running Scorework first. Projects, settings and models stay in place. Update checks are manual and you can dismiss the dialog to keep working offline.

## Models and setup

Open **Models → This computer → Run checks** to see whether the desktop, audio worker and media tools are available. The initial install includes Single instrument and score playback. Use **Models** to add features. The Quick setup choices list shared requirements and additional disk space. Choose **Install** to review terms, then confirm **Download**. You can also install individual packs. Setup needs network access when downloading. Your music stays local.

- **All models** installs all available packs together. Allow 30 GiB or more and check the terms for the included voices.
- **Song with lyrics** adds SheetSage2, the separated stems and English lyrics.
- **Stereo reconstruction** also adds band instruments, CHiAKi and RVC. Use this for a new recording you want to rebuild.
- **Edit sung words** adds the Studio words singer and voice comparison tools for a saved generated performance. The phrase voice, pronunciation reader and optional speech model are available individually.

**Refresh** checks presence and sizes. **Verify** checks the selected pack against its hashes offline. Use **This computer → Verify installed models** for the whole collection. A problem opens the first affected pack. Review it before choosing **Repair…**. Check **Help → Licenses** for the project license and third-party credits.

### Free space or keep a model for later

1. Open **Models** and tick **On disk**. The list shows local packs and their model file sizes. Select an individual pack.
2. Click **Remove…** to review the estimated space and confirm **Remove model**. If another installed pack needs it, choose **Show first pack** to see that pack. Removal keeps your projects, recordings and other models. Use **Install…** if you need the model again.
3. If you want to use an installed pack later without downloading it again, choose **Move aside…** when available. It keeps a copy on disk. **Restore…** checks and reactivates that copy. **Delete saved copy…** permanently removes only the newest saved copy, even if the same model is installed again.

Removal works offline. Older packs without installer receipts must pass a checksum check first. Scorework leaves standalone SheetSage2 installations alone. If a pack contains private helper libraries that Scorework cannot verify, it keeps them under `retired` and shows the folder. The displayed estimate covers the model files. Actual free space can vary.

Release updates keep removed packs uninstalled. If you remove **Score playback**, tools that need those sounds offer to install them again.

### When a tool needs more models

You can start with the tool you need. When a model is missing, Scorework shows the relevant packs, sizes and terms. **Install and continue** downloads those files, checks them and returns to the task. Clear **Include optional models** to install only the essentials. If you have those already, **Skip optional models** continues with the available features. **Edit text only** lets you write lyrics before installing a singer. Cancelling leaves the current page open. You can retry a failed download without starting the edit again.

If the prompt says **Check files…**, click it to open the affected pack. **Verify** compares installed files with the expected checksums offline. Scorework remembers a failed check even after a restart. Choose **Repair…** to review the download and backup location. Scorework stages and checks replacements before applying them. A pack with its own installer can need a full download. Repair keeps the previous files in `repair-backups` and leaves your projects and other packs in place. Manage standalone SheetSage2 installations in their own folder.

If you previously moved a pack aside, use **Restore** in Models to reuse that copy. For a piano recording without DuET, **MIDI only** saves the detected performance. Add **Piano scores** to generate notation.

## Choose a workflow

| Source | Start here | Results |
| --- | --- | --- |
| Solo piano or performance MIDI | Piano score, Full mix, Auto meter | Two staves, MusicXML, PDF, performance and score MIDI, FLAC previews |
| Song with lyrics and chords | Song with vocals | ABC, MIDI, PDF, FLAC, timed English lyrics, stems and optional stereo reconstruction with MP3 |
| Guitar, bass, violin or a similar instrument | Single instrument | Performance MIDI, simplified score MIDI, MusicXML, PDF and FLAC previews |
| Band or mixed recording | Separate tracks | Six individual audio tracks and a combined FLAC mix |

Choose **Audio to transcribe** to isolate one part before transcription. Leave this on **Full mix** for clean solo recordings. Demucs estimates each stem. It may leak other sounds, particularly into the experimental piano stem. Extra separation passes take more time and may help on a crowded mix.

For a combined run, select **Piano score** or **Single instrument**, optionally select a stem, then enable **Also create a lead sheet**. This passes the unseparated recording to SheetSage2 as a separate step. Use the PDF selector to compare both scores. For independent tracks, choose **Separate tracks**, select a FLAC, then **Transcribe file** and pick the right workflow. Drums can be isolated for listening, but there is no percussion notation engine.

## Transcribe a full song

Choose **Song with vocals**. Leave **Audio to transcribe** on **Full mix** for the complete song. The five transcription options start enabled. **Full stereo reconstruction** is optional. Open **Advanced settings** to adjust the cross-check, recorded tempo and repeated lead parts.

- **Automatic lyrics · English** runs [Whisper](https://github.com/openai/whisper) on the separated voice. If the reader gets stuck repeating a sound, Scorework retries shorter phrases at a quiet point. It places words under the sung notes using timing and English hyphenation. Check sustained vowels, overlapping backing vocals and quiet endings by ear. Switch this off for instrumental or non-English recordings.
- **Provide lyrics** uses your words to [correct the transcription](#compare-and-correct-lyrics) before placing it on the sheet. This applies only to the current recording. Other queued files use their own recognition.
- **Cross-check lyrics** uses the stronger readers you have installed. With the **Lyric reader** pack (Qwen3 ASR), its transcript supplies the words. Whisper and the letter aligner supply the timing, and Whisper’s text is kept for any passage where the reader clearly lost its place. Without that pack, Scorework compares the isolated vocal with slower and lower-pitched versions and two blends with the full recording, when available. It then builds a short-lived nearest-neighbour model of sustained words in this song. That helps recover responses in gaps. Every reader can miss words or confuse repeated sounds, especially with several singers. Disable cross-checking for a quicker Song transcription.
- **Run models on** chooses the processor for the song melody, cleaner vocals and the Qwen3 reader. The choice is saved for this computer. **Auto** tries Vulkan for the melody and uses a dedicated GPU for lyrics when available. It can fall back to CPU recognition. **GPU** also allows integrated graphics for lyrics. Install **Song lead sheets** for the GPU runtime, even when starting from saved tracks. If a GPU lyric step fails, Scorework reports it and can keep the other results. **CPU** skips the optional separator. Whisper, Demucs and the singers always use the CPU.
- **Help → Settings → Clean vocals for lyrics** lets you try Mel-Band RoFormer on the recording before reading the words. Choose **Apply settings** to review the optional 457 MB download and any missing prerequisites. It requires **Song lead sheets** and a Vulkan GPU. Installing the pack directly in **Models** also enables it unless you previously switched it off. Turn it off to use the usual vocals while keeping GPU recognition. Your six saved tracks still come from Demucs. If you hear missing words in a busy chorus, compare the two settings on the same passage.
- With **Clean vocals**, **Cross-check lyrics** and the optional Qwen3 lyric reader, Scorework can listen again to difficult passages with a little of the original mix. This can recover words lost during separation. Only the recognition step uses this blend. If the second listen fails, the first reading is kept.
- **Follow recorded tempo** checks for a consistent beat in the drum track. The printed tempo is a summary. MIDI and FLAC follow a changing tempo map estimated from the voice, bass and instruments. If a repeated phrase has an extra short bar, Scorework checks the audio duration and earlier note and chord patterns before adjusting it.
- **Check repeated lead parts** compares repeated instrumental passages and the isolated audio. It can extend held notes, repair an opening pitch, or fill a gap with an audible chord tone. Some backing notes may be mistaken for the lead.
- **Save six separate tracks** keeps the original instrument sounds and singing as six FLAC files. Scorework also saves **Stem mix.flac** with those tracks combined at equal fader levels and a common gain to prevent clipping. Turn this option off to save space. For the quickest basic SheetSage2 export turn all five options off. Selecting an individual input stem or requesting a companion lead sheet also uses the basic export.

Under the score, click **Lyrics**, find a line and press Enter to hear that passage on the selected track. Choose **Vocals** above the score if stems were saved. The **Lyrics.lrc** file follows the original recording. **Lyrics.txt** holds the words and **Words.json** includes estimated start, end and confidence for each word. To correct the words on the sheet, choose **Edit vocals → Save lyrics**. [How lyrics follow the sheet](#lyrics-on-the-sheet)

The **Original** subfolder keeps the first-pass score, PDF when available, and MIDI. **Song review.json** records detected tempo, alignment, word counts and edits, with beat offsets measured from zero. The lead sheet represents one vocal melody, one instrumental melody and chord symbols. MIDI playback uses synthesized accompaniment. The six isolated audio tracks let you check other parts by ear.

### Find a held word

Open **Lyrics** under the sheet, or press **Ctrl+K** and choose **Listen to lyrics**. With a separate vocal track, Scorework checks for steady sounds lasting about a second or longer. This works for shouted or growled words even when there is no clear musical pitch. The check runs locally and needs no additional model.

1. If Scorework finds holds, turn on **Held words** to see those lines. Type part of a word to narrow the list. Use **F3** and **Shift+F3** to move between matches.
2. Select a line. The underline and duration identify its longest detected hold. The purple **Cue** marks the lyric timestamp. The green range shows the estimated sound, which can start earlier. Choose **Hear hold** to play the isolated voice. **Play from line** still uses the saved cue and the player’s track.
3. Drag over the waveform to measure a different range, then choose **Hear range**. With the waveform focused, **Left** and **Right** adjust the end by 0.04 seconds. Hold **Shift** to adjust the start. **Space** plays or stops. **Esc** restores the automatic range.

Scorework listens for a continuous rough vowel or a short, low burst with space on either side. **Auto · Sustained scream** and **Auto · Guttural grunt** are estimates from the isolated vocal. The recording alone cannot confirm a technique such as false cord. A long clean note can show a duration without either label.

Search for *scream* or *grunt* in **Lyrics**. Turn off **Held words** to include short sounds. To add your own description, use the pencil above the waveform. If you measured a range, reset it first. You can add a detail like *False cord* or *Breakdown callout*. **Use auto label** or **Remove label** clears your note. For a line with several holds, the label applies to the longest one. With no measured word it describes the timed line. These personal notes stay on this computer and follow the same moment in identical vocal recordings. Use **Blend** to change how a word sounds.

**Edit vocals** shows the original voice while you work on the words. During playback, **Sheet tools → Show lyrics above the sheet** adds a progress bar for the hold. Select a saved lyric edit in the player to follow its edited vocal in **Lyrics** and above the sheet. Scorework measures the selected take’s own singing track, so the audible duration can change slightly. Without a separate vocal, the saved lyric times still work.

The ranges are estimates. Nearby words, backing voices and echoes can make boundaries unclear. Listening and measuring leave timestamps, sheet notes and audio unchanged. To move a lyric deliberately, choose **Edit vocals → Edit time** and save the lyrics.

## Reconstruct the original performance

1. **For a new recording**, choose **Song with vocals → Full mix**. Check **Full stereo reconstruction** and press **Transcribe + reconstruct**. The app saves the six separated tracks automatically. You can queue several songs.
2. **For a saved song or separated tracks**, open **Generate music** and select **Reconstruct the full recording**. Review the lyric source, then choose **Generate**. If prompted, review the model packs first.
3. **To compare**, open **Compare audio**. Press **A** for the recording, **B** for the generated mix and **M** to blend them. Expand **Track levels, mute and solo** and use the faders or Solo to compare a guitar solo or a vocal line. The player also offers the MP3 and earlier takes.
4. **To find the output**, choose **Project files** or **Open folder**. The newest **Generated** folder contains **Generated performance.flac** (24-bit stereo), **Generated performance.mp3** (320 kbps), individual FLAC tracks, an arrangement and a **Stereo review.txt** with measurements. **Performance.json** records settings, warnings and master gain. The six or seven parts sum to the FLAC with that gain. The MP3 can use a small extra level reduction to protect peaks.

### Choosing lyrics

This mode follows the recorded words. For English lyrics, leave **Automatic lyrics · English** and **Cross-check lyrics** on. Scorework looks for missed lines in the isolated vocal, checks the timing of matching sections and listens again to uncertain passages. **Edit vocals** offers a list of possible gaps, held notes and recovered words. Choose a time to listen. The list appears only when there are intervals to review. Choose **Latest take** to load that take’s lyrics. **Lyric review.json** keeps the automatic estimates and **Words.json** in the take holds the aligned words.

When a repeated line has several words at the same instant, Scorework can realign the existing line to a matching passage. If the first retry misses a line, it listens with the surrounding words at two speeds. It keeps suggestions only when both passes agree on the words and timing and match the preceding line. This can recover a quiet ending. Check overlapping voices, screams and fades by ear. Mixer captions clear after the last aligned word during instrumental breaks.

During a fresh cross-check, Scorework also compares groups of at least three similar sung passages. It listens to aligned repetitions at two speeds and can use the result to repair a missing word or a misplaced line. It keeps differences that have strong evidence in an individual verse. To recheck an older session from its first automatic transcript, choose **Saved automatic words** with **Cross-check lyrics** on. A hand-edited transcript keeps its own wording.

On a saved session, **Latest checked words** reuses the latest automatic take, **Saved automatic words** starts from the session’s original recognition and **Recognize again** runs recognition from scratch. **Saved vocal edits** can supply corrected original words and response timing. Changing text here cannot replace the words the recording contains. For new lyrics, use **Edit vocals → Render changes** or switch off both reconstruction options and generate a new voice from the score.

For a song in another language, disable **Automatic lyrics · English**, or select **Audio only · No lyric guide** in the performance dialog. This keeps the recorded language through spectral reconstruction. It skips English transcription and voice profile training. The same choice works for instrumentals. To hear just the generated instruments, mute **Singing** and **Backing** in Mixer.

### How it works

The virtual band, additive guitar and **Guide Vocal: CHiAKi (DiffSinger) v1.8.1** with RVC provide the starting sounds. The renderer follows frequency magnitudes from each isolated track, estimates new phase on overlapping sections and matches the stereo mix and loudness over time. It covers the whole timeline, including notes, breaths and unrecognized words missing from the score. It never adds a copy of the input waveform to the output. The result remains closely derived from the recording and can reproduce leakage, echoes and recording artifacts. The backing track is an estimate guided by the synthesized harmonies.

Choose **Project files → Mix report** to view **Stereo review.txt** inside Scorework and open the mixer. It compares the rendered audio with the recording. It reports spectral similarity, pitch-class similarity, level changes and stereo width. A high score is expected because the renderer uses the original frequency magnitudes. These values cannot establish singer identity or how many lyrics or notes are correct. Use A/B playback to judge the result.

### Check a reconstructed voice

When there are aligned lead phrases, Scorework checks how often the lead or the combined vocals become quiet during activity in the separated voice. With the optional local WavLM model, it also compares the **Singing** fader with the separated vocals. Open **Project files → Mix report** for mean cosine similarity and the count at or above 0.90. Use **Show details** for the lowest scores and the average from comparing different times in the song. Choose **Compare audio → Jump to** to listen to the lowest two matches in each group.

- **Lead phrases** use the guide's start time and duration. Phrases under half a second or over 15 seconds are omitted.
- **Active 3 s windows** check the timeline independently of the score. Windows with a mono standard deviation above 0.035 are included, with the last partial window included if longer than a second.
- **Quiet lead** and **Quiet lead and backing** count 10 ms frames. The separated vocal must exceed 10% of its 99th-percentile RMS and the compared signal must fall below 7.5% of its own 99th-percentile RMS.

The same words, timing, pitch and source spectra all influence these comparisons. Backing voices and leakage can also change the result. A cosine of 0.90 is a listening cue. It does not imply 90% accuracy or predict how new words will sound. The optional **Vocal comparison.json** stores scores, counts and times. The comparison discards speaker embeddings when it finishes.

The first run can take many minutes on CPU. Keep several GB of temporary space available for a typical song. If a render stops after transcription, reopen the saved session and use **Generate music**. If the original file has moved, the saved stereo stems can still supply the reference balance. Choose the original file when the mixer asks for it. A missing vocal guide falls back to spectral reconstruction. Check the warnings in **Performance.json**. Keep the hidden voice profile and phrase cache private.

## Generate a performance with singing

1. Choose **Generate music → Play the transcribed notes** in a saved **Song with vocals** or **Separate tracks** project. Choose a lyric source and a singer, or select **Instrumental only**.
2. Choose **Generate music** in the project tools. Scorework reads the saved six parts or separates the recording locally if needed. The optional **Edit vocals** window lets you import timed lyrics or correct an existing line. Select a line and choose **Play line** to check it. Use one timestamp per line, such as `[00:04.25]Hello there`. Put the entire text of an overlapping response in parentheses, such as `[00:05.50](Hello)`. Choose **Save lyrics**, then **Generate music**. The session keeps these edits in **Vocal cues.lrc**. It preserves the first automatic lyrics and existing renders. To start over from the original, import the session's **Lyrics.lrc**. Open an existing session without edits to use its **Words.json** automatically.
3. Choose **Compare audio**. Expand **Track levels, mute and solo** to control individual tracks. Press **B** for the generated performance and **A** for the recording. Try **Solo** on Singing, Backing or Keys while looping. Use the main player’s track list to listen to individual generated tracks outside the mixer.
4. Find the mix, six or seven generated FLAC tracks, **Arrangement.mid**, **Arrangement.json** and **Performance.json** under **Project files** or **Open folder**. **Generate music** saves another numbered folder. The newest complete version appears in the player. The original lead sheet stays available. Sessions with a timed Song review can also show **Vocal lead sheet**. This updated copy places the latest lead words under available notes. Words without a nearby note and overlapping responses stay in the timed lyrics and audio.

#### Try a clearer vocal take

Under **Play the transcribed notes**, choose **Clear words**, **Studio voice**, **CHiAKi**, **RVC · CHiAKi conversion**, **RVC · Light blend** or **RVC · Strong blend**. Select **Try a second take for unclear words**. Scorework will offer to install the local lyric reader if needed. Leave this option off for faster generation.

Scorework listens to each short lead line without giving the reader the lyrics. If the words disagree, the singer tries a different articulation with the same notes and timing. Scorework keeps the second take only if the reader hears fewer errors, recognizes at least half the words and the sound passes level and continuity checks. The extra takes use disk space in the project's phrase cache. Long lines, backing harmonies and full stereo reconstruction skip this pass.

The project summary shows how many lines were checked and changed. Open **Edit vocals → Check flagged lines** to listen to entries marked **Check sung words**. A reader can miss a clearly sung word or mistake an unclear one, especially in a dense mix. When you generate again, Scorework can reuse checks from the last performance if the words, timing, audio, reader and processor setting still match.

Scorework transcribes each instrument and estimates drum hits. Where the detected keyboard pitch agrees with the lead sheet, it can use the sheet to refine attacks. The virtual band uses electric bass, drum kit, guitar, piano and layered brass and synth keys. The Keys part represents the catch-all Other track. Instrument choices are presets. The original playing style, effects and exact instrument sounds will differ.

Under **Guitar**, choose **Follow bends and overtones** to follow vibrato, bends and the changing intensity of up to 36 peaks about every six milliseconds. Scorework fits oscillator levels at several time scales and saves the frequency and level curves in **Arrangement.json**. All oscillators start with generated phases. The sound is newly synthesized and follows the separated performance closely, including some separation errors. The alternative **Play written notes** uses muted, overdriven and lead patches. Per-string MIDI pitch wheels let one note bend while another holds. The MIDI guide is more approximate than the additive rendering.

Under **English lyrics**, choose **Recognize again** to ignore both saved edits and the old automatic words. This writes fresh lyrics in a new performance folder. **Saved vocal edits** uses the session’s edited cues. **Instrumental only** skips the singers.

### Running RVC locally

Choose **Generate music** in a Song session. Select **Replace the lead vocal only** to keep an existing arrangement. Choose **RVC · Ensemble** for a comparison or **RVC · Match original timing** for a converted lead without Nishiren. For an entirely Nishiren-free performance, select **Play the transcribed notes** and choose CHiAKi alone or one of the RVC conversion, blend or original-timing modes. Check the lyrics setting before generating, as a full render can read saved corrections. **Edit vocals** offers CHiAKi, conversion and blend modes for line or word replacement.

**Guide Vocal: CHiAKi (DiffSinger)**, v1.8.1. [Official terms and credits](https://chiaki.ch/en/character/chiaki). CHiAKi supplies the conversion guide. In the Duet and Ensemble mixes, Nishiren is separately rendered, then combined in the mixer. Its audio never enters the converter. The voicebank permission covers CHiAKi. It does not grant rights to recordings, songs or other singers.

The first use analyzes the local separated vocals with HuBERT and RMVPE, then adjusts the RVC v2 content encoder and flow for 450 CPU updates. The vocoder stays frozen. This is a custom Scorework implementation of RVC with retrieval in the model’s latent space, not an Applio project. It reuses the fitted profile and cached renders. A CPU-only machine can take several minutes for a new song. Pitch estimates are spaced 10 ms apart. They are estimates and can include harmonies or separation artifacts.

Keep **.local-rvc** and **.generated-phrases** private. They store recording-specific voice data and synthetic clips. To clear a profile with the app closed, remove the session’s .local-rvc directory. Scorework will rebuild it on demand. Removing caches does not delete published takes. Use the source-only archive for code review and keep the Music and model folders out of version control.

### Quick rebuild from an existing take

**Generate music → Rebuild from the latest take** keeps the latest arrangement, follows isolated track magnitudes and rebuilds the lead with CHiAKi and RVC. It requires the six stems and a vocal take. It skips the longer full-song stereo and mastering passes. Use original lyrics here too.

### Re-sing the lead

Open **Generate music → Replace the lead vocal only** to keep the last take’s lyrics, melody, timing, backing vocals and instruments. If the singer needs a missing vocal reference, **Prepare tracks and generate** first separates the missing tracks from the original recording. The new take receives a fresh master gain and a new folder. Choose **Play the transcribed notes** to apply saved cue changes or recognize lyrics again.

| Lead singer | When to use it |
|---|---|
| **CHiAKi · Guide only** | Synthesize with the English CHiAKi voice and follow the source’s broad EQ. |
| **RVC · CHiAKi conversion** | Use only the neural conversion on the lead. It may soften consonants and long syllables. |
| **RVC · Light or Strong blend** | Layer the converted singer with the CHiAKi guide, lowering the converted voice at consonants. Use these for changed words. |
| **RVC · Match original timing** | Restrict retrieval to the corresponding phrase, favoring nearby sounds. For original lyrics only, since original words may remain audible. |
| **RVC · Duet with Clear words** | Mix the time-aligned conversion with a separate Nishiren lead. |
| **RVC · Ensemble** | Use the separate Nishiren lead, a CHiAKi conversion double on verses and SoulX-Singer on recurring word pairs. Single-word lines keep Clear words alone. |
| **Hybrid** | Keep the pronunciation of Nishiren and add a quieter SoulX-Singer voice on sustained notes. Repeated lines use a stronger double. Both local singers must be installed. |
| **Clear words** | For English diction. Nishiren synthesizes the notes and phonemes. A 15-band equalizer follows the broad tonal balance of the separated voice. The singer can sound different from the recording. |
| **Match tone** | For vocal character. [SoulX-Singer](https://huggingface.co/Soul-AILab/SoulX-Singer) takes a short local vocal reference and follows the detected melody. Time-varying EQ further adjusts tone. Listen for softened consonants. |
| **Match source** | Use SoulX-Singer with the same short vocal reference and no additional EQ. |
| **Studio voice** | Use the unconditioned Nishiren singer with no reference or source EQ. |

**Hybrid** uses the saved notes, timing and lyric syllables for both singers. In verses the two voices have separate EQ. The second singer fades in after the syllable attack and fades out before the next one. Phrases sharing a two-word sequence across three or more lines use a joint EQ and a stronger double with short room reflections. A one-word phrase keeps Clear words alone. The repeat detector can treat common word pairs as a refrain. Listen for softened or doubled consonants.

To try Hybrid, open **Generate music**, select **Replace the lead vocal only**, choose **Hybrid** and click **Generate**. After a Hybrid take, the performance dialog selects Hybrid again. Studio words takes priority for lyric edits when its models are installed. Editing with the recorded band changes only the selected passages. Full generation keeps the instrumental and backing parts synthetic. The two singers use separate caches. The first run can take longer if either singer needs to synthesize new material.

The lead render uses synthesized audio only. Reference matching uses a short sample for conditioning, and EQ follows slow changes in frequency balance. Neither mixes in recorded samples. Full renders with CHiAKi or RVC use CHiAKi for backing. Re-singing only the lead keeps the previous backing voice. Other full renders use Nishiren. The pretrained voice models stay fixed. Scorework stores reusable synthetic phrases in the session’s hidden `.generated-phrases` directory. Deleting the cache will make the next render slower.

Use the player’s track list to compare the latest lead with up to three earlier takes. The player keeps your position. The mixer offers the newest complete take and saved lyric edits. Replace the lead vocal only requires a saved arrangement and vocal cues, plus the original separated voice for modes using the source. Select **Edit vocals** for word changes. The edit singer can be chosen independently.

The singer uses English words, estimated syllable durations, volume and the vocal pitch curve. Scorework aligns letters to the voice, preserves consonants, adds vibrato on sustained vowels and estimates release timing. The Backing fader combines explicitly timed responses with inferred harmony on repeated refrains and passages with a second detected pitch. Chord tones help fill gaps. A wide stereo image on a held single word can add a lower supporting voice. Harmony parts sit behind the lead and independent responses come forward. These supporting vocals are an arrangement and can differ from the actual backing singers.

The singer can mispronounce words or miss harmonies. The MIDI file contains a vocal guide and lyrics. Listen to the FLAC for actual singing.

### Change a sung word

Open **Edit vocals** in a song or separated tracks project. If you have no vocal take yet, choose **Generate music** with lyrics. If a take is missing its six source tracks, **Prepare tracks** rebuilds the missing files from the original recording. Both paths return to the editor when a timed vocal is ready. You can also import an LRC file or enter timed text.

**Save lyrics** (Ctrl+S) writes the timed text, updates the editable lead sheets and closes the editor. It leaves the audio unchanged. Use **Render changes** to sing new words in the current take, or **Save and generate** for a [new timeline](#change-a-start-time-or-merge-lines).

**Voice settings** holds the singer, tone matching, word checks and saved takes. Choose **Latest take** to load the generated words or **Last edit** to reopen a saved version. For multiple edits, choose **Saved edits…**. **Keep prior audio** reuses unchanged words whose timing, pronunciation and singer reference still match. Clear it to re-sing those words. Each render saves a new numbered mix.

1. Select a line and type in **Edit line**. Press Enter in the table to edit the line, then Enter in the field to advance. **Play line** plays the current track. Use **Timed text** for timestamps and backing responses in parentheses.
   - **Find and replace** (Ctrl+F) highlights matching lead words in either view. Select words before pressing Ctrl+F to search for them. Press **F3** or **Shift+F3** to move between matches. Enter and Shift+Enter also work in the search field. Press **Esc** to close the search.
   - Click a highlighted word in the table or select it in **Edit line**. **Replace** changes that occurrence and moves to the next one. **Replace all** changes every matching lead phrase. A phrase can span lines when the replacement keeps the same word count. Timestamps and separate backing lines stay in place.
2. Keep **Studio words** selected in **Voice settings**. **Only changed words** keeps the edit small. Inserting or removing a word can require a neighboring syllable for timing. Turn the option off to re-sing the line. Select a word in **Edit line** and choose **Pronunciation** to go straight to it. Without a selection, Scorework looks for a changed word on that line first. Leave the source on **Auto** to sing it automatically.
3. Choose **Timing and preview**. Listen to the isolated singer or a complete mix. Turn off **Include nearby words** to hear the precise interval. The player stops at the end of the excerpt. Drag either edge of the highlighted waveform to trim it or drag the middle to move it. The numbers above are seconds. Click an edge and use Left or Right for 10 ms or Shift with the arrow for 1 ms. With the waveform focused, press Space to listen. **Reset timing** restores the row’s starting times. Use **Sing as** to try a familiar spelling or break up a name without changing the displayed lyric.
4. Choose **Apply timing** and **Render changes**. The first render of new words takes longer on CPU. Scorework stores the mix as a new numbered FLAC, with matching LRC captions, a JSON edit record and a folder containing the edited vocal tracks. It remembers reviewed times for the same word slots on the same take.
5. In **Compare audio**, choose the **Lyric edit** as source B. Press **A** for the recording, **U** for the unedited reconstruction and **B** for the edit. The latter two share the same band, faders and gain. Click a flag at the top of the waveform, use **Jump to…**, or press **[** and **]** to step through changes. Press **L** to loop the cut and a little surrounding music. Solo **Singing** or **Backing** to listen closely. Click below a flag to seek freely. To reopen the newest edit paused near its first change, run `scorework --compare-edit "/path/to/session"`.

To keep a name, accent, number or foreign word in the printed lyrics, type the desired spelling and choose **Timing and preview → Voice and mix settings → Language** for its pronunciation. This setting applies to the selected cut. English handles accents and reads simple integers. Choose a language such as Italian for **caffè** or Greek for **πίτσα**. Alternatively, leave Diction on **English** and type a phonetic spelling into **Sing as**. The spelling in the score and captions stays intact.

The additional languages use the optional local [eSpeak NG](https://github.com/espeak-ng/espeak-ng) library for pronunciation. The singers approximate the sounds using their English voices. Listen to the result with **Other previews → Edited word without music**. This control affects replacement words only. Automatic lyric recognition still expects English. The app skips the English word check for other languages and for spellings with digits or non-English letters. The voice and band measurements remain available.

**Check the fit before singing.** As you type, Scorework estimates the syllables, stress and time the new sounds need. Open **Timing and preview** for the selected word's estimate. **Next issue** steps through possible problems. Short consonants and long held vowels can have the same written duration, so treat this as listening advice. A different stress pattern can change the rhythm even when both words have two syllables.

**Fit word** uses a little of the neighboring vocal time if a word needs more room. **Fit tight words** tries the same for all crowded changes. **Undo fit** restores the previous timing. These controls leave the waveform cut, other manually timed words and the accompaniment in place. If there is too little space, try a shorter pronunciation under **Language**, or adjust the phrase. The app warns before a change that the singer cannot fit.

For a short word with extra syllables, choose **Timing and preview → Phrasing → Give word room**. This changes how long the replacement is sung. The original waveform selection stays on the word to remove. Set a negative **Start** to begin earlier or a positive **Length** to hold the word longer. The dialog shows the available length. **Reset** returns to the original phrasing. **Other previews → Edited word with music** auditions the result and **Play** still checks the cut on the selected track.

Phrasing is optional. It can move up to 580 ms of nearby singing on each side, including harmonies. Changes are limited near other edits and the ends of the recording. The instrumental timeline and levels stay fixed. A longer word can still sound crowded. With **Keep prior audio**, a new length requests a fresh performance of that word. Other unchanged takes can still be reused.

Under **Timing and preview → Voice and mix settings → Variation**, pick **Take 1** through **Take 4** for a different performance of just the selected word. **Other previews → Edited word with music** plays it with the reconstructed instruments. **Other previews → Edited word without music** plays the new vocal and harmonies. Turn off **Include nearby words** to trim either preview. The dialog keeps the four most recent previews in memory. **Stop** cancels a preview. The first pass skips the final equalizer, alternate voicings and speech checks, so the finished take can sound different. This preview uses the unedited performance for the surrounding words. Changing takes on one line leaves the other choices alone. A pitch-only change keeps its earlier singer and has no take selector.

### Change a pronunciation without changing the lyric

Open **Edit vocals → Pronunciation** and select a single word. **Auto** uses nearby words when it can tell which reading fits, such as *we live here* and *a live show*. Choose **Hear spoken example** to hear the sounds with a local speech voice. This quick example plays without the melody or singer effects.

- Open **Pronunciation source** to choose another dictionary reading. For a name, choose **Sing as…** and type a spelling the singer can pronounce. The lyric, captions and sheet keep your written word.
- To change just this occurrence, leave the other rows alone. **Use for all matches** applies the choice throughout these lyrics. **Reset to Auto** removes the override.
- **Keep and review timing** opens the word editor. Choose **Compare clip** to hear the generated singer with the music. For a buried attack, try **Voice and mix settings → Blend → Clear consonants**. This option shapes the new word over the existing band. Listen for both the opening consonant and the release.

### Assign a recording to a word

Press **Ctrl+Shift+R** in a song or right-click **Edit vocals → Pronunciation** to open the most recent Studio words edit. Use **Restore draft** for assignments you saved without rendering. The command-line shortcut is `scorework --word-recordings "/path/to/song session"`.

Inside **Edit vocals**, choose **Pronunciation** or press **Ctrl+Shift+R** for the current lyrics. Each lead word has its own row, including repeated words. Select **Edit word** or double-click **New lyric** to change what should be sung. **Auto** generates changed words and keeps unchanged audio. You can also give an unchanged word a new delivery.

1. Select the destination row. Hold Ctrl or Shift to select more rows. **Select matches** finds every position with the same new lyric, including other lines.
2. Choose a saved take or make a new one. **Record my voice** uses the default microphone only after you press **Start recording**. Say or sing a short word, then stop. The limit is eight seconds. **Import audio file** opens local audio, including WAV, FLAC, MP3 and M4A. Set **Start** and press **Load** to move through a long file.
3. Drag the edges of the highlighted region or type the **In** and **Out** times. These times are relative to the displayed window. **Preview** plays the selection. Turn on **With context** to hear up to 0.35 seconds on each side as the playhead moves. Only the highlighted audio is saved. **Find word** can suggest a trim for a single English dictionary word. Listen to both edges, especially with a quiet consonant.
4. Choose a delivery, give the take a name and select **Save and assign**. For example, save a clipped version as *Pizza · short* and a longer one as *Pizza · held*. **Scream** helps keep a rough delivery and avoids retuning a shouted voice insert. For a convincing scream, start with a recording of one.
5. To reuse a saved take, choose it from the list and click **Use for selection** or **Assign to all matching lyrics**. **Also replace lyric text** uses the words saved with the take. Clear it to keep a different spelling at the destination. **Reset to Auto** releases just the selected positions. Each placement uses the timing of its own line.
6. **Keep changes** saves a local draft of the words and assignments for the active performance. Use **Restore draft** to reopen it. **Keep and review timing** also opens the timing editor. Use **Compare clip** to check the result with the band before committing to a render. Each **Recording** dropdown can switch between takes and **Auto**. A recording in **Use voice** mode supplies the sound directly, so the singer controls for that row are disabled.

| Choice | What you hear |
|---|---|
| **Pronunciation** | The generated singer follows the take’s stress and timing. The example waveform stays out of the mix. **Read English sounds** compares a single word with dictionary pronunciations. If the sounds differ, it rechecks short selections using slightly different frame positions. If those readings disagree, the reader can try extra silence on both sides without moving the trim handles. If the ending is unclear, move the right edge later and try again. If the results disagree, the dictionary is selected. Choose **Use detected** or **Use dictionary** to switch, or edit the English ARPAbet codes. **Hear sounds** speaks the sounds in the box. **Preview** plays your recorded take. **Sing as** takes priority. |
| **Use voice** | The recording itself, fitted to the destination duration and, where reliable, the melody. Use a clean vocal since any background sound in the selection can carry through. Large stretches can blur the attack or release. |

These are reusable examples. Scorework does not train a new singer or modify model weights. A guide can influence rhythm without getting every sound right. Check short words, breaths, overlapping singers and heavily distorted vocals by ear.

**Choose from this song** searches the original timed lead words. Try a word, a few words from one line or a timestamp. Exact matches come first, ordered by how closely their estimated duration and pitch fit your selection. If your new lyric already appears elsewhere, the picker starts with that search. The length shown next to each match is an estimate. Compare **Selected** with **Target** as you trim. **Large stretch** means the take may sound unnatural at the target length. **Window start** and **Load** let you move to another time. **Go to match** returns to the selected occurrence. No audio is assigned until you choose **Save and assign**.

Choose **Generated vocals** to copy from the reconstruction or **Isolated singer** to use the separated original voice. The latter can contain some background music.

**Exchange two words.** Ctrl-click two unchanged, unassigned lead rows. Compare their durations at the bottom of the window. **Swap words** exchanges both lyrics and generated vocals. Open the arrow beside it for **Isolated singer** to exchange the recorded syllables, or **Lyrics only · Auto** to sing the text at its new positions. Try Auto first when the durations are very different. For two occurrences of the same word you can swap how they sound.

For audio swaps, Scorework reads both recordings before assigning either one and keeps the measured positions. Listen to both cuts in **Timing and preview**. **Reset to Auto** keeps the changed words and clears the selected recordings from those positions. They stay in your library. **Undo** steps back one action at a time.

**Generate speech** is optional. It uses [Qwen3-TTS 0.6B Base](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base) on the local CPU with a short isolated line as a reference. Pick the language and a clear line. **Auto fit** can retry with **Tone only** when English sounds look uncertain or extra words are detected. You can choose a different reference, method or take and generate again. Preview it first. Speech may drift from the sung melody, repeat part of a line or turn into a held vowel. It becomes a recording only when you save it. Unassigned lyric rows continue to use **Auto**.

Recordings and drafts live under **Word takes** inside the song session. Each saved take keeps the selected audio and its details. Cancelling a later assignment leaves earlier saved takes available. Keep these files private and include the folder when moving a session. An unavailable assignment is flagged so you can restore its folder, choose another take or select **Auto**. The song and recording stay local.

### Compare a few seconds

For a saved lyric edit, press **Ctrl+Shift+L** in the main song window or right-click **Edit vocals → Compare last clip…**. Scorework opens a paused preview of the first change in the latest compatible Studio words edit. Use the arrows or the list of edit times to visit other changes. A different passage loads as a short, paused clip, keeping your loop, source and vocals settings where available. If the current performance has no such edit, the shortcut opens Edit vocals.

**Timing and preview → Compare clip** opens a paused player with synchronized versions of the same passage. It uses the final processing selected in Voice settings. Switch between the recording, the previous mix and the new version without losing your place. Choose **Save clip…** to write a stereo WAV. You can listen before rendering a full mix.

**Other previews** offers quick versions with or without music, short before-and-after comparisons and the finished vocals or mix on their own. Quick versions skip tone matching and word checks. The **Save clip…** button appears after a finished comparison is ready.

### Blend a changed word with the instruments

Select a word in **Timing and preview** and choose **Voice and mix settings → Mix**. **Apply mix to all** copies the setting to the other changed words in this review. A change to one performance of a repeated word can stay independent of the others. Click **Apply timing** to keep your choices for the render.

- **Smooth** is the default for new edits. It reduces vocal overtones that stand out against the previous voice and the instruments, then eases into and out of the word. With English word checks enabled, Scorework checks the new mix again when the reader heard the word in the first mix. If it loses the word, it tries softening the onset or using less processing. It keeps the original edit if neither helps.
- **More band** places the vocal further back. Try it on a dense chorus and listen for quiet consonants. This setting can reduce intelligibility.
- **As sung** plays the edit before these adjustments.

All three use the same singing take and leave the instrumental tracks in place. On a wide chorus, **Smooth** also adjusts the stereo harmonies to make room for nearby instruments. The sides change together in opposite directions, keeping the lead in the center. Centered vocals skip that step. With tone matching available, Scorework checks the lead against the isolated singer after smoothing. If the voice shifts too far, it uses gentler EQ on the lead while keeping the stereo treatment. Very short words and words with changed timing can lack a reliable comparison.

The settings also work with recorded words. Pitch-only changes keep their existing mix. The **Auto blend** menu controls the performance style and harmonies separately.

The clip player loads all three settings together for a single vocal change up to eight seconds long. Click a mix setting or press **M** while listening. The player keeps the beat and changes the setting for that word in Timing and preview. B and C both use it when comparing takes. With several changes in one preview, set the mix for each row in Timing and preview first. **Check clip** measures the selected version. A cached check for a different version stays with that version.

**Match levels** compares quiet and loud passages around the edit. The player turns down the louder side of the comparison. All generated takes share the same playback gain, so the band stays level when switching B, C and U. The recording is matched separately for full mixes and vocals. If levels are already close or the comparison is uncertain the switch is disabled. Playback gain does not change saved audio or word checks.

**Fine-tune a word** by opening a single edit in the clip player and pressing **T**. Start the loop with **Space**. **B** bypasses the sliders while keeping the chosen automatic mix. **V** isolates the voice. Listen in the mix before choosing **Use settings**. The player reloads that word and you can run **Check clip** again. Choose **Apply timing** in Timing and preview to keep the controls for rendering. Settings stay with that occurrence across takes. Changing the mix keeps them. **Reset all** returns to the automatic mix. Cancel leaves the previous settings alone.

| What you hear | Try this |
| --- | --- |
| A vowel sounds too heavy or hollow | Adjust **Body** in small steps. Smooth also compares sustained harmonics with the previous singer and leaves brief consonants more room. |
| A word jumps out of the band | Reduce **Vocal level** by 1 dB. If the whole word sounds too sharp, lower **Brightness**. |
| An “s” hisses or the ending gets lost | Adjust **Consonants** in small steps. It targets short, bright sounds and leaves most sustained vowels alone. |
| A harmony spreads over the guitar | Lower **Stereo width** toward the center. A centered voice stays centered. |
| The syllable or pitch itself is wrong | Change the pronunciation, choose a recording or another take, or edit the note in the vocal sheet. |

The five sliders change the vocal only. Peak protection may reduce large adjustments. The player shows how much was applied. A separate vocal track can have less headroom than the full mix, so check the final preview after choosing **Use settings**.

In **Timing and preview**, **Voice and mix settings → Fine-tune voice** opens the same controls. A dot beside the word marks a manual adjustment. Click an adjusted row to copy its sliders to matching lyrics or to all vocal edits. Recordings, timing, mix choices and pronunciations stay independent. The menu also lets you reset one or all words and undo the last change during this review.

| Key | Action |
| --- | --- |
| Space | Play or pause |
| A | Original recording |
| U | Generated performance before the edit |
| B | Edited performance |
| C | Other take when comparing two deliveries |
| M | Switch between As sung, Smooth and More band for this word |
| L | Match listening levels |
| T | Open Fine-tune for a single changed word |
| V | Switch between the mix and vocals |
| R | Restart the current passage |
| [ and ] | Select the previous or next edit anywhere in this draft |

**Save clip…** in the player exports one pass through the active loop. Choose a single version or a before-and-after comparison, including B and C when both takes are loaded. The file follows **Vocals only**. A word loop saves just the word. Choose **Play once** for the whole excerpt. Saving a clip leaves the draft and full song alone.

Click or drag on the waveform to seek. Loop just the selected word to judge the consonants. Then loop the word with context to hear how the attack, vowel and release sit against the beat.

For one replacement, choose **Try take 2** in the player to audition a different delivery. Press B and C to switch between the two performances at the same time. **Use take** selects the one you want in Timing and preview. Closing the player or stopping the preview leaves the draft unchanged. To compare takes of one word in a passage, first turn off **Compare nearby edits**.

If you have saved recordings, **Try recording…** lets you hear the word with a different value. Choose **Auto**, a pronunciation guide or a recording’s own voice. B plays the new choice. C returns to the previous one at the same moment. Click **Use B** or **Use C** to select it in Timing and preview. The **U** key always plays the generated song before the edit. For a recording assigned to unchanged text, use U to hear the unmodified word.

For a single English word with a weak pronunciation, **Generate speech → Auto fit** can also try up to two other takes with the same reference line. A separate check flags a weak final consonant. Similar sounds can fool this check. Preview the result before saving it.

When changes are close together, **Compare nearby edits** can include up to six edits within eight seconds. Leave this off for a faster comparison of one cut. The displayed check follows the selected word. Other changes outside the group use the unedited performance. A later render with different changes or settings may sound different.

**Timing fits** means the estimated syllable count, stress and available time line up. Listen for pronunciation separately. If a reader flags the mix, vocals or word alone, try **Take 2** for this cut, try another guide, or enter a phonetic spelling under **Sing as**. The lyric on the sheet keeps the original spelling you entered.

- **Check clip** runs a second local reader for English words when installed. It listens to the actual clip without the intended lyric as a prompt. In the isolated word it requires the whole answer to match. In a line it looks for all the changed words in order. A repeated word needs a separate occurrence for each edit. Very short words, stylized vowels, heavy effects, shouts and echoes can fool either reader.
- Choose **Readings…** after the check to see the transcript of the mix, the vocals and the selected word. An extra occurrence may be an unedited lyric, a sung echo or a mistake by the reader. These short transcripts stay in the open review. Loop **Edited mix**, **Edited vocals** or **Word alone** to hear the checked interval. Click again to stop. Closing the review returns to the previous position. Check each take separately when comparing B and C.
- **Compare with Qwen3** asks the optional Lyric reader to listen to the same audio without a text prompt. It uses the model device selected in Settings. Compare both readings by ear. This check leaves the audio, the lyric and the first reader’s scores alone.
- **Voice on word** compares the isolated singer with just the edited word using WeSpeaker. **With context** adds neighboring singing, where unchanged words can raise the score. Cuts under 370 ms can have no word score. The earlier **EQ fit** uses WavLM, which helped adjust the tone. A high EQ fit can still come with a low independent voice score or an unclear lyric. None of these scores represents a percentage of accuracy.
- **Backing unchanged** checks that the mix difference is accounted for by the vocal difference within rounding. The accompaniment can sound more distant when a new word masks it. Listen to the full mix as well as the solo.
- **Vocal timing difference** summarizes when energy builds and fades within the word. Smaller values indicate closer timing. For layered harmonies, the pitch readout counts shared voiced frames within a semitone. It shows separately how many of those frames also match the original octave.

Scorework keeps recent generated clip changes and measurements in the session’s hidden `.word-previews` folder, up to 96 MiB. It reads the original and the surrounding audio from their files when you reopen a clip. A change to the source, timing, models or rendering settings can require a new preview. You can remove this folder with the app closed. Keep all session folders private when sharing code.

### Choosing a guide

**Context guide** asks the phrase singer to fill the changed interval between its generated neighbors. The model has a little space at each edge to articulate the transition. Try this manually when a standalone word interrupts the line. Compare the result with **Auto guide** since the new sounds can be less distinct on a short note.

For octave harmonies, Scorework can emphasize an upper voice already present in the new held vowels. It rechecks clarity, timing and pitch before accepting the change. The exact octave and the pitch class are reported separately.

When the local phrase singer is installed, **Auto guide** chooses a way to sing each change. **Line guide** sings the surrounding line and keeps just the selected interval. **Word guide** sings the new words in their own time slot. **Pitch guide** sends the isolated pitch curve to the same singer, including small slides and vibrato. It works best on a clear lead and may follow the wrong voice on a duet. **Note guide** follows the notes directly. Try the line first for a held chorus, the word for a fast entrance and the notes for a long line or a missed consonant. During an automatic render, **Check words** can try the other guides if it misses the intended word in the band. An explicitly chosen guide stays selected. **Review edits** shows which guide sang each word.

For a long note, try **Timing and preview → Voice and mix settings → Guide → Hold last syllable**. The note singer shortens long lead-in syllables so the last vowel can carry the note, as in *re-TURN*. The word still ends on the same beat. Short syllables and one-syllable words keep their normal timing. Choose **Note guide** to compare without changing the singer or variation.

When a short English word gets lost in the band, **Auto guide** can try one more delivery. It checks the mix, the vocal line and the word alone, then compares singer tone, timing, pitch and level. The check can take extra time. You can still choose a guide, a specific alternate take or a recording yourself.

For a layered chorus, try **Ensemble guide**. The singer uses a noisy encoding of the previous reconstruction’s lead and backing voices to recover their timing and harmony while singing the new words. The instruments stay on their own tracks. Listen for traces of the old vowel, especially when the syllable count changes. **Word guide** gives the model more freedom to pronounce the replacement. **Auto guide** can start with the ensemble on held octave harmonies and try other guides when **Check words** misses the change.

When the dominant voice switches between two registers, **Octave guide** sings the lower melody separately and layers it with the re-sung ensemble. **Auto guide** checks for both a wide octave harmony and a sustained pitch jump before trying this. If the two singers disagree on the consonants, try **Pitch guide** to hear the lower line, or **Ensemble guide** to keep just the group. On a repeated line, the app can trim a few milliseconds earlier when the previous hiss ends early. Cuts you have reviewed stay fixed.

With **Check words** on, the automatic guides can also try a lower part generated for a matching chorus line. The other line can stay unedited. The singer rehearses the replacement there only when the original words, timing and melody match closely. The editor also checks the lower melody and the approximate beat between two clear syllables. Only the newly sung lower voice moves between lines. Each occurrence keeps its own harmonies and backing. For a rough vocal the app also checks whether the singer's natural shout preserves clearer consonants. Look for the part or shout used in **Review edits**.

For a clear solo, Scorework checks whether the new singer landed on the original note. It corrects a consistent shift only if repeating the pitch measurement confirms a closer match. **Review edits** shows the median pitch error in semitones before and after the correction on the shared sung frames. This check comes before any deliberate note changes sent from the sheet. Noisy voices, wide harmonies and uncertain estimates can skip this step.

For a large, stable pitch drop in a clear voice, Scorework can adjust individual cycles on the vowels. It leaves breaths and consonants at their original speed. The app checks the corrected pitch before using the result. A very short original still has no speaker score even if the new word is long enough to measure. For longer retimed words, the tone fit uses the isolated reference at the new timing. **Check saved audio** compares the actual old and new word intervals.

On a multi-syllable word, the pitch guide can correct a single off-key syllable. It checks for a strong pair of harmonics before following a quieter singer into a different register. With **Check words** on, clear solo lines also show the number of voiced frames within a semitone in **Review edits**. Each frame spans 10 ms. Unvoiced consonants, missing pitch and most group vocals are excluded. This measures the melody only. If the first correction still obscures the word, **Auto guide** can try a second natural take.

**Auto blend** adapts the vocal arrangement to each word. With **Auto guide**, **Note guide** or **Hold last syllable**, a detected scream or grunt carries over to the new lyric. A long scream stretches the vowel while keeping the new consonants at the edges. A grunt fits the attack and release into the short call. The band keeps playing at the same level. If a cue landed late in a scream, the suggested cut can start earlier than the written lyric. Check the highlighted range in **Timing and preview**. A confirmed trim stays in place.

To change one occurrence, select its row and choose **Voice and mix settings → Blend**. Choose **Sustained scream** or **Guttural grunt** to override the estimate, **Lead forward** for regular singing, **Full harmonies** for a chorus, **Light backing** to reduce doubling or **Shouted** for a rough vocal. A direct recording assigned as the voice keeps its own delivery. A pitch-only edit also keeps its singer.

If the generated singer turned a rough call into a clean note, Scorework can rebuild some of the texture from measurements of the isolated voice. It may sound breathier than the recording. **Compare clip** lets you hear the word solo and with the instruments. Speech recognition can miss a clearly sung word in distorted vocals. **Apply timing** keeps the settings for the render.

For a word with two clearly separated syllables, **Auto guide** can try a small timing adjustment between them. With **Check words** on, it compares the finished takes after mixing the voices. It keeps the adjustment only when the syllable timing improves and the word, pitch, vocal tone and volume still pass their checks. **Review edits** shows how far the syllables moved and flags timing that still needs a listen.

When the original and the new guide are both shouted, the app keeps the new shout's consonants and matches its vowel balance to the surrounding performance. It also leaves small natural dips in a vocal echo alone. The instruments stay on the same timeline throughout.

**Singer reference** under **Timing and preview → Voice and mix settings** applies to the selected cut. **Automatic** uses the nearby isolated voice for the line and word guides. The note guide begins with a clear lead and can try a similar register if a layered line remains unclear with **Check words** on. Choose **Clear lead**, **Similar pitch and tone**, or a specific line yourself to keep control over the choice. **Hear reference** plays a selected line from the isolated vocal. This option is unnecessary for a pitch-only change.

**Studio words** follows the pitch and rhythm of the isolated singer. The optional [YingMusic-Singer-Plus](https://huggingface.co/ASLP-lab/YingMusic-Singer-Plus) model follows the vocal melody in stereo. The note guide uses RMVPE and SoulX-Singer. These paths run locally on CPU and use no Nishiren voice. The app estimates pauses and consonant boundaries, including repeats outside the selection. It transfers the previous performance’s overtone balance, stereo placement and room sound to the new words. The five instrumental parts remain in place at their existing levels. If the combined level dips or swells, the app tries a small gain change on the new vocal alone. It keeps the adjustment only if the average change and the largest deviation both fall. The edit can include a short release before the next word. The mix outside those intervals keeps the original generated samples.

For a short word, Scorework can rehearse quick syllables more slowly and shorten the result to fit the note. For a missed final consonant, **Check words** can test a longer release inside the same time slot. In a gap at the end of a phrase, the app looks for a quieter, delayed repetition of the singer and estimates its tone and delay. The new word supplies the echo. If a consonant still disappears, try a shorter pronunciation or give the word more time in **Timing and preview**.

**Match singer tone** fits a smooth, level-controlled equalizer using WavLM. The displayed cosine is a fit on the changed vocal audio. This model also guides the equalizer, so the value cannot independently verify a singer match. Short words and long lines can have no score. **Check words** uses local Whisper to listen without being given the answer. It can compare several takes. When similar automatic takes miss the word in the mix, the local alignment model can help choose one from the letters it hears in the edited vocal. This leaves the mix check marked for review. Hover over a jump entry for the individual checks. An isolated word can be clear while the mix obscures it. An unconfirmed word can also be audible to a listener. Neither a voice fit nor a recognizer result establishes a percentage of human listeners who would hear the right voice or words.

If you stop a long render, repeat it with the same settings to reuse finished EQ and pronunciation checks. Scorework compares the local audio samples, word and model settings first. The session's hidden `.word-passes` folder holds up to 96 MiB of processed vocal audio and check results. It can be removed with the app closed. Your published takes, original files and drafts are separate.

### Check a saved vocal edit

Select the saved **Lyric edit** in **Compare audio**, then open **Review edits**. Select a row and press **Enter**, double-click it or choose **Jump to word** to move there, paused. To work on one word from this version, select the row and click **Retake word**. This returns you to **Timing and preview** at that word. Try another guide or take, choose **Apply timing**, then **Render changes**. Leave **Keep prior audio** checked to reuse the other performances. Retakes are available for vocal changes on the latest generated arrangement. Older timelines and pitch-only rows are still available for listening. Expand **Voice and mix details** to see how each word was sung, its voice scores and the mean absolute full-mix level difference in 100 ms windows. **Mix** is the local Whisper large-v3-turbo check made while choosing a take. **EQ fit** is the WavLM cosine used during rendering.

**Check saved audio** reads the final FLAC files. It compares all stereo frames outside the edits and checks whether the mix difference can be explained entirely by the changed vocals at the saved gain. This can catch an accidental fade on the band even when the new voice is equally loud. The comparison allows a small rounding tolerance for 24-bit audio. This button also runs two optional checks that do not choose a take or change the music.

- **Recheck** uses Whisper medium.en. **Heard** means that the entire requested word sequence occurred in a short mixed excerpt. **Check** means it was unconfirmed. Select the row to see whether the recognizer heard the isolated voice or the word alone. A repeated word elsewhere in the excerpt can give a false positive.
- **Voice** compares the changed vocals with the isolated singer using a separate WeSpeaker model. **Context** adds up to 1.30 seconds before and 1.18 seconds after the word. Context can score higher because it contains unchanged words. Voice is blank for cuts under 0.37 seconds. Different lyrics, harmonies and short excerpts can substantially lower these scores. Listen for the intended words and the singer’s character separately.

The second check can take several minutes on CPU. **Stop check** cancels it. Completed checks store only numbers and flags in a Review JSON file with the edited tracks. The app checks for changes to the source files and model files before reusing a result. The check never adjusts the sound or writes speaker vectors.

### Change a start time or merge lines

Open **Edit vocals** to work on the timed lyrics you already have. The same controls are available in **Match lyrics → Review**, even when every word matches.

- **Change the start.** Select one line and choose **Edit time**. You can also double-click a time in the table or click a time in **Result**. Type minutes and seconds such as `01:23.45`, or just `83.45`. Use the **−0.1 s** and **+0.1 s** buttons or the down and up arrows for small adjustments. **Reset time** restores the original start.
- **Check it by ear.** **Listen** plays from the new start on the isolated vocal when available, or on the selected audio track. Click **Use playback time** when you hear the word begin. When the preview is stopped, that button uses the main player position. Choose **Set time** when the start sounds right.
- **Move several lines together.** Select the lines and choose **Edit time**. Or pick one phrase that you can hear clearly, choose **Edit time → Move** and select **All lyrics** or **This line and the rest of the song**. Set the correct start for the phrase shown. The preview shows how far every chosen line will move. The gaps stay the same, including any backing responses or blank end cues you move. If a line would cross another or go past the recording, choose a smaller shift. Press **Ctrl+Z** to undo the entire move.
- **Join a phrase.** Select the first line, then Shift-click the last line. In Review you can also drag across lines in either pane. Choose **Merge lines**. Check **First line** and **Last line**. Everything between them is included. Each timed line appears once, even if several words in it need review. The first line supplies the initial time. Adjust the time or wording, then choose **Merge 2 lines** or the count shown. Keep lead and backing parts separate.
- **Undo.** In Review, select the combined phrase and choose **Split phrase** to restore its separate lines and times. The arrows in the right margin show which lines joined the phrase above. Only the combined line is saved. In Edit vocals, press **Ctrl+Z** to undo the last change.

**Save lyrics** keeps the timed text and places the words on the sheet using the new times. To hear a new performance after a timing change, choose **Save and generate** and check **Play the transcribed notes** and **Saved vocal edits**. Generation starts when you confirm the settings. Quick word replacement and pronunciation edits use the line times of the latest take.

### Compare and correct lyrics

**For a new song**, choose **Song with vocals → Full mix**, keep **Automatic lyrics · English** on and click **Provide lyrics**. Paste the words or open a UTF-8 or UTF-16 TXT, LRC, SRT or WebVTT file. Choose **Use these lyrics**, then transcribe. To remove them before starting, choose **Lyrics added → Clear lyrics → Remove lyrics**. You can also supply words in **Generate music** when using recognized lyrics.

**If you have subtitles**, choose how to use their timing. **Match lyrics** keeps the song’s existing timestamps. **Edit vocals → More tools → Import timed lyrics…** takes both words and times from LRC, SRT or WebVTT. Multiple lines at the same instant share a cue. Short gaps stay within the phrase. Check the first verse against the recording, especially if a video has a longer intro. Ctrl+Z reverses the import. **Save lyrics** updates the project and sheet.

**To save a copy**, use **Edit vocals → More tools → Export lyrics…**. Choose LRC to keep your timed text, TXT for just the words, or SRT or WebVTT for a video player. Subtitles use each distinct timestamp as a cue boundary. A blank timestamp clears the text. If the last lyric has no end cue, it stays on screen for up to 4.5 seconds. You can export unsaved edits. Use **Save lyrics** separately to update the project and sheet.

**For a saved project**, press **Ctrl+K** and choose **Match lyrics**, or use **Edit vocals → Match lyrics**. Matching existing timed text works offline without a singer or another model.

1. Paste the full song in singing order, including each repeat. A Genius song link offers **Open Genius in browser**. Copy the lyrics there and paste them over the link. Scorework can remove the page title, contributor count, recommendations between sections and credits. Check the text before applying it.
2. The comparison starts automatically. **Review** shows **Current lyrics** on the left and **Result** on the right. The left side shows the project as you opened it, including unsaved edits. The right side shows what you’ll get if you apply the changes. Both sides scroll together. Switch to **Provided lyrics** to check or edit the words you pasted or opened.
3. Click a row in the table to see that line on both sides. **Play line** or **Ctrl+Space** plays a short clip using the times in Result. Click either word in the table to choose it. **Auto** selects a suggested fix for you. **Review** keeps the current words until you choose. To work through those words, click **Review next**, then use **Keep** or **Use** to decide and advance.
4. You can also type directly in **Result**. Click **Apply fixes** or **Apply changes** to transfer the result to **Edit vocals** as a single undoable edit. If you only kept current words, **Done** finishes the review. Press **Ctrl+Z** in **Edit vocals** to undo the batch.
5. **Save lyrics** writes **Vocal cues.lrc** and [updates the sheet](#lyrics-on-the-sheet). Choose **Generate music → Saved vocal edits** for a new performance. Use **More tools → Import timed lyrics** if you want to replace the timestamps themselves.

**Undo a review change.** Use the curved arrows below the comparison or press **Ctrl+Z** to undo and **Ctrl+Shift+Z** or **Ctrl+Y** to redo. This works for word choices, typing in **Result**, time changes, merging, splitting and resets. A choice for several words counts as one step. Hover over an arrow to see what it will undo or redo.

**Try different lyrics.** Click **Back** in Review to open a blank box. **Resume review** brings back your choices, wording, timing and undo history. Starting a new comparison starts a new history. A second **Back** returns to **Edit vocals** without applying changes.

**Read the highlights.** Rose marks wording that will be removed or replaced. Green marks new wording. Amber flags current words waiting for your decision. The table’s **Result line** follows your choices.

**Listen as you review.** Use the arrow beside **Play line** to repeat, slow down or switch between available vocals and mixes. Drag over consecutive lines to hear them together before merging. Changing tracks restarts the same selection. These controls play existing audio and leave the main player’s settings alone. Render changes separately to hear new lyrics sung.

**Edit a line by hand.** Type in the right pane and press **Enter** to move to the next line. A hand-edited line is marked **Edited** and overrides suggestions for that line. Select it and choose **Reset line** to go back to those suggestions. Use **Edit time** or **Merge lines** to [adjust timing](#change-a-start-time-or-merge-lines). To insert an entirely new line, use **Timed text** in **Edit vocals**.

**Find words.** Click **Current lyrics** or **Result**, or switch to **Provided lyrics**, then press **Ctrl+F**. Scorework jumps to the first match and highlights all matches, even when a phrase spans two lines. Use the arrows, **Enter** or **Shift+Enter** in the search box, or **F3** and **Shift+F3** anywhere on the page. The search wraps in both directions. **Esc** clears it.

**Resize the view.** Drag the middle divider to give either side more room. Drag the lower divider to change the height of both panes. Scorework remembers both positions. Double-click either divider to reset it, or focus it with **Tab** and use the arrow keys to move it and **Home** to reset it.

**Review several differences.** Drag across lines in either pane to select their differences in the table. You can also select table rows with **Ctrl** or **Shift**, or press **Ctrl+A** for all rows. Use **Keep current** or **Use provided** for the selection. **1** and **2** make the same choices. **Backspace** restores suggestions for selected words. **Reset choices** restores all word suggestions and keeps timing edits. A choice applies to that occurrence of the word, so different verses can use different lyrics.

**Fix the same misheard word in several choruses.** Right-click one replacement and choose **Select matching changes**, or press **Ctrl+D** in the table. This selects the same word pair without changing any lyrics. Other lines you edited by hand or already decided are left alone. Check the highlighted rows, then make one choice for the selection. **Ctrl+Z** undoes that choice in one step.

**Missing or extra words.** A blank cell means that version has no word there. Choose the blank under **Provided lyrics** to remove a word, or the blank under **Current lyrics** to skip an addition. If you remove the only word on a line, the line stays empty and keeps its timestamp. For a missing word between two lines, **Place** lets you pick an existing timestamp.

**Text match** is 100% minus the word error rate, with a minimum of zero. It counts changed, missing and extra words relative to the supplied lead words. Matching ignores capitalization, punctuation and bracketed headings. It measures agreement between two texts. Listening to the recording or checking rendered audio is a separate step.

Automatic fixes preserve backing lines in parentheses. A supplied line in parentheses normally stays out of the comparison. If it repeats the previous line and Scorework finds both performances in the timed lead, the summary counts it as a **matched repeat**. Correcting a misheard pair also requires a clear example of the same line elsewhere in the song.

When you supply lyrics before transcription, the first recognition is kept in **Original** if corrections were made. The corrected words go to the project's lyric files and score. The match counts are in **Song review.json** or **Performance.json**. The provided text and your review choices stay in memory for this project. Reopen your file or paste again after switching projects.

#### Compare a second automatic transcript

With the optional [Qwen3 ASR reader](https://huggingface.co/Qwen/Qwen3-ASR-1.7B-hf), choose **Match lyrics → Transcribe vocals** with the lyrics box empty. **Second transcript** shows a second automatic reading of the isolated English vocals. Scorework leaves every difference for you to review. Reading can take several minutes on CPU. **Stop transcription** cancels it. The song stays on the computer. The project keeps a separate transcript for each processor setting in its hidden `.lyric-checks` folder. Changing the isolated file or the installed model invalidates the cache.

Select a difference and use **Play line** to check it against the isolated singer. Playback stops after the phrase. The two readers can disagree on a real lyric, especially on shouts, echo and responses. Either reading can be wrong. Choose **Clear lyrics** before creating another comparison.

A new song transcription with **Cross-check lyrics** on already uses this reader for its words. Choose **Generate music → Recognize again** to apply it to a song saved by an earlier version. When **Full stereo reconstruction** starts from an older automatic transcript, the reader can help repair short substitutions. Scorework compares the surrounding text and the sound of the candidate words before it changes the automatic draft. You can listen to those positions under **Check flagged lines → Second transcript**. Manually reviewed cues and reused lyrics keep their wording. This never changes the existing audio.

#### Check a word that sounds wrong

1. In **Edit vocals**, open **Check flagged lines** or press **F8**. The list appears when the song has suggestions. Choose an entry marked **Check** to select uncertain words and hear a short passage. **Stop line** ends the preview early.
2. Type a correction in the selection, or leave the words alone if they sound right. **F8** moves to the next suggestion. **Shift+F8** moves back. Both wrap around. You can also use **Timed text** to edit the same words with their timestamps.
3. Choose **Save lyrics** to update the draft and lead sheet. **Render changes** makes a new vocal edit. If you have the actual lyrics, **Match lyrics** can review the whole song at once.

The menu beside **Play line** lets you hear the original vocals, original mix, generated vocals or generated mix when available. Change tracks during the preview to replay the same passage. The main player's track stays selected. **Auto** uses the isolated vocal for recognition flags and the generated lead for pronunciation flags. A manual selection stays active while you review other lines.

An uncertain word can be right even when two readers disagree. Editing that word clears its recognition flag. Undoing your correction can bring it back.

**Word timing** follows the recorded attacks when the words match. With **Generate music → Saved vocal edits**, a small correction keeps the latest performance's timing on matching lines. When you add or remove words, Scorework shares the available beats between the changed words and keeps nearby onsets where there is room. Moving, merging or rewriting a line can trigger a fresh alignment. For a very tight phrase, select the words and check **Timing and preview**. Short numbers are pronounced in English while the original digits stay in the lyrics.

For the other edit singers, the app keeps the recording outside each edit and replaces the voice over the remaining audio inside the cut. Separated material can contain traces of the old singer. These edits are available in the mixer as a single mix. **Save lyrics** followed by **Generate music → Saved vocal edits** is the route for a complete new performance, different cue times or backing responses.

Allow time for each syllable. The older whole-line modes expect English words. Strong distortion, speech, overlapping singers and crowded passages may need manual boundaries or a different pronunciation. A name missing from the dictionary can use the installed Flite letter-to-sound rules. Generated performances, recordings, caches and any voice profiles stay outside the source package.

### Lyrics on the sheet

Choose **Edit vocals → Save lyrics** after typing, importing or applying a match. Open **Sheet music** to see the corrected **Lead sheet** and the latest **Vocal lead sheet**, when available. Choose **Export** for a new PDF, MusicXML and MIDI. **Original PDF** always shows the original transcription. Projects with audio alone still save the timed words.

- Scorework follows the sung timing, so changing one chorus keeps other repeats in place. A word can span several notes and several words can share one note. Italic words mark passages where the melody has no nearby note. Parenthesized backing responses stay off the lead staff.
- Note pitches, durations, links and instrumental parts stay as you edited them. Scorework keeps handwritten syllables and reports conflicts in the status bar. **Ctrl+Z** on the open sheet undoes the sheet update as one step. The saved vocal text stays available.
- **Render changes** updates the sheet from the finished mix's captions. It keeps any separately saved **Vocal cues.lrc**. Earlier mixes and exports are preserved.
- An older project with saved lyrics and no sheet draft can show those words as soon as you open it. If you already have a sheet draft, choose **Save lyrics** once to bring it up to date.

## Modify a sheet

On the sheet, use Ctrl+Left or Ctrl+Right to select adjacent notes. Hold Shift with those keys to extend the selection. Press Enter or Shift+F10 for note actions. The arrow keys move the selection. **Sheet tools** also includes **Add a note…** and **Sheet controls**.

Open a saved score. Scorework opens the editable sheet when the session contains its MusicXML or ABC source. **Original PDF** switches to the saved engraving and **Edit sheet** returns to the editor. A PDF on its own remains view-only. Use **Focus** or **F6** for more room.

| Action | How to do it |
| --- | --- |
| Add a note | Pick its initial length in **Note length**. Right-click a blank staff position. For keyboard entry, press Insert to choose the bar, beat, staff, pitch and length. |
| Inspect or select | Hover to see the pitch, duration, bar, beat and time. Click a note to select it. |
| Delete | Point at a note and press **Delete**. With the pointer away from notes, Delete acts on the selection. |
| Move | Drag left or right for time, up or down for pitch. **Snap** sets the time division. The move stops at the score limits. Use arrow keys for small adjustments and Shift with Up or Down for an octave. |
| Select a passage | Drag from an empty position to draw a box. Shift-click or Ctrl-click to adjust the group. Drag a selected note to move the group. |
| Repeat a passage | Select notes and press **L** or choose **Loop selected bars** from their menu. Without a selection, **L** loops the current bar. A green bracket marks the repeating bars. Change the player speed or switch tracks to hear those bars on the recording, a separate instrument or the score preview. Press **L** again or click **Stop loop** to finish. |
| Practice from the sheet | Right-click a printed bar number to open **Practice bars** for that bar. To include a range, click a position in the first bar, then **Shift-click** the last bar number. Check the range and choose **Loop**. You can include silent bars. |
| Pick bars to practice or print | Open **Sheet tools → Practice bars…**. Choose the first and last bar, including any rests. Choose a track under **Listen to**, then **Loop** to practice or **Save clip…** to keep one pass as a WAV. The clip comes from the chosen track even when some instruments are hidden on the sheet. **Export bars** saves only the visible parts and selected bars as PDF and MusicXML, keeping the printed measure numbers. The full sheet, audio and MIDI stay intact. The band sheet also has **Export → Choose bars…**. |
| Follow the singer on a band sheet | Choose **Sheet tools → Show lyrics above the sheet**. Use the arrows to jump between lines. Click a timed word to jump to it, or click elsewhere on the line to hear it from the start. With the line focused, use **Left**, **Right** and **Enter**. Saved edits follow their own performance and light up a replacement phrase together if it has one recorded time range. During a break the next lyric appears dimmed. The guide stays off the printed page. Use **×** to hide it. |
| Change notes | Right-click the note or group. Use **Note type**, **Articulation** or **Pitch**. Durations include dotted and triplet values. |
| Change a printed lyric | Right-click a lyric note and choose **Edit whole word…** to distribute a replacement across the original notes. For one syllable choose **Edit lyric…**. Use a trailing hyphen for a syllable or clear the field. |
| Bring saved words onto the sheet | On the matching **Vocal lead sheet**, open **Sheet tools → Words from a lyric edit** and choose a take. The editor matches words near their sung time. It skips ambiguous matches, different word counts and hand-edited lyrics. Review the result and press Ctrl+Z to undo the batch. |
| Connect notes | Right-click a group. Use a slur for phrasing, a tie for adjacent matching pitches, or a beam for suitable short notes. Use **Remove connections** to undo a link. |
| Seek | Click a blank position to mark the section and seek. Use **Bar** for a particular measure. The menu also jumps to the first note or lyric. |
| Undo or redo | Use the toolbar or press Ctrl+Z and Ctrl+Shift+Z with the sheet focused. **Sheet tools → Drafts → Restore original notes** can itself be undone. |

**Preview** plays the notes on local instruments from your selection. For a recording, choose **Sheet tools → Compare with recording** or choose **Current sheet** for B in the mixer. Jump to an edited bar or solo a staff. Scorework maps written beats onto the recording timeline. Alignment is estimated and can drift where the performance departs from the notation.

Drafts save automatically under `Score edits` in the session. A second window that encounters a newer draft saves its changes in an alternate file. **Sheet tools → Drafts** lets you open the drafts folder, **Save a copy…** elsewhere or **Restore notes and lyrics from a copy…** made from the same original sheet. Restoring is one undoable change.

If automatic saving fails, click **Retry save** after fixing the problem. Before switching projects or sheets, you can keep editing or save a separate recovery copy. To recover, open the same sheet and restore the copy from **Sheet tools → Drafts**.

If a draft is unreadable, Scorework can still open the original sheet. Your first new edit saves the damaged file alongside the draft as **Unreadable draft** with a unique filename. Opening and inspecting the sheet alone leaves that file unchanged.

**Export** or Ctrl+S writes a separate numbered copy with a PDF, MusicXML, MIDI, a FLAC listening copy and `Events.json`. The events file includes the edited pitches, note identities, connections, removed notes and the estimated times in the recording. Keep that folder with the session for future work.

The live view fits the window, so the printed page can break at different bars. The source score, saved performance and recording stay intact.

### Change the generated band

In a song with a saved generated arrangement, open the score selector and choose **Band arrangement**. It shows guitar, keys, piano, bass and drums. The guitar and bass are written an octave above their sounding pitches. Right-click a drum note and choose **Drum sound** to change the hit. Choose **Preview** for a quick instrumental reading.

Choose how much detail to read. Scorework remembers the detail level. The draft and playback keep the full arrangement.

- **Main notes** hides empty staves and some quiet details in busy bars. Short drum hits use regular beat divisions.
- **Essentials** shows a single line per pitched instrument where possible. It groups some quick repeated notes and simplifies the drum part. Switch to **All notes** before editing an individual note in a group.

**Reading a wide keyboard part.** The band sheet chooses a treble or bass clef for each keyboard passage to reduce ledger lines. For both at once, choose **Keys** or **Piano** in the part list, then **Sheet tools → Show on two staves**. Notes below middle C go on the lower staff. Manually connected notes stay together. Both staves edit the same instrument. **Export → Visible sheet** prints the two staves together, including when you choose just a few bars for practice.
- **All notes** shows every event in the selected parts with its written duration.

Open **All parts** to pick an instrument, or select **Choose parts…** to put several together. Click a staff name in the margin to focus on that instrument. Click it again to restore the previous group.

For a closer look at one bar, click its purple number above the staff or press **D** with the sheet focused. Click the number again to return. You can also right-click a note to open its bar in full. Only one bar expands at a time. Held notes keep their ties into adjacent bars. **Visible sheet** exports include that detail. Choosing another detail level or reopening the sheet clears the expanded bar.

At high zoom, **Follow playback** scrolls sideways with the playhead. Turn it off to keep the sheet still while you edit.

**Ctrl+A** selects the visible notes. To change the entire arrangement, choose **All parts** and **All notes** first. Edited and connected notes stay visible in their part. If a quiet note already occupies a slot, switch to **All notes** to edit it.

For sheet music to play from, choose **Export… → Visible sheet**. This creates a separate PDF and MusicXML of the parts and notes in view. For an arrangement you can listen to, use the steps below.

1. Edit one or more notes. The original timing and velocity stay attached to untouched notes even if the sheet rounds them to a nearby division.
2. To combine new words with the instrument changes, choose **Sheet tools → Band vocals** and a saved lyric edit made from the same take. The default uses the original generated voices.
3. Choose **Sheet tools → Compare band edits**. Press **A** for the recording, **U** for the band before your note changes or **B** for the edited band. Both band versions use the chosen voices and the same faders. **[** and **]** step through changed measures. **L** loops the passage. Solo the changed part to check for another note sounding underneath.
4. **Export… → Full band** saves a new **Edited arrangement.mid** and **Edited arrangement.json** with the instrumental changes. They retain the original vocal guides. When instrument sounds change, **Edited band.flac** includes the selected vocals and **Edited instruments** contains the affected instrument tracks. **Band changes.json** identifies the applied edits and vocal take.

The mixer keeps a small layer of differences for each affected part. It can reuse the sound of a nearby note or use the local sound bank for a new sound. When two notes share harmonics, especially an octave or a distorted chord, the old note can remain audible. A slur or a beam alone changes the notation.

### Keep the piano performance

Open a piano session with a saved performance. Change a note, then choose **Sheet tools → Compare performance edits**. The mixer starts at the first changed measure. Press **A** to hear the recording, **U** for the piano transcription before editing and **B** for the edited piano. **[** and **]** step through the changed measures. **Loop edit** includes a short lead-in and release.

A pitch change keeps the key press, release and velocity from the performance. Moving a note to a different beat carries a small amount of its original timing. The app also handles note additions, deletions, duration changes, ties, staccato, accents and new trills. Unchanged keys, tempo and pedal events retain their original timing. Slurs and beams are visual. The existing **Current sheet** mix still lets you hear the notation and solo the hands.

**Export** also saves **Edited performance.mid**, **Edited performance.flac** and **Performance changes.json** for these sessions. If the matching key press is missing or a key is already held, the ordinary notation export stays available and the report explains the conflict. A changed note can release early to clear an existing attack. The report counts those adjustments.

### Hear sheet changes in the singer

On the latest **Vocal lead sheet**, change a lead word or move one of its existing notes up or down. Open **Sheet tools → Send words to Edit vocals…** or **Send words and pitches to Edit vocals…**. Review the draft, keep **Use sheet pitches** checked for the pitch changes, then choose **Render changes**. You can combine this with **Words from a lyric edit** to start from a saved rendition. The singer changes only when you render a new take.

To move the singer in time, use **Sheet tools → Send words, pitches and timing to Edit vocals…**. Moving a lyric note sideways adjusts the start of its word. Changing the length of the last syllable adjusts the end. On a word with multiple notes the outer boundaries count. Moving the whole word by the same number of beats keeps the original sung duration. A smaller **Snap** is useful here. Limit the start change to 250 ms and length change to 400 ms. The available room can be smaller. Check **Timing and preview → Phrasing** before rendering.

The app matches existing sung words to their note identities. Backing responses, new notes, deleted notes and ambiguous matches can be skipped. Vertical changes alter the lead by up to two octaves with the local FFmpeg Rubber Band filter. Small changes tend to sound more natural. Without the timing option, the lead stays on the recording's timeline. Edits to instrumental notes, ties and slurs affect the notation, sheet playback and exports. They do not automatically re-record a band's instrumental parts.

## Compare a recording with its score

Open **Compare audio** in the project tools in a saved Song, Separate tracks or editable sheet session with a recording. It also works for a companion lead sheet. If the original has moved, choose it when prompted. To open a saved comparison directly, run `scorework --compare "/path/to/session"`.

**Generated performance** is the default for B after generation. It uses the six newly rendered parts plus a separate Backing track when there are harmonies or responses. At 100% B, only those parts play.

**Separated tracks** is the default before generation when all six separated audio files are available. B mixes Bass, Drums, Guitar, Other, Piano and Vocals. It preserves the recorded singing and instrument sounds, including any bleed between parts. This comparison checks how well the parts reconstruct the recording. The main player also lists **Stem mix** for sessions with a combined export.

Switch **Compare original with** to **Score · MIDI** to check the transcription by ear. This plays the written notes with synthesized instruments. Only parts containing notes appear. A sung melody plays as instrumental notes. Older sessions without stems open on the MIDI score and offer **Separate tracks locally…**. That option runs Demucs once and stores the six files temporarily. If there is no score MIDI, the mixer can still play a saved set of six stems.

| Control | What you hear |
| --- | --- |
| **A** | The original recording |
| **B** | The selected performance, lyric edit, sheet, stem mix or MIDI score at the current fader levels |
| **M** or the blend slider | An equal blend or any balance between A and B |
| **Space**, waveform and **−5 s** | Play or pause, click or drag to a position, or go back five seconds |
| **Ctrl+G** or click the time | Jump to a precise time such as 1:23.45 or 83.45 seconds |
| **Loop 8 s** | Repeat a passage. Seek while looping to move the loop. |
| **Jump to…** | Visit available section markers and timed lyrics. MIDI playback also has part entrances. |

The mixer runs at normal speed and matches overall loudness at default levels when measurable. The main player pauses while the mixer is open and returns to the comparison position when you close it. The original and B share one clock. Differences in score timing remain audible.

Faders, mute and solo apply to B. Changing one while listening to A switches playback to B. Multiple solos are supported. **Reset levels** restores all parts. Switching sources keeps each mix’s settings until you close the dialog. These controls affect playback only. Scorework clears its temporary audio when you change sessions or close the app. It keeps the saved stems and the combined export.

## Listen, check and revise

- Switch between the recording, performance, score and available stems while listening. The player keeps your place as you switch. Use the speed menu for slow practice. The score can drift from the recording because notation uses a regular pulse. MIDI inputs acquire playback after transcription.
- Hover over the waveform to see a time. Click to jump, or drag and release to seek once. Press **Esc** during a drag to cancel. With the waveform focused, use Left and Right to move, hold Shift for smaller steps, or use Home and End. End stops at the end of the track. Press Play to start again.
- Click the playback time or press **Ctrl+G** in the player or **Compare audio**. Enter a timestamp or total seconds, such as **1:23.45** or **83.45**. A decimal comma works too.
- **Performance** preserves the detected performance timing. **Score** is a quantized listening version. With refinement active, piano score playback follows the engraved notes, rests, ties, staccatos and dynamic levels at a steady tempo. Otherwise, engraving can further adjust score MIDI rhythm and voicing. Use MusicXML for detailed manual edits in a notation editor.
- **Review** shows uncertain piano passages flagged by DuET. Select a passage and choose **Go to bar** on the editable sheet. Some mistakes will not be flagged. Printed dynamics, note lengths, pedal, fingering implied by staff assignments and key changes are estimates. MusicXML retains detected pedal markings, while PDF hides them by default for clarity.
- For piano, **Reuse detected piano notes** skips the two large model passes. Adjust meter, note values, pickup length in quarter notes or maximum hand span in semitones, then **Rebuild score**. To change the input stem, uncheck reuse. Rebuilding with a meter or scaling override applies one meter to the whole piece. Use Auto, As detected and no pickup for changing meters. Each run creates a separate version.
- **Refine rhythm and phrasing** checks piano music in a uniform 2/4, 3/4 or 4/4. It uses key releases and local tempo to estimate rests, staccato and short slurs. It can also separate simultaneous groups and compare hand assignments in repeated passages. Check these suggestions by ear, especially when using sustain pedal. Disable the option and rebuild to compare. Mixed meters retain the original processing. An initial 6/8 prediction may be reinterpreted as 3/4 when automatic rhythm inference is active.
- **Infer note values and pickup** is on by default for Piano with rhythm refinement, Auto meter, As detected and no pickup override. Repeated pairs of evenly spaced broken chords over a held bass can suggest halving the written values. A regular pattern of short chords resolving onto stronger bass notes can suggest 3/4 with a pickup instead of 6/8. These choices are estimates, especially where two meters sound similar. The preview shows any change above the score. Turn off this option and rebuild to keep the original pulse. A fixed meter, non-default note scale or positive pickup always takes priority.
- **Ornaments and fast articulation** is part of rhythm refinement. It checks repeated figures for appoggiaturas, rolled bass chords, short upper neighbours and trills. Short releases are compared with local subdivisions in fast passages. The score player plays written grace notes and realizes newly recognized trills. Ornament spellings are editorial estimates. In particular a rolled chord may be written as several grace notes followed by a shorter main note. Disable the option and choose **Rebuild score** for a comparison.
- In Auto meter, a displaced attack near the end of a bar can cause an extra beat. Scorework will only shorten such a bar if the misplaced note was played with a preceding chord, local timing supports a shorter gap and another occurrence of the chord pair confirms the spacing. See **boundary_repairs** in **Refinements.json**. Disable **Refine rhythm and phrasing** to turn this check off.
- With a fixed meter, pickup or note value override, the pass also checks timing gaps. In this mode, changing the beat count requires a matching musical figure in at least two other places and similar timing relative to the surrounding pulse. In 3/4 the pass can separate syncopated upper voices from repeated accompaniment. **Refinements.json** records changes including gap positions in quarter notes and seconds. Use **Project files** to inspect it.
- **Trace sustained bass voices** follows a held note above a moving bass line and ties it across barlines. It also checks repeated broken chords for an inner note that starts just after the bass and sounds under the upper line. The key releases of both lower notes must support the hold. See **inner_voices** and **automatic_grid** in **Refinements.json**. Scorework compares key releases and repeated chord patterns, so it sometimes infers a longer written note than the recorded key press. It stops at a repeated attack, a new chord or a break in the bass line. Look for the changes in **Refinements.json**. To compare, leave rhythm refinement on, turn off bass tracing and choose **Rebuild score**. The performance track stays unchanged.
- Staccato detection now checks release times across a chord, whether a rest follows, and how the phrase is played elsewhere. Repeated passages also help resolve which staff carries the inner notes. Slurs are estimates from overlap between successive notes. Check phrasing and articulation by ear.
- **Opening dynamic** sets the first printed volume and initial score playback level. Auto leaves the estimated marking. Performance playback stays unchanged.
- For single instruments, adjust tempo if detection lands on half or double time. A higher threshold suppresses weak notes. A shorter minimum lets fast notes through. The printed staff groups simultaneous notes and simplifies overlaps. Use the performance MIDI for the fuller detection.

## Files and shortcuts

Use `scorework --review-edit "/path/to/song session"` to open the first changed word of the latest matching Studio words take. The app waits for you to play the clip. Use `--compare-edit` instead to open the saved take in the mixer.

Results go to **Music → Scorework** by default. Change the folder at the lower left. If your Music folder syncs to a cloud drive, choose a local folder for private sessions. Keep each session directory together, including **Session.json** and the **.piano** folder for rebuilding. History stores up to 40 recent paths. The **Projects** browser can open a session folder directly.

**Moved the original?** Open the project and choose **Locate original…** beside the song title. Select the same recording or MIDI file in its new location. Scorework saves the path in this project and keeps your score, timing, vocals and edits. It can check the file type, but cannot tell two performances apart. If you only want to listen to a different recording, choose **Compare audio → Use once** when prompted for the missing original.

Use Ctrl+O to choose files, Ctrl+Return on the settings page to start, Ctrl+H for projects and Page Up or Page Down for score pages. On a completed project, Ctrl+Return opens the settings first. Multiple files run sequentially with the selected settings. MIDI inputs use piano mode. Cancel stops the current job and clears waiting files. Earlier exports remain in place.

## Engines and local installation

- [Transkun 2.0.1](https://github.com/Yujia-Yan/Transkun) detects piano notes. [DuET](https://github.com/wei-zeng98/DuET) estimates score structure and hand assignments. The [Wayne42/DuET weights](https://huggingface.co/Wayne42/DuET) are CC BY-NC 4.0.
- [SheetSage2](https://huggingface.co/m-a-p/SheetSage2) and [MERT2](https://huggingface.co/m-a-p/MERT-v2-FullSong) run through the [audio.cpp GGUF conversion](https://huggingface.co/audio-cpp/SheetSage2-GGUF), with merged LoRA weights. These weights are CC BY-NC 4.0. Use the applicable models only for [noncommercial work with attribution](https://creativecommons.org/licenses/by-nc/4.0/).
- [Spotify Basic Pitch](https://github.com/spotify/basic-pitch) runs through ONNX Runtime. [Demucs](https://github.com/facebookresearch/demucs) uses the six-source hybrid transformer. [Verovio](https://www.verovio.org/) engraves MusicXML. TinySoundFont and TimGM6mb provide local playback.
- **Powered by Stability AI**. The optional line and word guides use [YingMusic-Singer-Plus by ASLP-lab](https://github.com/ASLP-lab/YingMusic-Singer-Plus). The [model](https://huggingface.co/ASLP-lab/YingMusic-Singer-Plus) uses [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), with a separate [Stability AI Community License](https://github.com/ASLP-lab/YingMusic-Singer-Plus/blob/main/LICENSE-STABILITY) for the VAE. Scorework adapts the inference path for local English pronunciation, CPU attention and stereo waveform synthesis. The checkpoint is unchanged. Credits and terms accompany the local runtime in `models/performance/YingMusic-Singer-Plus`.
- Source matching uses [SoulX-Singer](https://github.com/Soul-AILab/SoulX-Singer) in `models/performance/SoulX`. Only the local melody model and English dictionary are needed for reference inference. Use voices and music you have permission to publish. Label altered vocals clearly.
- The standard studio voice and its backing use [Nishiren Gard AI DiffSinger v2.1 by Gardanana](https://github.com/Gardanana/Nishiren-AI-Diffsinger/releases/tag/v2.1). [The voicebank terms](https://github.com/Gardanana/Nishiren-AI-Diffsinger/blob/main/terms-of-service.md) require credit when publishing and permission for commercial use. Music and lyric rights are separate. The full voicebank lives in `models/performance/Nishiren`. That directory’s parent contains `FluidR3_GM.sf2`, `cmudict.dict` and the license files. The source archive omits model assets.
- Automatic English lyrics use Whisper medium.en (`models/medium.en.pt`). With **Cross-check lyrics** on, the optional large-v3-turbo model (`models/large-v3-turbo.pt`) runs first when available. The optional Qwen3 reader can also work with medium.en. The torchaudio WAV2VEC2_ASR_BASE_960H aligner lives in `models/performance/align.pth`. Pyphen is in `song-libs`. The recording name is omitted from recognition to avoid inserting it into the lyrics. No audio or text is sent online. If a lyric model is unavailable the basic lead sheet can still be saved.
- **Review edits** can use the unmodified [WeSpeaker VoxCeleb ResNet34-LM ONNX model](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM) by WeSpeaker, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The optional file is `models/performance/voxceleb_resnet34_LM.onnx`. The second lyric check uses `models/medium.en.pt`.
- SheetSage2, the Qwen3 lyric reader and the lyric separator can use Vulkan. The other models use your CPU. First use of automatic tempo detection can take longer as libraries initialize.
- On Windows, the app, private Python, tools and models live under `%LOCALAPPDATA%\Scorework`. Qt handles PDF export and preview. Recording uses the default Windows microphone. If capture is unavailable, check microphone access for desktop apps, import a file or select a word from the song.
- On Linux the app and models live under `~/.local/share/scorework`. The app uses system PyQt6, FFmpeg, FFplay, SDL2 and Poppler. MP3 export uses libmp3lame. When available, standalone LAME handles exact gapless padding on short final frames. New installations keep the song pack under `~/.local/share/scorework/models/sheetsage2`. A pre-existing runtime under `~/.local/share/sheetsage2` is used in place when no managed copy is present. The app code and Python package versions are in `~/.local/share/scorework/app`.
