# Developing Scorework

Start with [Windows setup](docs/WINDOWS.md) or [Linux setup](docs/INSTALL.md). The Linux desktop runs on system PyQt6. Windows uses a private copy. The audio worker uses a private Python 3.11 environment. Linux uses a socket filter and Windows guards Python sockets and puts each job in a Windows Job Object. The processes communicate over standard input/output and files. Keep downloads inside explicit setup actions.

## Run Windows checks

From a Command Prompt in the source directory, run `Install.cmd --test`. This builds a separate profile under the setup cache, installs the Windows runtime and small playback bank there, and runs [the Windows checks](tests/windows_smoke.py). The tests exercise cancellation, the offline guard, and a real Basic Pitch transcription through the desktop with PDF preview. The rest of the portable checks use synthetic input or the playback bank. No personal recording or external voice pack is required.

Use `Install.cmd --test --offline --cache "D:\Scorework downloads"` with a prepared cache. Test audio output is virtual and the microphone stream is simulated. On a PC without symlink privileges, only the checks that need to create symlinks are skipped. The Linux job covers those tests and the Git source guard. The two platforms share one application and project format.

## Run Linux checks without song or model files

Install Git and the system packages in the setup guide. From the repository root, run the commands below.

```sh
./install --test
./install --test --offline
```

The first command downloads uv, Python and the locked **test libraries** into the user cache. It leaves the desktop installation alone. The second runs again from the prepared cache. Neither command installs model packs, voicebanks, Basic Pitch or Transkun. Qt runs offscreen, playback uses dummy audio, and microphone tests substitute a synthetic input. Test files are separate processes with a temporary home. The CI job uses the same entry point.

To use a prepared environment directly, supply its interpreter. The test runner accepts individual test file stems and can list selected checks.

```sh
python3 -I tests/run_all.py --list
python3 -I tests/run_all.py --worker ~/.local/share/scorework/env/bin/python test_setup test_sheet
python3 -I tests/run_all.py --suite assets
python3 -I tests/run_all.py --suite all
```

The five integration files in the assets suite require installed instruments, a dictionary and singing components. Install `playback,band,nishiren,studio` first and review their [terms](THIRD_PARTY.md). These tests use synthetic sessions. They will report failures if required assets are unavailable. New tests join the core suite by default. A test that genuinely needs external assets must declare them in `tests/run_all.py`.

To smoke-test a new desktop installation, use `python3 examples/demo.py` and transcribe the original examples described in the [README](README.md). Check that the generated score opens, the preview plays and the original files remain intact. The demo generator refuses to replace an existing example.

## Source layout

- [Scorework/scorework](Scorework/scorework) starts the Qt desktop. [engine.py](Scorework/engine.py) dispatches jobs.
- [Editor modules](docs/MODULES.md) cover notation, word edits, reconstruction and audition.
- [setup_cli.py](Scorework/setup_cli.py) handles installation, [worker_setup.py](Scorework/worker_setup.py) builds the isolated environments and [requirements_check.py](Scorework/requirements_check.py) checks this computer.
- [model_store.py](Scorework/model_store.py) and [the catalog](Scorework/setup/catalog.json) control local packs. The [desktop manager](Scorework/setup_dialog.py) calls the same CLI for changes and verification.
- [The worker lock](Scorework/setup/worker.txt), [song libraries](Scorework/setup/song.txt), [optional SoulX libraries](Scorework/setup/soul.txt) and [test lock](Scorework/setup/test.txt) pin Linux x86-64 artifacts by hash. Update the version inventories alongside the locks. The installer intentionally uses explicit package sets with `--no-deps`. When changing a dependency, review its transitive requirements, hashes and license, then exercise a fresh environment. Build tools for source distributions may still be resolved separately.
- [Windows runtime archives](Scorework/setup/windows.json) and [native model files](Scorework/setup/windows-models.json) pin the x64 downloads. When updating Python, update the URL, size and digest in [Install.cmd](Install.cmd) too. [The platform tests](tests/test_platform.py) check these against the manifest on both operating systems. Preserve CRLF checkout for command files and LF for Python launchers.

## Working with packs

