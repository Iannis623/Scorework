# Scorework with sheet editing and local vocal replacement

For short word edits, the clip player offers **As sung**, **Smooth** and **More band**. All three use a single singing performance. The frequency adjustments and room reflections apply only to the generated vocals. Press **M** while listening to switch balances on the same timeline. **Use these cuts** retains the choice for each word. The same processing runs when you render a lyric edit. The guide covers pronunciation recordings, the optional local speech models and the independent clip checks.

Open a saved song, choose **Edit vocals → Latest take**, change the words, and choose **Review timing**. **Studio words** re-sings the changes and keeps the generated backing. After rendering, the numbered lyric edit is selectable in **Mixer** with jumps for each change. To review a saved edit, start `scorework --compare-edit "/path/to/session"`.

Open an existing Scorework sheet to add, move, connect or remove notes. **Hear edits** previews the draft. The **Current sheet** option in the mixer compares the staves with the recording. **Export** creates a copy and a timed events file. The vocal lead sheet can also send word and pitch edits to **Edit vocals** for a separate, numbered render. The existing song stays intact. The [guide](Scorework/Guide.md) describes the gestures, shortcuts and current limitations.

For a piano performance, choose **Compare performance edits** to hear how key changes sound with the transcribed velocities, pedal and played timing. For lyrics, **Review timing** offers four takes per word and local previews with or without the generated band. **Edit review → Retake word** opens the matching word and its saved voice settings. **Saved edits…** returns to an earlier edit on the same timeline.

**Review timing → Phrasing** can give an extra syllable more space. **Send words, pitches and timing to Edit vocals…** transfers small timing changes on existing lyric notes from the sheet. Nearby vocals can move slightly. The instrumental parts and total track length are fixed. The default word edit leaves the surrounding performance on its original clock.

## Review just a few seconds

For a saved song with a Studio words edit, press **Ctrl+Shift+L** or use `scorework --review-clip "/path/to/song session"`. It opens the player on the first change, paused. Use **[** and **]** to visit any other edit. **Save clip…** exports one pass through the selected region as a WAV, including comparisons between takes. The `--review-edit` option opens the timing editor.

In **Review timing**, **Compare clip** processes only the selected replacement unless you include neighboring cuts. Its arrow menu offers six listening choices and a paused clip player. Press A for the recording, U for the generated performance and B for the edit. V toggles vocals alone. Use **Try take** to audition another delivery of one word, B and C to switch between takes and **Use take** to adopt it. **Check clip** checks the band residual, words and speaker comparisons on the actual preview. **Readings…** shows the local transcripts. Open [the guide](Scorework/Guide.md) for all shortcuts and the limits of these measurements.

Keep the Music and session folders outside the repository. They can contain source audio, instrumental and vocal stems, inferred lyrics, saved takes, drafts and private model data. The `.generated-phrases`, `.word-passes`, `.word-previews` and `.lyric-checks` folders contain local work and derived audio or measurements. The package excludes these files, models and recordings. Third-party components retain their own licenses. Review those terms separately before redistributing any of them.

## Optional line and word guides

