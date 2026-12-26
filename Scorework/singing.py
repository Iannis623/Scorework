"""Generate English singing from lyrics, durations and a notated pitch curve.

The renderer runs unmodified Nishiren Gard AI DiffSinger v2.1 ONNX models.
Only symbolic parameters cross the analysis/rendering boundary.
"""

import json, re
import numpy as np
from scipy import ndimage
import onnxruntime as rt
import lyric_rhythm
import word_phones

rt.disable_telemetry_events()
RATE = 44100
HOP = 512
FPS = RATE / HOP
VOWELS = set("aa ae ah ao aw ax ay eh er ey ih iy ow oy uh uw".split())


def dictionary(path):
    d = {}
    for line in path.read_text(errors="replace").lower().splitlines():
        p = line.split("#")[0].split()
        if len(p) < 2:
            continue
        d[p[0]] = ["ax" if v == "ah0" else re.sub("[012]", "", v) for v in p[1:]]
    return d


def syllables(seq):
    nuclei = [i for i, p in enumerate(seq) if p in VOWELS]
    if len(nuclei) < 2:
        return [seq]
    cuts = [0]
    for a, b in zip(nuclei, nuclei[1:]):
        # A single intervocalic consonant starts the next syllable.
        c = max(a + 1, b - 1)
        if (
            c > a + 1
            and seq[c] in ("r", "l", "w", "y")
            and seq[c - 1] in ("b", "p", "d", "t", "k", "g", "f", "s")
        ):
            c -= 1
        cuts.append(c)
    cuts.append(len(seq))
    return [seq[a:b] for a, b in zip(cuts, cuts[1:])]


