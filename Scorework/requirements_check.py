"""Read-only checks shared by Setup, the desktop and the command line."""

import ctypes
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys

import gpu_audio
import model_store as store
import vocal_takes
import worker_setup
import platform_support as host

PACKAGES = (
    "python3",
    "python3-pyqt6",
    "libqt6svg6",
    "ffmpeg",
    "poppler-utils",
    "ghostscript",
    "lame",
    "libseccomp2",
    "libsdl2-2.0-0",
    "libsndfile1",
    "libcairo2",
    "libpangocairo-1.0-0",
    "fonts-dejavu-core",
    "libstdc++6",
    "libflite1",
    "libespeak-ng1",
    "libvulkan1",
    "libgomp1",
    "curl",
    "ca-certificates",
    "dpkg",
    "pipewire-bin",
    "util-linux",
)
COMMANDS = {
    "setsid": ("util-linux", "Background jobs", True),
    "ffmpeg": ("ffmpeg", "Audio processing", True),
    "ffprobe": ("ffmpeg", "Audio information", True),
    "pdfinfo": ("poppler-utils", "Score page count", True),
    "pdftoppm": ("poppler-utils", "Score previews", True),
    "ps2pdf": ("ghostscript", "Song PDF export", False),
    "lame": ("lame", "Gapless MP3 export", False),
    "curl": ("curl", "Online setup", False),
    "dpkg-deb": ("dpkg", "Instrument and song installation", False),
}
LIBS = {
    "libseccomp.so.2": ("libseccomp2", "Offline audio worker", True),
    "libSDL2-2.0.so.0": ("libsdl2-2.0-0", "Playback and mixer", True),
    "libcairo.so.2": ("libcairo2", "Score export", True),
    "libpangocairo-1.0.so.0": ("libpangocairo-1.0-0", "Lead sheet PDF export", False),
    "libgomp.so.1": ("libgomp1", "CPU inference", True),
    "libflite.so.1": ("libflite1", "Unknown words", False),
    "libflite_cmulex.so.1": ("libflite1", "English pronunciation", False),
    "libespeak-ng.so.1": ("libespeak-ng1", "Spoken guide", False),
    "libvulkan.so.1": ("libvulkan1", "Vulkan acceleration", False),
}


def song_issues():
    """Check requirements of the pinned audio.cpp build before a large download."""
    problems = {}
    if host.WINDOWS:
        return problems
    try:
        family, version = platform.libc_ver()
        glibc = family == "glibc" and tuple(map(int, version.split(".")[:2])) >= (2, 38)
    except (ValueError, OSError):
        glibc = False
    if not glibc:
        problems["glibc"] = "Song lead sheets need a distribution with glibc 2.38 or newer."
    try:
        # audio.cpp imports std::ios_base_library_init at GLIBCXX_3.4.32.
        _ = ctypes.CDLL("libstdc++.so.6")._ZSt21ios_base_library_initv
    except (AttributeError, OSError):
        problems["libstdc++"] = "Song lead sheets need libstdc++6 with GLIBCXX_3.4.32."
    return problems


