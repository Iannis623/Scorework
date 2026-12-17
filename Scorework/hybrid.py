"""One lead built from two independent, score-synchronized local singers."""

from collections import Counter
import re
import numpy as np
from scipy import ndimage, signal
import singing
from singing import HOP, RATE
from diction import Diction, normalize


def pairs(q):
    words = [re.sub("[^a-z]", "", w.lower()) for w, _ in q["units"]]
    return {(a, b) for a, b in zip(words, words[1:]) if a and b}


def ambience(x, level):
    # Fixed, diffuse early reflections with a short decay. No sampled impulse.
    rng = np.random.default_rng(42)
    t = np.arange(39200) / RATE
    ir = rng.normal(size=len(t)) * np.exp(-t * 5.2) * np.minimum(1, t * 30)
    ir[:850] = 0
    ir = signal.sosfilt(
        signal.butter(2, [280, 6100], btype="bandpass", fs=RATE, output="sos"), ir
    )
    room = signal.fftconvolve(x, ir.astype("f"))[: len(x)]
    return (x + room * (level * x.std() / max(room.std(), 0.00001))).astype("f")


def envelope(v, width):
    return np.sqrt(ndimage.uniform_filter1d(v**2, width).clip(1.0e-6))


def support(x, y, units, chorus, converted=False):
    # Keep the studio voice's sample clock. Both synths start 15 hops early.
    y = np.pad(y, (0, max(0, len(x) - len(y))))[: len(x)]
    pos = 15 * HOP
    if chorus:
        gain = np.ones(len(x))
        samples = np.arange(len(x))
        for _, n in units:
            gain = np.minimum(
                gain, 1 - 0.94 * np.exp(-(((samples - pos - 1500) / 4800) ** 2))
            )
            pos += n * HOP
        width = 3970
    else:
        gain = np.zeros(len(x), "f")
        for _, frames in units:
            n = frames * HOP
            if n > 0 and pos < len(x):
                t = np.arange(n) / RATE
                curve = np.clip(
                    np.minimum((t - 0.05) / 0.12, (t[-1] - t - 0.015) / 0.10), 0, 1
                )
                gain[pos : pos + n] = (0.5 - 0.5 * np.cos(curve * np.pi))[
                    : len(x) - pos
                ]
            pos += n
        width = 3530
    # Keep late consonants in the supporting singer below the main voice.
    gain *= np.minimum(1, envelope(x, width) / envelope(y, width))
    if chorus:
        return ambience((x + y * gain * 0.29).astype("f"), 0.20)
    if converted:
        return ambience(x + 0.34 * gain * y, 0.15)
    return ambience(x + 0.28 * gain * y, 0.085)


class Unison:
    def __init__(self, studio, reference, lexicon):
        self.studio = studio
        self.reference = reference
        self.lexicon = lexicon

    def sing(self, q):
        x = normalize(self.studio.sing(q))
        y = normalize(self.reference.sing(q))
        return support(x, y, singing.sung_units(q, self.lexicon), True)


class Hybrid:
    def __init__(self, path, studio, reference, assets, phrases, refrain=None):
        self.converted = refrain is not None
        self.prompt = (refrain or reference).prompt
        self.lexicon = singing.dictionary(assets / "cmudict.dict")
        self.counts = Counter(pair for q in phrases for pair in pairs(q))
        self.clear = Diction(path, studio)
        self.tone = Diction(path, reference, 10, 0.16)
        self.unison = Diction(
            path, Unison(studio, refrain or reference, self.lexicon), 14, 0.165
        )
        self.sections = Counter()

    def sing(self, q):
        # Repeated pairs indicate refrains. Give them one shared EQ curve.
        if any(self.counts[p] >= 3 for p in pairs(q)):
            self.sections["refrain"] += 1
            return self.unison.sing(q)
        x = self.clear.sing(q)
        if len(q["units"]) < 2:
            self.sections["solo"] += 1
            return x
        self.sections["verse"] += 1
        return support(
            x,
            self.tone.sing(q),
            singing.sung_units(q, self.lexicon),
            False,
            self.converted,
        )
