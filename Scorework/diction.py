"""Offline lyric-oriented mix. Only generated singers enter the mix."""

from pathlib import Path
import numpy as np
from scipy import ndimage, signal
import soundfile as sf
from singing import HOP, RATE, Singer
import json, os, hashlib
from voice_profile import CENTERS


def normalize(x):
    rms = max(0.0001, float(x.std()))
    return x * np.clip(0.12 / rms, 0.2, 6)


def match_bands(x, src, limit=11.0, duration=0.17, amount=0.95):
    """Broad, time-smoothed equalization. Keep phase and signal from the synthesized track."""
    if len(x) < 2560 or src.std() < 0.002:
        return x
    n = 2560
    hop = 320
    freq, _, F = signal.stft(x, RATE, nperseg=n, noverlap=n - hop)
    _, _, T = signal.stft(src, RATE, nperseg=n, noverlap=n - hop)
    A = np.zeros((len(freq), len(CENTERS)))
    for i, window in enumerate(np.eye(len(CENTERS))):
        A[:, i] = np.interp(freq, CENTERS, window)

    def levels(Z):
        p = A.T @ (abs(Z) ** 2)
        return 10 * np.log10(
            1.0e-9 + ndimage.gaussian_filter1d(p, duration * RATE / hop, axis=1)
        )

    v = levels(T) - levels(F)
    delta = v - np.median(v[2:12], axis=0)
    curve = A @ np.clip(delta * amount, -limit, limit)
    z = signal.istft(F * 10 ** (curve / 20), RATE, nperseg=n, noverlap=n - hop)[1][
        : len(x)
    ]
    return (z * np.clip(x.std() / max(0.0001, z.std()), 0.4, 2.0)).astype("f")


class Diction:
    def __init__(self, path, studio, limit=11.0, smooth=0.17):
        self.studio = studio
        self.prompt = getattr(studio, "prompt", None)
        self.path = Path(path)
        self.limit = limit
        self.smooth = smooth

    def sing(self, q):
        x = self.studio.sing(q)
        x = normalize(x).astype("f")
        a = round(RATE * q["start"]) - 15 * HOP
        with sf.SoundFile(self.path) as track:
            if track.samplerate != RATE:
                raise ValueError("The reference needs a 44.1 kHz vocal stem.")
            track.seek(min(len(track), max(0, a)))
            y = track.read(len(x), dtype="float32", always_2d=True).mean(1)
        pad = max(0, -a)
        y = np.pad(y, (pad, max(0, len(x) - len(y))))[: len(x)]
        return match_bands(x, y, self.limit, self.smooth)


class Cached:
    # Preserve the exact dry take so re-singing an edit keeps unchanged lines.
    def __init__(self, assets, folder, name="studio"):
        self.home = assets
        self.cache = folder / ".generated-phrases"
        self.cache.mkdir(exist_ok=True)
        self.name = name
        self.model = None

    def key(self, q):
        text = "studio-v1:" + self.name + json.dumps(q, sort_keys=True)
        return self.cache / (hashlib.sha256(text.encode()).hexdigest() + ".wav")

    def sing(self, q):
        f = self.key(q)
        if f.is_file():
            try:
                x, sr = sf.read(f, dtype="float32")
                if (
                    sr == RATE
                    and x.ndim == 1
                    and len(x) > 0
                    and np.isfinite(x).all()
                    and x.std() > 0.00001
                ):
                    return x
            except (OSError, RuntimeError):
                pass
        if self.model is None:
            if self.name == "chiaki-1.8.1":
                from chiaki import Chiaki

                self.model = Chiaki(self.home, self.home / "Chiaki")
            else:
                self.model = Singer(self.home)
        x = self.model.sing(q)
        temp = f.with_suffix("." + str(os.getpid()) + ".tmp")
        sf.write(temp, x, RATE, format="WAV", subtype="FLOAT")
        temp.replace(f)
        return x


