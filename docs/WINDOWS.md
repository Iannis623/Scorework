# Installing Scorework on Windows

The Windows port uses a native x64 Python and Qt desktop. All audio processing runs on the computer. You can disconnect once you have the packs for your workflow.

## First use

1. Use **Windows 11 x64** or a recent **Windows 10 x64** installation on an Intel or AMD PC. Keep at least 5 GiB free for setup.
2. Download the **Windows x64 .exe** from [GitHub Releases](https://github.com/Iannis623/Scorework/releases/latest). Close other copies of Scorework and start setup with a regular user account. The installer is unsigned. Check the download source before opening it.
3. Scorework opens after a successful install. For later launches, use **Scorework** in Start or double-click **Scorework.cmd**. You can also paste `%LOCALAPPDATA%\Scorework` in the Explorer address bar and use the launcher there.
4. Open **Models → This computer → Run checks**. Start in **Single instrument**. Add **Piano scores**, **Separate instruments**, **Song with lyrics**, **Stereo reconstruction** or **Edit sung words** as needed. Review pack sizes and [usage terms](../THIRD_PARTY.md) before downloading.

The installer downloads about 1.1 GiB for the base install, including the private CPython 3.11 runtime, PyQt6, FFmpeg, SDL2, Basic Pitch and the small playback bank. You do not need a system Python, WSL, administrator privileges or a separate package manager. Setup uses Windows' built-in curl, tar and certutil. It checks SHA-256 digests before using downloaded files. The app leaves the system PATH alone.

The base workflow runs on CPU. For Song, **Auto** can use Vulkan with a compatible driver and fall back to CPU. Start with **CPU** if a driver fails to initialize. Allow about 8 GiB of RAM for basic notation and 16 GiB or more for Song. Larger singers and long stereo sessions may need considerably more. Allow 30 GiB or more for all packs, plus projects and backups. These figures are planning estimates.

In **Help → Settings → Run models on**, **Auto** uses a dedicated Vulkan GPU for the Qwen3 **Lyric reader** when available. **GPU** also allows integrated graphics. Install **Song lead sheets** for the GPU runtime. The reader works on CPU without that runtime. Whisper and Demucs always run on CPU.

**Clean vocals for lyrics** is a separate, optional 457 MB model. Select it in **Settings** and choose **Apply settings** to review the download. It needs **Song lead sheets** and a Vulkan GPU. You can turn it off independently of GPU recognition. CPU mode skips it. The saved vocal and instrument tracks stay unchanged.

## Try the demo

Choose **Try the 16-second demo** on the welcome screen, then press **Transcribe**. The generated examples are in `%LOCALAPPDATA%\Scorework\app\examples`.

## Install from source

Extract the whole source ZIP to a short local folder and double-click **Install.cmd**. To create another copy of the demo, open the extracted source directory, type `cmd` into Explorer's address bar and press Enter. In that Command Prompt, run the following after setup.

```bat
"%LOCALAPPDATA%\Scorework\env\python.exe" -I -B -X utf8 examples\demo.py
```

Use **Open music** to select `Daybreak.wav` from the directory printed by the command. Choose **Single instrument**, **Full mix**, and a tempo of **120**, then press **Transcribe**. Open **Original PDF** to see the engraved page. Return to the editable sheet, drag a note, then choose **Preview**. The second example, `Daybreak.mid`, uses the optional **Piano scores** pack.

## Local files

| What | Where |
| --- | --- |
| App, launcher and private runtime | `%LOCALAPPDATA%\Scorework` |
| Models and receipts | `models` and `receipts` under that directory |
| Setup downloads and test profile | `cache\setup` under that directory |
| Preferences and history | `settings.ini` under that directory |
| Projects | Your Windows Music folder under `Scorework`, or the location chosen with **Save to** |

Use a local NTFS folder for projects. If Windows redirects Music into a synced directory, select a different output location for private work. Leave the original recording in place. Session files store paths and a session copied from another computer may need its recording added again. Keep the entire project together, including files and folders starting with a dot.

The editor uses the default input device when you choose **Edit vocals → Pronunciation → Record my voice → Start recording**. If the device is unavailable, check Windows microphone access for desktop apps and your default input. You can also import a recording or select a word from the song. The Windows worker uses the same on-device models, with Qt PDF and SVG for notation and PortAudio for microphone capture. Local processing disables online model lookups and blocks Python internet sockets in the audio worker. That guard does not replace a firewall for native libraries or external programs.

## Manage the installation

Choose **Help → Check for updates…** or click the version in the top bar. Scorework requests GitHub's latest regular release, checks the installer against GitHub's SHA-256 and offers **Install and restart**. The app checks only on request. Finish active work and close other Scorework windows first. Setup reuses installed model packs and saves previous app and runtime files under `backups` when replaced. To install every optional pack, choose **Models → All models** and review the terms.

The Windows installer also accepts `/S` for setup without a wizard or automatic launch.

Run these commands in **Command Prompt** in the extracted source folder. In PowerShell, prefix the launcher with `.\`. The app and any open workers should be closed before updates.

| Task | Command |
| --- | --- |
| Inspect local system and packs | `Install.cmd --doctor` |
| List available packs | `Install.cmd --list` |
| Preview the stereo workflow and its terms | `Install.cmd --dry-run --models reconstruct` |
| Add piano and stem separation | `Install.cmd --models-only --models piano,stems` |
| Verify all installed model files | `Install.cmd --verify all` |
| Repair the English lyric model | `Install.cmd --repair lyrics` |
| Preview removal of a pack | `Install.cmd --remove piano --dry-run` |
| Permanently remove the installed pack | `Install.cmd --remove piano --yes` |
| Delete only the latest copy kept by Move aside | `Install.cmd --remove-saved piano --yes` |
| Update just the app from a newer source checkout | `Install.cmd --app-only` |
| Repair or replace the private runtime | `Install.cmd --rebuild-worker` |
| Run isolated desktop and audio tests | `Install.cmd --test` |

**Offline setup** uses the same installer. Prepare a cache of verified downloads on a connected computer and copy the cache and source folder to the destination. See [cache preparation](../CONTRIBUTING.md#working-with-packs) for the format. After replacing the example drive and folder with your cache location, run the following.

```bat
Install.cmd --offline --cache "D:\Scorework downloads"
```

The offline flag never falls back to a network download. If a file is missing or fails verification, check the message and obtain the exact archive from its pinned source. Keep software and models from different releases in their matching caches.

**Repair a model.** Select the pack in **Models** and run **Verify** offline. If files are damaged, choose **Repair…**. Scorework checks replacements before applying them and keeps the previous files in `%LOCALAPPDATA%\Scorework\repair-backups`. Close other programs using the pack before repair.

**Remove a model.** Choose **Models → On disk**, select a pack, and use **Remove…** to review its size and remove it offline. If another pack needs it, Scorework shows which one to remove first. **Move aside** keeps a local copy. Use **Restore…** to use that copy again or **Delete saved copy…** to free space. You can reinstall removed models from **Models**.

**Updates and removal.** Re-running setup keeps recognized model files in place. Previous app or runtime versions are saved under `backups` when replaced. To uninstall, close Scorework, save any personal files you placed in the installation folder, remove its Start shortcut and delete the per-user Scorework installation folder. Projects saved to the default Music location are separate.

## Testing status

This is an alpha port. Local checks exercised the Windows x64 binaries under Wine on Linux, using the original demo, synthetic audio, an offscreen desktop and a dummy output device. The [Windows CI job](../.github/workflows/checks.yml) runs a clean bootstrap and desktop tests on a Windows runner. Before relying on a particular PC, check playback through its speakers, microphone recording, GPU acceleration if desired and the Start shortcut. The release installer contains the source and pinned download manifests. It downloads the private runtime on first use.
