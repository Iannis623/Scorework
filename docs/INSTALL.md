# Installing Scorework on Linux

For Windows 10 and 11 x64, see [Windows setup](WINDOWS.md).

Scorework is a per-user Linux desktop application. The GUI uses the system Python and PyQt6. An isolated CPython 3.11 worker handles audio. A fresh installation needs the network to obtain dependencies. Inference, playback and edits use local files.

## Hardware and software

- Target platform is a 64-bit x86 Linux desktop. The tested host used Ubuntu 26.04, system Python 3.14 and PyQt6 6.10. Use a recent distribution with glibc, Python 3.10 or later, Qt 6 SVG support and libseccomp. The installer uses x86-64 Linux wheel hashes and Ubuntu packages for certain instruments and notation tools. Other distributions may need adjustments. macOS and ARM are untested.
- CPU is sufficient. Vulkan is optional for SheetSage2 and the Qwen3 lyric reader. The optional `separator` pack needs a Vulkan GPU. **Run models on → Auto** tries Vulkan first, then CPU. Choose **CPU** to avoid GPU initialization. The other bundled workflows use CPU. The current Linux song binaries require glibc 2.38 or newer and libstdc++ with GLIBCXX_3.4.32. Run `./install --dry-run --models song` to check before downloading.
- For planning, allow 8 GiB of RAM for basic notation, 16 GiB for lead sheets and more for long recordings, multiple singers or large optional voices. These are estimates. Start with a short clip. The model window reports approximate pack sizes before download.
- Allow at least 4 GiB of free space for the base install and its working files. The tested full set of model packs occupied about 21 GiB including runtimes. Allow 30 GiB or more for a full setup, plus room for projects, downloads, caches and backups. Longer recordings create multiple full-length audio tracks.

### A measured example

One warm run on a Ryzen 9 7900X with 64 GB RAM, no GPU acceleration, used the [original demo](../examples/demo.py). Timings include worker startup and export. The memory column is peak resident memory reported by GNU time for the job, excluding the desktop. It is not a measurement of total system usage.

| Input and workflow | Elapsed | Peak resident memory |
| --- | ---: | ---: |
| 16 s WAV, Single instrument at 120 BPM | 3.6 s | 353 MiB |
| 8-bar MIDI, Piano score on Auto | 5.0 s | 1.08 GiB |
| 16 s WAV, Separate tracks with no extra shifts | 5.7 s | 1.22 GiB |
| 16 s WAV, Song with vocals on CPU, no enhancements or lyrics | 79.3 s | 7.03 GiB |

Long songs, cold caches, source separation and synthesis can cost considerably more. The piano example starts with MIDI, so that row excludes acoustic note detection.

## Install a release