def system(*, detailed=False, root=None, bootstrap=False):
    items = {}

    def add(name, ok, feature, solution, required=True):
        items[name] = {"ok": bool(ok), "feature": feature, "fix": solution, "required": required}

    if host.WINDOWS:
        root = root or host.app_dir()
        env = root / "env"
        arch = os.environ.get("PROCESSOR_ARCHITECTURE", "").upper()
        add(
            "Windows x64",
            arch in ("AMD64", "X86_64") and sys.maxsize > 2**32
            and sys.getwindowsversion().major >= 10,
            "Desktop and worker",
            "Use Windows 10 or 11 on a 64-bit x86 computer.",
        )
        add(
            "Windows curl", (Path(os.environ["SystemRoot"]) / "System32/curl.exe").is_file(),
            "Online setup", "Restore the Windows curl command or install from a local cache.", False,
        )
        if bootstrap:
            return items
        fix = "Close Scorework and run Install.cmd --rebuild-worker."
        for name, file, feature, required in (
            ("Qt", "Lib/site-packages/PyQt6/QtWidgets.pyd", "Desktop", True),
            ("Qt PDF", "Lib/site-packages/PyQt6/QtPdf.pyd", "Score preview", True),
            ("ffmpeg", "ffmpeg.exe", "Audio processing", True),
            ("ffprobe", "ffprobe.exe", "Audio information", True),
            ("SDL2", "SDL2.dll", "Playback and mixer", True),
            ("Qt SVG", "Lib/site-packages/PyQt6/QtSvg.pyd", "Score export", True),
            ("DejaVu Sans", "Lib/site-packages/matplotlib/mpl-data/fonts/ttf/DejaVuSans.ttf",
             "Score text", True),
            ("Brotli", "Lib/site-packages/brotli.py", "Editable music font", True),
            ("PortAudio", "Lib/site-packages/_sounddevice_data/portaudio-binaries/libportaudio64bit.dll",
             "Microphone recording", False),
            ("eSpeak NG", "Lib/site-packages/espeakng_loader/espeak-ng.dll", "Pronunciation", False),
        ):
            add(name, (env / file).is_file(), feature, fix, required)
        if detailed:
            _ffmpeg_checks(items, add, env / "ffmpeg.exe")
        return items

    add(
        "Linux x86-64",
        platform.system() == "Linux" and platform.machine() == "x86_64",
        "Desktop and worker",
        "Use a 64-bit x86 Linux installation.",
    )
    try:
        # The launcher uses the system interpreter with isolated imports.
        qt = (
            subprocess.run(
                [
                    "/usr/bin/python3",
                    "-I",
                    "-B",
                    "-c",
                    "from PyQt6 import QtCore, QtWidgets, QtGui; import sys; assert sys.version_info >= (3, 10) and b'svg' in QtGui.QImageReader.supportedImageFormats()",
                ],
                check=False,
                capture_output=True,
                timeout=8,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        qt = False
    add("PyQt6", qt, "Desktop", "Install python3-pyqt6 and libqt6svg6.")
    for name, message in song_issues().items():
        add(name, False, "Song lead sheets", message, False)
    for name, (pkg, feature, required) in COMMANDS.items():
        add(name, shutil.which(name), feature, f"Install {pkg}.", required)
    for name, (pkg, feature, required) in LIBS.items():
        try:
            ctypes.CDLL(name)
            ready = True
        except OSError:
            ready = False
        add(name, ready, feature, f"Install {pkg}.", required)
    add(
        "pw-cat or parec",
        shutil.which("pw-cat") or shutil.which("parec"),
        "Microphone recording",
        "Install pipewire-bin or pulseaudio-utils.",
        False,
    )
    if detailed:
        _ffmpeg_checks(items, add, "ffmpeg")
    return items


def _ffmpeg_checks(items, add, command):
    if items["ffmpeg"]["ok"]:
        for name, flag, feature in [
            ("rubberband", "-filters", "Vocal pitch adjustments"),
            ("libmp3lame", "-encoders", "MP3 export"),
        ]:
            try:
                listing = subprocess.run(
                    [command, "-hide_banner", flag],
                    timeout=10,
                    check=False,
                    capture_output=True,
                    text=True,
                    errors="replace",
                )
                found = listing.returncode == 0 and name in listing.stdout
            except (OSError, subprocess.TimeoutExpired):
                found = False
            add(name, found, feature, "Install an FFmpeg build with " + name + ".", False)


def runtime(root, *, detailed=False):
    worker = host.interpreter(root)
    present = worker.is_file() and os.access(worker, os.X_OK)
    problems = []
    if not present:
        problems.append(f"Missing Python worker. Run {host.INSTALL} from the source directory.")
    else:
        lib = host.site_packages(root)
        needs = (
            "numpy",
            "scipy",
            "soundfile.py",
            "torch",
            "torchaudio",
            "safetensors",
            *(() if host.WINDOWS else ("cairocffi", "cairosvg")),
            "librosa",
            "mido",
            "duet",
            "demucs",
            "onnxruntime",
            "music21",
            "tinysoundfont",
            "verovio",
            "transkun/pretrained/2.0.pt",
            "basic_pitch/saved_models/icassp_2022/nmp.onnx",
        )
        missing = [p for p in needs if not (lib / p).exists()]
        if missing:
            problems.append(
                f"Run {host.INSTALL} --rebuild-worker. Missing packages: " + ", ".join(missing)
            )
        if detailed:
            try:
                worker_setup.compatible(worker)
            except RuntimeError as err:
                problems.append(str(err))
    if not present:
        return problems
    for label in ["whisper", "pyphen", "tiktoken", "regex"]:
        if not (root / "song-libs" / label / "__init__.py").is_file():
            problems.append(f"Missing lyric library {label}. Run {host.INSTALL} --rebuild-worker.")
    return problems


def report(root, *, detailed=False, hashes=False):
    models = store.inventory(root, hashes=hashes)
    # Interactive scans run on the GUI thread. Only the explicit diagnostic
    # worker may wait for a driver here. The desktop probes asynchronously.
    card = None
    if detailed and models["song"]["state"] == "ready":
        card = gpu_audio.device(root, "vulkan", timeout=5)
    return {
        "system": system(detailed=detailed, root=root),
        "worker": runtime(root, detailed=detailed),
        "models": models,
        "gpu": (card or {}).get("name", ""),
    }


def failures(data):
    return [
        f"{name} · {r['fix']}"
        for name, r in data["system"].items()
        if r["required"] and not r["ok"]
    ] + data["worker"]


def summary(data):
    if failures(data):
        return "Setup needed  ·  Open Models to check this computer"
    n = sum(p["state"] == "ready" for p in data["models"].values())
    if not n:
        return "Worker ready  ·  Open Models to add instruments or voices"
    return f"Local worker ready  ·  {n} of {len(data['models'])} model packs available"


def missing(keys, data):
    return [k for k in store.plan(keys) if data["models"][k]["state"] != "ready"]


def needs(opts, data, *, has_stems=False):
    """Only block prerequisites with no useful fallback in this workflow."""
    mode = opts.get("mode")
    stem = opts.get("stem", "mix")
    packs = []
    if mode == "Piano" and not opts.get("reuse"):
        packs.append("piano")
    if (mode in ("Stems", "PrepareVocals") or (mode == "Resing" and opts.get("prepare_tracks"))
            or (stem != "mix" and not opts.get("reuse"))):
        packs.append("stems")
    if mode == "PrepareVocals" or (mode == "Generate" and opts.get("for_vocals")):
        packs.append("studio")
    if mode in ("Song", "Generate") and opts.get("lyrics") and opts.get("lyric_reference"):
        # A supplied reference needs timed recognition. Never silently drop
        # the user's words when they choose to skip an optional model.
        packs.append("lyrics")
    if mode == "Song":
        if opts.get("full_stereo") and stem == "mix":
            packs.extend(("stems", "band"))
        else:
            packs.append("song")
    if mode == "Generate":
        if not has_stems:
            packs.append("stems")
        packs.append("band")
        if opts.get("lyrics") and (not opts.get("full_stereo") or opts.get("for_vocals")):
            # Even saved words are aligned with the acoustic model in this pack.
            packs.append("lyrics")
        if vocal_takes.enabled(opts):
            packs.append("reader")
            if opts.get("backend") == "vulkan":
                packs.append("song")
    if mode in ("Generate", "Resing", "LyricEdit") and not (
        mode == "Generate" and (opts.get("full_stereo") or not opts.get("lyrics"))
    ):
        voice = opts.get("singer", "")
        if voice == "chiaki":
            packs.append("chiaki")
        if voice.startswith("rvc_"):
            packs.append("rvc")
        if voice in ("reference", "matched", "hybrid", "word_studio", "rvc_ensemble"):
            packs.append("studio")
        if voice in ("studio", "clear", "hybrid", "rvc_ensemble", "rvc_parallel"):
            packs.append("nishiren")
    if mode == "LyricEdit" and opts.get("singer") == "word_studio":
        import word_edits

        if opts.get("match_tone"):
            packs.append("tone")
        if opts.get("check_words"):
            packs.append("turbo")
        if any(word_edits.requires_phrase_voice(c.get("guide")) for c in opts.get("cuts", ())):
            packs.append("guide")
    return missing(packs, data)


def recommended(opts, data):
    """Selected enhancements with a usable fallback if the user declines setup."""
    packs = []
    mode = opts.get("mode")
    if mode == "Instrument":
        packs.append("playback")
    if opts.get("companion") and mode in ("Instrument", "Piano"):
        packs.append("song")
    if mode == "Song" and opts.get("stem", "mix") == "mix":
        if opts.get("full_stereo"):
            packs.append("song")
        if any(opts.get(k) for k in ("song_lead", "song_timing", "keep_parts")):
            packs.append("stems")
        if opts.get("lyrics"):
            packs.append("lyrics")
    if mode in ("Generate", "Song") and opts.get("full_stereo") and opts.get("lyrics"):
        packs.extend(("lyrics", "rvc"))
    if (mode in ("Generate", "Song") and opts.get("stem", "mix") == "mix"
            and opts.get("lyrics") and opts.get("double_check")
            and not opts.get("latest_words") and not opts.get("saved_words")
            and (not opts.get("automatic_words") or opts.get("full_stereo"))):
        packs.extend(("turbo", "reader"))
        if opts.get("backend") == "vulkan":
            # GPU Qwen3 uses the Song runtime even for a stems-only project.
            packs.append("song")
    if (mode in ("Generate", "Song") and opts.get("stem", "mix") == "mix"
            and opts.get("lyrics") and opts.get("clean_vocals", False)
            and opts.get("backend", "auto") != "cpu" and data.get("gpu")
            and not any(opts.get(k) for k in ("latest_words", "saved_words", "automatic_words"))):
        packs.append("separator")
    return missing(packs, data)