def build(mode, assets, path, folder, phrases, anchor=None):
    if mode in (
        "chiaki",
        "rvc_time",
        "rvc_ref",
        "rvc_rich",
        "rvc_lite",
        "rvc_parallel",
        "rvc_ensemble",
        "rvc_full",
    ):
        guide = Cached(assets, folder, "chiaki-1.8.1")
        if mode == "chiaki":
            singer = Diction(path, guide)
        else:
            from local_rvc import Converter

            converter = Converter(
                assets / "RVC",
                path,
                folder,
                phrases,
                guide,
                "rvc_time" if mode in ("rvc_parallel", "rvc_ensemble") else mode,
            )
            if mode == "rvc_ref":
                converter.backing = guide
                return converter
            elif mode in ("rvc_parallel", "rvc_ensemble"):
                from hybrid import Hybrid

                refrain = None
                if mode == "rvc_ensemble":
                    refrain = build("reference", assets, path, folder, phrases, anchor)
                # Both lines are rendered separately. Nishiren is never a conversion input.
                singer = Hybrid(
                    path, Cached(assets, folder), converter, assets, phrases, refrain
                )
            else:
                singer = Diction(
                    path, converter, 11 if mode == "rvc_time" else 13, 0.16
                )
        if mode != "chiaki":
            singer.converter = converter
        singer.backing = guide
        return singer
    if mode in ("reference", "matched", "hybrid"):
        import reference_voice

        if (
            not anchor
            or (anchor["start"] + anchor["times"][-1]) * RATE > sf.info(path).frames
        ):
            anchor = reference_voice.anchor(phrases, path)
        lead = reference_voice.ReferenceVoice(
            assets, path, anchor, folder / ".generated-phrases"
        )
        if mode == "hybrid":
            from hybrid import Hybrid

            return Hybrid(path, Cached(assets, folder), lead, assets, phrases)
        return Diction(path, lead, 10, 0.16) if mode == "matched" else lead
    if mode == "clear":
        return Diction(path, Cached(assets, folder, "studio"))
    if mode == "studio":
        return None
    raise ValueError("Unknown lead singer")


def describe(mode, model):
    nishiren = "Nishiren Gard AI DiffSinger v2.1 by Gardanana"
    voices = {
        "reference": "SoulX-Singer (lead) + " + nishiren + " (backing)",
        "studio": nishiren,
        "chiaki": "Vocal: CHiAKi (DiffSinger) v1.8.1 with source EQ",
        "rvc_ensemble": "Guide Vocal: CHiAKi (DiffSinger) v1.8.1, RVC v2, SoulX-Singer refrains and independent "
        + nishiren,
        "rvc_full": "Guide Vocal: CHiAKi (DiffSinger) v1.8.1, RVC v2",
        "rvc_ref": "Guide Vocal: CHiAKi (DiffSinger) v1.8.1, RVC v2 and isolated vocal resynthesis",
        "rvc_time": "Guide Vocal: CHiAKi (DiffSinger) v1.8.1, RVC v2 with time-aligned retrieval",
        "rvc_lite": "Guide Vocal: CHiAKi (DiffSinger) v1.8.1, light RVC v2 double",
        "rvc_rich": "Guide Vocal: CHiAKi (DiffSinger) v1.8.1, strong RVC v2 double",
        "rvc_parallel": "Guide Vocal: CHiAKi (DiffSinger) v1.8.1, RVC v2 mixed with an independent "
        + nishiren
        + " vocal",
        "hybrid": nishiren + " with SoulX-Singer double and source EQ",
        "clear": nishiren + " with source EQ",
        "matched": "SoulX-Singer with source EQ (lead) + " + nishiren + " (backing)",
    }
    return dict(
        lead_mode=mode,
        **(
            {"hybrid_sections": dict(model.sections)}
            if mode in ("hybrid", "rvc_parallel", "rvc_ensemble")
            else {}
        ),
        voice=voices[mode],
        reference_phrase=getattr(model, "prompt", None),
        conditioned_lead=mode.startswith("rvc_")
        or mode in ("reference", "matched", "hybrid"),
        source_eq=mode.startswith("rvc_")
        or mode in ("matched", "clear", "hybrid", "chiaki"),
        guide_terms="https://chiaki.ch/en/character/chiaki"
        if mode == "chiaki" or mode.startswith("rvc_")
        else None,
    )


def prepare_profile(model, tell, start):
    converter = (
        model
        if getattr(model, "mode", None) == "rvc_ref"
        else getattr(model, "converter", None)
    )
    if converter is not None and not converter.profile.is_file():
        tell(start, "Learning a local voice profile from the separated vocals")
        converter.prepare(
            lambda step: tell(start, f"Local RVC profile  ·  {step} of 450")
        )