def sung_units(phrase, d):
    for word, frames in phrase["units"]:
        seq = phones(word, d) if word else ["SP"]
        # For a long English /oʊ/, sustain an open vowel and round off at
        # release. Stretching the glide across beats makes it sound like /u/.
        if seq[-1] == "ow" and frames >= 0.64 * FPS and sum(p in VOWELS for p in seq) == 1:
            glide = min(16, round(frames * 0.22))
            yield seq[:-1] + ["ao"], frames - glide
            yield ["ow"], glide
            continue
        sub = syllables(seq)
        if len(sub) == 1 or frames < sum(map(len, sub)) + 4:
            yield seq, frames
            continue
        # Reserve a distinct vowel for each syllable and let the last one sustain.
        weight = np.array([1.2 if "ax" not in s else 0.75 for s in sub])
        weights = weight / weight.sum()
        ideal = np.diff(np.rint(np.r_[0, np.cumsum(weights)] * frames)).astype(int)
        sustain = round(0.51 * FPS)
        for k in range(len(ideal) - 1):
            if ideal[k] > sustain:
                ideal[-1] += ideal[k] - sustain
                ideal[k] = sustain
        # A weak syllable with a consonant cluster can otherwise be assigned
        # fewer frames than it has phones, silently dropping a consonant.
        extra = min(2, (frames - len(seq)) // len(sub))
        minimum = [len(part) + extra for part in sub]
        ideal = np.diff(lyric_rhythm.fit_onsets(np.r_[0, np.cumsum(ideal)], minimum))
        for seq, t in zip(sub, ideal):
            yield seq, int(t)


def phones(text, d):
    weak = {
        "'cause": ["k", "ax", "z"],
        "the": ["dh", "ax"],
        "a": ["ax"],
        "to": ["t", "uw"],
        "for": ["f", "ao", "r"],
        "we're": ["w", "ih", "r"],
        "your": ["y", "ao", "r"],
    }
    return word_phones.english(text, d, singer=True, weak=weak)


def onnx(file):
    opts = rt.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.inter_op_num_threads = 1
    opts.enable_mem_pattern = False
    opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return rt.InferenceSession(str(file), opts, providers=["CPUExecutionProvider"])


class Singer:
    def __init__(self, assets):
        self.d = dictionary(assets / "cmudict.dict")
        self.base = assets / "Nishiren"
        self.models = {}
        self.ids = {}
        self.emb = {}
        for name in ["dsdur", "dsvariance", "dsmain"]:
            folder = self.base / name
            self.ids[name] = json.loads((folder / "phonemes.json").read_text())

            def color(k):
                return np.fromfile(folder / "embeds" / (k + ".emb"), "<f4")

            self.emb[name] = 0.74 * color("Standard") + 0.26 * color("Power")
        for k in [
            "dsdur/linguistic",
            "dsdur/dur",
            "dsvariance/linguistic",
            "dsvariance/variance",
            "dsmain/acoustic",
            "dsvocoder/gda_pc-hifigan",
        ]:
            self.models[k] = onnx(self.base / (k + ".onnx"))

    def run(self, model, **x):
        return self.models[model].run(None, x)

    def speaker(self, name, n):
        return np.tile(self.emb[name], (1, n, 1)).astype("float32")

    def info(self, name, ph):
        ids = self.ids[name]
        return dict(
            tokens=np.array([[ids[s] if s == "SP" else ids["en/" + s] for s in ph]], np.int64),
            languages=np.array([[0 if s == "SP" else 3 for s in ph]], np.int64),
        )

    def sing(self, phrase):
        # Durations and phoneme groups include room for consonant attacks.
        units = [(["SP"], 15)]
        units.extend(sung_units(phrase, self.d))
        units.append((["SP"], 22))
        ph = sum((s for s, n in units), [])
        div = [len(s) for s, n in units]
        length = [n for s, n in units]
        n = sum(length)
        pitch = np.interp((np.arange(n) - 15) / FPS, phrase["times"], phrase["pitches"])
        # Introduce vibrato gradually only after a vowel has settled. Short
        # consonants, transitions and already-vibrating vowels keep their contour.
        at = 0
        for seq, frames in units:
            if frames > FPS * 0.66 and any(v in VOWELS for v in seq):
                t = np.arange(frames) / FPS
                part = pitch[at : at + frames]
                natural = np.std(part - ndimage.gaussian_filter1d(part, 4))
                depth = max(0, 0.15 - 0.73 * natural)
                window = np.clip((t - 0.36) * 3, 0, 1) * np.clip((t[-1] - t) * 8, 0, 1)
                part += depth * window * np.sin(2 * np.pi * (5.2 * t + 0.08 * t * t))
            at += frames
        pitch = ndimage.gaussian_filter1d(pitch, 1.3).astype("float32")[None]
        dur_input = dict(word_div=np.array([div], np.int64), word_dur=np.array([length], np.int64))
        enc, masks = self.run("dsdur/linguistic", **self.info("dsdur", ph), **dur_input)
        midi = np.repeat(
            np.rint(pitch[0, np.cumsum(length) - np.array(length) // 2 - 1]).astype("int64"), div
        )
        weights = self.run(
            "dsdur/dur",
            encoder_out=enc,
            x_masks=masks,
            ph_midi=midi[None],
            spk_embed=self.speaker("dsdur", len(ph)),
            **dur_input,
        )[0][0]
        offset = 0
        dur = []
        for seq, frames in units:
            w = np.maximum(0.001, weights[offset : offset + len(seq)])
            offset += len(seq)
            vowels = np.array([v in VOWELS for v in seq])
            if vowels.any():
                # Keep articulation short when a word spans several beats.
                actual = frames * w / w.sum()
                # Preserve plosives and final consonants on both short and held notes.
                floors = np.array(
                    [4.3 if p in ("s", "sh", "f", "th", "z", "v", "ch", "jh") else 2.8 for p in seq]
                )
                consonants = np.where(vowels, 0, np.clip(actual, floors, 8.0))
                consonants *= min(1.0, 0.55 * frames / max(1.0, consonants.sum()))
                vowels_w = np.where(vowels, w, 0)
                w = consonants + (frames - consonants.sum()) * vowels_w / vowels_w.sum()
            # Guard very short words, preserving the exact phrase length.
            floor = 1 if frames >= len(seq) else 0
            v = (frames - floor * len(seq)) * w / w.sum()
            a = np.diff(np.rint(np.r_[0, np.cumsum(v)])).astype(int) + floor
            dur.extend(a)
        assert sum(dur) == n
        ph_dur = np.asarray([dur], dtype=np.int64)
        enc, _ = self.run("dsvariance/linguistic", **self.info("dsvariance", ph), ph_dur=ph_dur)
        vary = ["breathiness", "voicing", "tension"]
        z = np.zeros_like(pitch)
        values = self.run(
            "dsvariance/variance",
            encoder_out=enc,
            ph_dur=ph_dur,
            pitch=pitch,
            retake=np.ones((1, n, 3), bool),
            spk_embed=self.speaker("dsvariance", n),
            steps=np.asarray(8, np.int64),
            **dict.fromkeys(vary, z),
        )
        f0 = (440 * 2 ** ((pitch - 69) / 12)).astype(np.float32)
        mel = self.run(
            "dsmain/acoustic",
            **self.info("dsmain", ph),
            durations=ph_dur,
            f0=f0,
            **dict(zip(vary, values)),
            gender=z,
            # A second articulation changes consonant delivery while holding
            # the pitch contour, phoneme lengths and note boundaries fixed.
            velocity=np.full_like(z, 1.24 if phrase.get("vocal_take") == 2 else 1.0),
            spk_embed=self.speaker("dsmain", n),
            steps=np.asarray(22, np.int64),
        )[0]
        y = self.run("dsvocoder/gda_pc-hifigan", mel=mel, f0=f0)[0].ravel()
        if not np.all(np.isfinite(y)) or np.std(y) < 0.00001:
            raise ValueError("Silent or invalid vocal output")
        return y