Download the **.deb** from [GitHub Releases](https://github.com/Iannis623/Scorework/releases/latest). Open it with Discover or your package installer on Ubuntu or Kubuntu x86-64. Launch **Scorework** from the application menu. A setup window shows the audio runtime downloading into your home directory. Allow 4 GiB or more. Click **Try the 16-second demo** and **Transcribe** to test it.

If your desktop cannot open a local package, run `sudo apt install ./scorework_0.5.0_amd64.deb` in the download directory and then launch Scorework. The Debian package installs the system dependencies, the menu entry and a small first-run launcher. Audio processing runs as your normal user.

For a per-user install you can instead download the **.run** file and run `python3 Scorework-0.5.0-Linux-x86_64.run`. The installer can ask your package manager to add missing system libraries on Ubuntu and Kubuntu. On other distributions, install the equivalent system packages first. Use `--dry-run` to preview requirements or `--install-only` for terminal setup without launching the desktop.

## Install from source

Use a normal user account. Run commands from the source directory containing `install`. If your archive extractor removed executable permissions, run `chmod +x install` first.

```sh
./install --system
./install --doctor
~/.local/bin/scorework
```

On Ubuntu, the first command calls `sudo apt-get install` for system packages, then installs Scorework under your home directory. Only apt runs with elevated permissions. If apt's package list is stale, use `sudo apt-get update` first. Do not run the whole installer with sudo.

If you already have the system packages, run `./install` without `--system`. To review or install them yourself on Ubuntu, use the following list.

```sh
sudo apt-get install python3 python3-pyqt6 libqt6svg6 ffmpeg poppler-utils \
  ghostscript lame libseccomp2 libsdl2-2.0-0 libsndfile1 libcairo2 libflite1 \
  libpangocairo-1.0-0 fonts-dejavu-core libstdc++6 \
  libespeak-ng1 libvulkan1 libgomp1 curl ca-certificates dpkg pipewire-bin util-linux
./install
```

Recording can also use `parec` from pulseaudio-utils. Pitch edits need an FFmpeg build with the rubberband filter. MP3 export uses libmp3lame. The installed command is `~/.local/bin/scorework`. You can also launch **Scorework** from the desktop application menu.

The base install includes Single instrument and a small playback sound bank. Basic Pitch and Transkun ship inference assets with their worker packages. Select **Models** for additional packs. The installer does not collect accounts, source recordings or voice profiles.

## Packs and workflows

Open **Models → This computer → Run checks** to test the worker and media tools. Choose a quick setup or an individual pack on the left. **Install** shows prerequisites and links to the terms before you confirm. **Verify** reads the local files and checks their catalogued SHA-256 hashes. **This computer → Verify installed models** runs the offline check across installed packs and their requirements. It opens the first problem and leaves repairs up to you. On a read-only installation the result lasts for this session. **Refresh** checks presence and size without rehashing large files.

| Quick setup | CLI name | Approximate combined asset size |
| --- | --- | ---: |
| All models | `complete` | About 21 GiB plus libraries and temporary space |
| Song with lyrics | `song-lyrics` | 4.48 GiB |
| Stereo reconstruction with CHiAKi and RVC | `reconstruct` | 5.86 GiB |
| Edit sung words in an existing generated take | `edit-words` | 3.50 GiB |

Shared files only need to be installed once. These numbers include shared model files and exclude temporary downloads and some supporting Python packages. For isolated instruments choose `stems`. For piano use `piano`. For a lead sheet without vocal analysis use `song` and turn off the optional enhancements. Adding `guide`, `phones` or `speech` is separate from the basic word editor.

With **Cross-check lyrics** on, the optional Qwen3 `reader` supplies words and Whisper supplies timing. The optional `turbo` model runs first when available. The reader also works with the standard English model. **Help → Settings → Clean vocals for lyrics** offers the separate `separator` pack (457 MB). It requires `song` and a Vulkan GPU. Leave cleanup off to use the standard vocals even when using GPU recognition.

**Review [the terms and credits](../THIRD_PARTY.md) before choosing packs.** Selecting packs on the command line authorizes their downloads, including dependencies. Use `--dry-run` to see the plan and links without changing files.

```sh
./install --list
./install --dry-run --models piano,reconstruct
./install --models-only --models piano,reconstruct
./install --verify piano
./install --verify all
./install --verify all --json
./install --repair lyrics
```

On a fresh system, `./install --models piano,stems` prepares the app, worker, playback bank and selected packs together. After installation, the model command works outside the checkout.

```sh
~/.local/bin/scorework-models --list
~/.local/bin/scorework-models --models edit-words
~/.local/bin/scorework-models --doctor --json
```

Packs install separately. Cancelling leaves completed packs available. Each new pack is staged on the destination filesystem, checked and then placed into its final directory. The installer refuses to overwrite an existing conflicting pack. A complete standalone SheetSage2 runtime under `~/.local/share/sheetsage2` is detected and left in place.

## Updates, recovery and local files

Use **Help → Check for updates…** or click the installed version in the top bar. The app contacts GitHub only when you request an update check. It compares normal published versions, downloads the Linux installer and checks the SHA-256 from the release. **Install and restart** saves the sheet and runs setup. Finish queued work and close any other Scorework windows first.

Updates apply to your user account, including when you started from the Debian package. The system launcher retains its package version. An older launcher can open a newer installed desktop. Projects, preferences and model packs are kept. Previous app and worker directories are saved under `backups` when replaced.

Close Scorework before using the following source commands.

| Command | Effect |
| --- | --- |
| `./install --app-only` | Update source, notices and launchers without touching the Python environment or models. |
| `./install --offline` | Use existing files and compatible caches. Fail if a required download is unavailable. |
| `./install --rebuild-worker` | Stage a clean worker and lyric libraries and keep the previous ones in backups. Add `--offline` when the required packages are cached. |
| `./install --doctor` | Check required and optional tools, worker imports and pack availability. Missing optional packs are normal. |
| `./install --retire piano` | Move a manager-installed pack to a recoverable folder. Dependent packs must be moved first. |
| `./install --restore piano` | Verify and restore the last saved copy of that pack locally. You can also use **Restore** on the individual pack in Models. |
| `./install --remove piano --dry-run` | Preview which installed pack would be removed and its model file size. |
| `./install --remove piano --yes` | Permanently remove just the installed piano pack. Keeps saved copies and shared prerequisites. |
| `./install --remove-saved piano --yes` | Permanently delete the most recent saved copy only. Replace `--yes` with `--dry-run` to preview it. |

In the desktop, choose **Models → On disk** to see packs and sizes. Select a pack and click **Remove…**. If another installed pack requires it, remove that pack first. Older installations without receipts must match the shipped file checksums. Unrecognized private libraries stay under `retired`. Standalone SheetSage2 installations, the worker, download caches and music projects are separate. The installed `scorework-models` command accepts the same removal options.

The app and private worker are in `~/.local/share/scorework/app` and `env`. The same parent contains `python`, `song-libs`, `models`, `receipts`, `backups` and `retired`. Downloads and test environments can occupy space under `~/.cache/scorework/setup` or your XDG cache location. Songs and their numbered takes live separately under `~/Music/Scorework` unless you change the output directory.

- **Missing worker or interrupted install.** Retry `./install`. For a damaged environment use `./install --rebuild-worker`. Rebuilding and retiring keep backups and therefore require extra space.
- **Damaged pack.** In Models, select a pack and run **Verify**. Use **Repair…** to replace missing or damaged files. The command-line equivalent for the English lyric model is `./install --repair lyrics`. Add `--offline --cache DIRECTORY` to use only cached downloads. Some providers stage the full pack and supporting libraries need to be replaced together. Scorework backs up previous files under `repair-backups`. It keeps failed verification records in `checks`. A standalone SheetSage2 installation must be managed separately.
- **No network on the target machine.** Use `--app-only` to update an existing installation. For bulk model staging, `--offline --cache DIRECTORY` accepts a folder of original download blobs named by the SHA-256 strings in the [catalog](../Scorework/setup/catalog.json). The optional speech, phrase and lyric installers have separate cache layouts documented in [development notes](../CONTRIBUTING.md). The worker and extra Python libraries need to be present or cached too. Source alone cannot supply the models.
- **No desktop entry.** Use `~/.local/bin/scorework`. Setup preserves a conflicting launcher or custom desktop entry and prints its location. Check the existing file before retrying.

## Removal

If installed from the Debian package, remove `scorework` using your software center. This removes the shared launcher. Each user keeps their private installation, models and projects. To remove an individual installation, close Scorework and back up any files you need. Remove its links `~/.local/bin/scorework` and `~/.local/bin/scorework-models`, its menu entry `~/.local/share/applications/scorework.desktop` and the private `~/.local/share/scorework` folder. Projects saved to your Music folder are separate.
- **Uninstall or roll back.** After closing Scorework, move the application directory, the two links under `~/.local/bin` and `~/.local/share/applications/scorework.desktop` to a backup location. You can restore a previous `app` from `backups` under the same name. Keep original recordings, projects and any independent SheetSage2 installation separate.