**Powered by Stability AI**. The additional singer is [YingMusic-Singer-Plus by ASLP-lab](https://github.com/ASLP-lab/YingMusic-Singer-Plus). Its [checkpoint](https://huggingface.co/ASLP-lab/YingMusic-Singer-Plus) uses [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) except the VAE, which has a separate [Stability AI Community License](phrase-voice/LICENSE-STABILITY). The [notice](phrase-voice/Notice.txt) lists the adaptations and credits.

The existing note singer works without this addition. To add the optional voice to an existing Linux installation, review the licenses and run the following command once from the extracted source directory. The tested worker uses Python 3.11, PyTorch, torchaudio, safetensors, and the dependencies installed with SoulX-Singer. Allow about 3 GB for the extra files.

```sh
~/.local/share/scorework/env/bin/python -I phrase-voice/install_phrase_voice.py
```

Only the installer uses the network. It retrieves the pinned source files, Python libraries and weights listed in `phrase-voice/phrase-voice.json`, verifies their hashes and refuses to replace an installed copy. Launch Scorework again. Under **Edit vocals → Review timing**, **Auto guide** can switch singers for a difficult word. Choose **Line guide**, **Word guide**, **Pitch guide** or **Note guide** to keep a particular approach. Inference and audio previews stay on the local machine. Synthesized fragments can be reused from the session’s hidden `.generated-phrases` cache.

## Word recordings and optional speech

Press **Ctrl+Shift+R** in a song to assign examples. After saving a recording, open a single edit in **Review timing → Compare clip → Open clip player…** and choose **Try recording…**. The player compares the current value with Auto or another saved guide or voice. Switching B and C leaves the draft unchanged until **Use B** or **Use C**. Confirm with **Use these cuts** to save the assignment. Clearing the last value also updates the draft.

For single English words, Qwen speech can retry an unclear sound with the same reference line. A short pronunciation check looks at the final consonant separately. This can improve a clipped word but it remains an estimate. Saving a recording never trains or distributes a new model.

In **Edit vocals → Studio words → Word recordings…**, assign a recording to any lead position, reuse a named take or leave **Auto** selected. The recording library works with the existing worker. Local microphone capture uses PipeWire `pw-cat` or PulseAudio `parec`. FFmpeg decodes audio files and `ffplay` previews a selection.

On an existing Linux x86-64 Scorework installation with Python 3.11, the following commands add [the English phone reader](https://huggingface.co/vksbhandary/pronunciation-en) and optionally [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) with the [0.6B Base checkpoint](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base). The second command includes the reader. Both model cards list Apache-2.0. Review the upstream notices and the licenses for each dependency before redistributing any of them.

```sh
~/.local/share/scorework/env/bin/python -I vocal-tools/install_vocal_tools.py
~/.local/share/scorework/env/bin/python -I vocal-tools/install_vocal_tools.py --speech
```

Only the installer connects to the model and package hosts. It checks the SHA-256 values in `vocal-tools/versions.json`. The two model folders under `models/performance` use about 303 MiB and 2.5 GiB respectively. Qwen's pinned Python libraries are private to the speech worker. No weights or recordings are bundled here.

`word_samples.py` stores immutable takes, occurrence assignments and a local draft per performance. `word_library.py` and `word_capture.py` provide the desktop controls. `word_sample_io.py` handles local files, song selections and speech. `word_recording.py` supplies timing, sound suggestions and stereo fitting to `word_mix.py`. Use `tests/test_word_samples.py` and `tests/test_word_record_ui.py` for model-free audio and offscreen desktop checks. The simulated microphone test uses a synthesized signal.

Keep the session's **Word takes** folder out of Git. It contains voice data and may contain private lyrics. The generated mix can contain real recorded vocals if **Use voice** is selected. The edit metadata lists the sources of those inserts separately from the generated band.

## Optional second lyric reader

[Qwen3 ASR 1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B-hf) runs as a separate CPU process on local vocals. The model is available under Apache 2.0. The optional installer for x86-64 Linux verifies the pinned model and the Transformers and Tokenizers wheels from [the manifest](lyric-reader/recognition.json). Allow about 4.2 GB for this addition. It uses the existing Scorework music environment with CPU PyTorch, safetensors, huggingface-hub and the song libraries. No weights or recordings are bundled.

```sh
~/.local/share/scorework/env/bin/python -I lyric-reader/install_lyric_check.py
```

Open **Edit vocals → Compare lyrics → Transcribe vocals**. The first reading of a song can take several minutes. Only the installer contacts public package and model hosts. New automatic stereo performances with **Cross-check lyrics** can also use this reader. The previous cross-checks run independently when it is absent.

## Components in this revision

- `word_balance.py` compares the edited voice with the earlier singer and the instruments. Smooth adapts the vowel colour and stereo harmonies where the signal warrants it. The band stays fixed. The same audio path handles a short audition and a saved lyric edit.
- `word_levels.py` matches the recording and generated clips for listening only. `word_adjust.py` exposes four live controls in the Qt player. `word_fine.py` supplies the center and side signals to the mixer and applies the same controls when saving. The sliders are stored per occurrence. Press **T** in the clip player or use **Review timing → Voice**.
- `word_panel.py` controls the synchronized clip transport in `mixer.py`. `word_clips.py` fingerprints generated audio, models and settings for a bounded cache of stereo edits. `word_clip_audit.py` checks the preview samples. `word_line.py` checks neighboring changes in the same line in order.
- `word_overtones.py` adjusts held harmonies only when rechecking the delivered word supports a pitch improvement without losing earlier word detections.
- `word_fit.py` estimates articulation time, stress and syllables, then offers reversible phrasing changes. `word_prosody.py` measures syllable placement and vocal energy timing. A candidate has to keep the recognized words, pitch, tone and mix level within bounds. The slower **Compare clip** pass runs the final selected checks on a single edit and can save the paired WAV.
- `sheet_band.py` maps the generated instrument events to editable staves. `sheet_band_audio.py` isolates and moves events on their reconstructed tracks, stores sparse stereo changes and combines them with the matching vocal take. It reuses the installed sound bank, SciPy and the FFmpeg Rubber Band filter. The original files stay untouched.

- `word_diction.py` supplies temporary pronunciations for the note and phrase singers while keeping the user's spelling in the lyrics. Other languages use the optional system [eSpeak NG library](https://github.com/espeak-ng/espeak-ng) and its language data in a separate process. The library is not included here. The local singers approximate these sounds with their English phonemes.
- `word_rhythm.py` retimes the lead and harmonies together using stereo waveform alignment. `word_melody.py` checks the resulting sung notes and can repair individual syllables. `word_flow.py` adjusts only the singing when the mix level dips or swells.
- **Ensemble guide** starts the local phrase singer from a partial encoding of the previous reconstructed vocals. This can help with stacked harmonies. Check for remnants of the old pronunciation and try **Word guide** when it comes through.
- `sheet_model.py` and `sheet_read.py` store reversible edits, import the app’s ABC and MusicXML, and map score time to recording time. The Qt view uses `sheet_canvas.py`, `sheet_layout.py`, `sheet_paint.py` and `sheet_editor.py`.
- `sheet_performance.py` matches piano key presses to sheet events, applies note changes, preserves control events and renders the before and after comparison.
- `word_singer.py` runs the optional stereo phrase model on CPU. `word_context.py` selects a reference, prepares the new text, aligns the attack and release, and keeps only the replacement audio.
- `word_try.py` shares the offline edit worker and returns short vocal and mix previews in memory. **Review timing** can keep a specific blend for a single word, including stronger stereo harmonies.
- `sheet_worker.py` and `sheet_export.py` run in the music environment. They generate instrumental previews, MIDI, MusicXML, PDF and timed JSON. The notation view reads the Bravura font supplied with the installed Verovio library.
- `sheet_words.py` maps existing lyric notes to and from a take. `word_pitch.py` applies local lead pitch changes. `word_reuse.py` carries unchanged saved vocal patches into a later take.
- `word_listen.py` transcribes the isolated voice offline. `word_verify.py` evaluates proposed automatic lyric corrections against independent CTC letter probabilities.
- `word_edits.py`, `word_dialog.py` and `word_wave.py` provide search, replacement, waveform trimming, cue review and transcript comparison. `word_timing.py` refines starts and ends, including the case where a user edits only one instance of a repeating lyric.
- `word_studio.py`, `word_phones.py`, `word_voice.py` and `word_texture.py` synthesize English lyrics from the local singer and pitch estimate. `word_register.py` selects a singer reference and `word_echo.py` detects a delayed answer and re-creates it from the changed word. `refrains.py` compares repeated lyrics during local cross-checks. An optional installed Flite 2 CMU lexicon provides pronunciations for words outside CMUdict. `word_flow.py` and `word_mix.py` change the vocal over a continuous instrumental bed.
- `word_tone.py` uses a local WavLM model to shape a limited, smooth EQ. Any WavLM score for those edits is a fit of the filter. `word_review.py` uses local Whisper to check the edited word in three audio contexts, which can also influence the choice of take. Neither check is an independent measure of accuracy.
- `word_melody.py` checks competing harmonics, supports tuning individual syllables and measures voiced pitch agreement. `word_cache.py` reuses checked samples across interrupted renders. The session cache is optional and contains no serialized Python objects.
- `word_audit.py` checks the saved stereo residual and all out-of-range frames. `word_report.py` shows the results with per-word listening positions. The optional checks use Whisper medium.en and the unmodified [WeSpeaker ResNet34-LM model](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM) by WeSpeaker, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Place the ONNX file under `models/performance/voxceleb_resnet34_LM.onnx` and the local Whisper checkpoint under `models/medium.en.pt`. The tested ONNX SHA-256 is `7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068`.
- `mixer.py` and the Qt launcher compare saved edits, the generated band, separated tracks, the original and the current sheet. Instrumental preview and complete reconstruction remain separate operations.

## Additional local dependencies

Studio words uses `models/performance/SoulX/{config.yaml,model.pt,lib/}`, `models/performance/RVC/rmvpe.onnx`, `models/performance/cmudict.dict` and the existing audio worker. The SoulX library must provide `soulxsinger`, its phoneme resources, OmegaConf and local dependencies. Keep model assets outside the repository. The optional checks use `models/performance/WavLM/` and `models/large-v3-turbo.pt`. The app uses Linux, system Python with PyQt6, FFmpeg including ffplay, and the worker environment already configured for Scorework. Pitch changes require FFmpeg with the rubberband audio filter. Check the installed filters with `ffmpeg -filters`. The worker does not fetch models.

## Check the source

From the extracted folder, the worker can run `tests/test_sheet.py`, `tests/test_word_edits.py` and `tests/test_word_flow.py`. Use `/usr/bin/python3 -I tests/test_sheet_ui.py` for gestures, A/B playback and a save/reopen test. Run `/usr/bin/python3 -I tests/run_all.py` for all the included checks. Tests use synthetic inputs and the existing installation's local runtimes. Qt tests use offscreen windows and a dummy sound device.

This is a source snapshot for an existing Linux Scorework installation. See [the guide](Scorework/Guide.md) for the application layout, external engines, controls and credits. No model checkpoints, recordings, lyric files, private voice profiles or local configuration are included. Keep those outside the repository. No project-wide license has been selected for this snapshot. Review third-party terms before distribution.

## Setup on an existing Scorework installation

The app directory corresponds to ~/.local/share/scorework/app. The launcher uses system PyQt6. The offline worker uses ~/.local/share/scorework/env/bin/python and the CPU packages listed in Scorework/versions.txt. Copy the full rvc_core subdirectory alongside local_rvc.py. The optional conversion choices appear when the following files are installed under ~/.local/share/scorework/models/performance. The base app supplies cmudict.dict.

| Required local path | Source |
|---|---|
| Chiaki/files/acoustic.onnx and the rest of the unmodified Chiaki directory | [CHiAKi v1.8.1](https://huggingface.co/chiakic/chiaki-diffsinger) |
| RVC/G.pth | [Official v2 pitch-conditioned 32 kHz generator](https://huggingface.co/lj1995/VoiceConversionWebUI/blob/main/pretrained_v2/f0G32k.pth) |
| RVC/hubert.pth | [Torchaudio HuBERT base](https://download.pytorch.org/torchaudio/models/hubert_fairseq_base_ls960.pth) |
| RVC/rmvpe.onnx | [RMVPE](https://huggingface.co/lj1995/VoiceConversionWebUI/blob/main/rmvpe.onnx) |

Guide Vocal: CHiAKi (DiffSinger) v1.8.1 by Suzukaze Chiaki. [Voicebank terms](https://chiaki.ch/en/character/chiaki). Nishiren is never a conversion input. The RVC ensemble and duet use a separate Nishiren lead. Follow the [Nishiren voicebank terms](https://github.com/Gardanana/Nishiren-AI-Diffsinger/blob/main/terms-of-service.md) for that voice. Obtain permission for the material and voices you use. Keep personal sessions and voice profiles private.

This source includes selected model definitions and the 32 kHz configuration from [RVC](https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI). The module imports were adapted to the local package. Their [MIT license](Scorework/rvc_core/LICENSE) is included. The local adapter uses latent retrieval, encoder and flow adaptation, and a frozen vocoder. It is not a stock RVC WebUI training project.

Run tests/test_rvc.py with the worker Python for a synthetic regression without downloaded RVC weights. Other tests cover the existing Scorework modules. Model inference, training and song-specific listening evaluations require local assets.

## Local performance reconstruction

Use **Song lead sheet → Full mix → Full stereo reconstruction → Transcribe + reconstruct**, or generate a new full stereo take from a saved song or stems session. The guide covers the workflow and output files. This is a source snapshot for an existing Linux installation. External dependencies, weights, audio, generated performances, profiles and caches are excluded.

The worker enables its offline socket filter before importing models. Full stereo uses the installed Demucs and Basic Pitch models, virtual instruments, a local CHiAKi guide with RVC v2 when available, and iterative magnitude reconstruction. For audio-only use, turn off the English lyric guide. FFmpeg needs the libmp3lame encoder. The standalone LAME executable handles a short tail padding edge case. Keep session directories outside the source tree.

- `engine.py` and `performance.py` coordinate the automatic run, preserve the transcription if a later stage fails and publish a new completed take.
- `cue_recovery.py` checks isolated vocals for untranscribed words and likely sustained notes. `lyrics.py` supports compact ABC notation.
- `full_stereo.py` and `stereo_dsp.py` render synchronized parts, match the reference and encode the master. `stereo_review.py` measures the result.
- `vocal_review.py` checks vocal continuity. To enable the optional similarity measurements, put the local `config.json` and `pytorch_model.bin` from [WavLM Base Plus for speaker verification](https://huggingface.co/microsoft/wavlm-base-plus-sv) in `models/performance/WavLM` under the installation. Use a compatible local Transformers package, such as the one in `models/performance/SoulX/lib`. The app uses existing files and never requests checkpoints online.
- `tests/test_stereo.py` runs synthetic tests of the workflow, repeat matching, silent parts, crossfades, alignment and exports. Use the existing worker Python, with the local song libraries and FFmpeg available. Run `tests/test_stereo_ui.py` with system Python and PyQt6 for an off-screen GUI test using a temporary session.

Use only source and model components you have permission to share. The included RVC license applies to its respective files. This snapshot does not assign a license to the whole project.
