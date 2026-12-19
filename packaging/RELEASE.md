Scorework 0.3.0 improves automatic English lyrics and lets you choose which processor to use.

- Turn on Cross-check lyrics to use Qwen3 for words and Whisper for timing. You can use the Lyric reader without Whisper Turbo.
- Open Help → Settings to choose Auto, GPU or CPU. Auto can fall back to the CPU.
- Clean vocals for lyrics is a separate, optional 457 MB download for Vulkan GPUs. Leave it off to use the usual vocal track. Your saved tracks stay unchanged.
- Stop transcription now closes the decoder and clears temporary audio. Switching processors gives you a separate transcript for each setting.

To update, open Help → Check for updates…, download the installer and choose Install and restart. Your projects, settings and installed models stay in place.

<!-- downloads -->

## Try it on a saved song

1. Open a song project. Under **Song with vocals → Advanced settings**, leave **Cross-check lyrics** on.
2. Choose **Generate music → English lyrics → Recognize again** to try a fresh transcript. Choose **Latest checked words** or **Saved vocal edits** to reuse existing words when available.
3. For a comparison, use **Help → Settings → Clean vocals for lyrics** and recognize the song again. This optional model requires **Song lead sheets** and a Vulkan GPU. You can turn it off and still run the lyric reader on the GPU.

Thanks to [Eitchx](https://github.com/Eitchx) for contributing [the lyric and processor changes](https://github.com/Iannis623/Scorework/pull/1).

[Read the user guide](https://github.com/Iannis623/Scorework/blob/v@VERSION@/Scorework/Guide.md) · [Report a problem](https://github.com/Iannis623/Scorework/issues)

## Install

| Platform | Download | What to do |
| --- | --- | --- |
| Windows 10 or 11 x64 | [Windows setup](https://github.com/Iannis623/Scorework/releases/download/v@VERSION@/Scorework-@VERSION@-Windows-x64.exe) | Close Scorework, run the installer as your usual user and choose Install. |
| Ubuntu or Kubuntu x86-64 | [Debian package](https://github.com/Iannis623/Scorework/releases/download/v@VERSION@/scorework_@VERSION@_amd64.deb) | Open in Discover or your software installer. Launch **Scorework** from the applications menu to complete setup. |
| Linux x86-64 per-user setup | [Standalone Linux installer](https://github.com/Iannis623/Scorework/releases/download/v@VERSION@/Scorework-@VERSION@-Linux-x86_64.run) | In the download folder run `python3 Scorework-@VERSION@-Linux-x86_64.run`. Ubuntu and Kubuntu can install missing system packages with your approval. |

Keep 5 GiB free for setup. Optional packs need additional space and have individual terms. Processing runs locally after setup. Windows builds are unsigned. The Windows port and sung word replacement are experimental.

[Windows guide](https://github.com/Iannis623/Scorework/blob/v@VERSION@/docs/WINDOWS.md) · [Linux guide](https://github.com/Iannis623/Scorework/blob/v@VERSION@/docs/INSTALL.md) · [Credits and model terms](https://github.com/Iannis623/Scorework/blob/v@VERSION@/THIRD_PARTY.md) · [Checksums](https://github.com/Iannis623/Scorework/releases/download/v@VERSION@/SHA256SUMS.txt) · [Source](https://github.com/Iannis623/Scorework/releases/download/v@VERSION@/Scorework-@VERSION@-source.zip)