A catalog entry includes its source URLs, licenses, prerequisites, byte counts and SHA-256 digests. Normal inventory checks file existence and size. Verify also checks expected content hashes. The application does not re-download a file automatically. Reuse an existing installation when it matches the manifest. Keep test audio and user assets out of the source tree.

For Windows, a connected computer with Python 3.10+ and curl can prepare a cache. Run the following in a terminal from the source directory. Use a folder outside the repository. On Windows, substitute `python` or the path to the installed Python for `python3`.

```sh
python3 -I -B tools/windows_cache.py ../windows-downloads --plan
python3 -I -B tools/windows_cache.py ../windows-downloads
python3 -I -B tools/windows_cache.py ../windows-downloads --check
```

By default this prepares the runtime, tools and playback bank. Add the same selection, for example `--models piano,stems`, to each command and to the offline Install.cmd invocation to include additional packs. Review the terms shown by `--plan` first. The tool verifies cached files and refuses to replace a damaged entry. It does not collect any audio, projects or trained voices.

For either system, use raw files named after the source SHA-256 values for catalog downloads. The four packs with standalone installers (`phones`, `speech`, `reader` and `guide`) use their own subdirectories under the same cache argument and are prepared separately.

| Installer | Expected layout |
| --- | --- |
| [Pronunciation and speech](vocal-tools/install_vocal_tools.py) | `asr/mdd/`, `asr/tts06/`, `tts/wheels/` |
| [Lyric reader](lyric-reader/install_lyric_check.py) | `q3/`, `wheels/` |
| [Phrase voice](phrase-voice/install_phrase_voice.py) | `ying-src/`, `ying/`, `wheels/` |

The manifests next to those installers contain the exact filenames. Private Python environments and any additional SoulX dependencies must already be installed or cached. Never commit this cache.

## Before committing

1. Keep recordings, test sessions, derived lyrics, screenshots of real songs and trained voices private. Use synthetic input to show a bug.
2. Stage the intended paths and run `python3 tools/check_source.py` and `git diff --cached --check`. The source check examines the Git index even for forced additions. It catches common errors and cannot guarantee that a file contains no private data. Review the diff too.
3. Run the core tests and any affected asset checks. Keep measurement claims tied to a specific test and distinguish a reader's result from a listening evaluation.
4. Review third-party terms when adding a model or copied code. Add the source link, attribution, applicable notice and any relevant usage limits.

## Publishing a release

1. Update `Scorework/version.txt` to a new three-part numeric version. Update the versioned download links in the README and guides. Edit [the release notes](packaging/RELEASE.md). The desktop shows the summary above the downloads marker as plain text.
2. Push the reviewed source to `main`. Open **Actions → Release Scorework → Run workflow** on GitHub. Leave the version empty to test without publishing. To publish, enter the version from the file without a leading `v`.
3. The [release workflow](.github/workflows/release.yml) runs both desktop suites, builds a source ZIP and three small online installers, installs the Debian package and tests a new profile and an upgrade on Ubuntu and Windows. The publisher checks the same artifacts and the current main commit before creating a new tag and release. It never uploads personal data, an offline kit or model caches.
4. Verify the public downloads and try **Help → Check for updates…** from the previous release. Keep versioned asset names unchanged. The updater checks GitHub's [latest release](https://docs.github.com/en/rest/releases/releases#get-the-latest-release), requires the exact platform URL and checks the [asset size and SHA-256](https://docs.github.com/en/rest/releases/assets#get-a-release-asset). It ignores drafts and prereleases. This relies on GitHub and the repository maintainers. It does not provide an independent code signature.

To build locally on Ubuntu, install `nsis`, `python3-pyqt6`, `libqt6svg6`, `dpkg` and Git. From a clean checkout, use an empty output directory.

```sh
/usr/bin/python3 -I -B tools/build_release.py --out dist
/usr/bin/python3 -I -B tools/test_installers.py dist --checksums-only
```

Omit `--checksums-only` for a native installation test. It downloads the private runtime into a temporary profile. On Linux, install the system packages first. Use `--deb-launcher /usr/lib/scorework/scorework.run` to test an installed Debian package against the standalone Linux installer. The Windows test runs the EXE silently. No signing certificate is included.
