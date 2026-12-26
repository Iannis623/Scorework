"""Choose a local singing reference for a replacement in a layered vocal."""

import numpy as np
from scipy import signal
from singing import FPS, RATE
from word_voice import rms, roughness
from word_timing import extract
import model_audio


def describe(x):
    mid = model_audio.mono(x)
    both = rms(mid)
    side = rms(x[:, 0] - mid)
    n = 1792
    f, t, z = signal.stft(mid, RATE, nperseg=n, noverlap=n - 441)
    p = abs(z) ** 2
    power = p.sum(0) + 1e-10
    # Voiced, steady frames rather than sibilants and stops
    active = (power > np.quantile(power, 0.87) * 0.24) & (
        p[f >= 5100].sum(0) < 0.24 * power
    )
    if active.sum() < 4:
        active = power > 0.23 * power.max()
    src = p[:, active] / power[active]
    sections = [
        90,
        220,
        350,
        525,
        810,
        1270,
        1920,
        2800,
        3930,
        5100,
        7400,
        11000,
        15300,
    ]
    smooth = np.stack(
        [src[(f >= a) & (f < b)].sum(0) for a, b in zip(sections, sections[1:])]
    )
    env = np.log(0.0007 + smooth.mean(1))
    harm = np.median(np.sum(np.sort(src, axis=0)[-5:], axis=0))
    return dict(
        level=float(20 * np.log10(1.0e-6 + both)),
        width=side / max(both, 1e-5),
        rough=roughness(mid),
        tone=env,
        harm=harm,
        voiced=float(active.mean()),
    )


def pitch(q):
    return float(np.median(q["pitches"]))


def distance(a, b):
    # Dynamics, spectral shape & width. Ignore small level differences.
    color = np.sqrt(np.mean(np.minimum(abs(a["tone"] - b["tone"]), 2.3) ** 2))
    texture = 2.0 * abs(a["harm"] - b["harm"]) + abs(a["rough"] - b["rough"]) * 0.89
    space = 0.48 * abs(np.log((0.26 + a["width"]) / (0.26 + b["width"])))
    intensity = max(0.0, abs(a["level"] - b["level"]) - 3) * 0.035
    return 0.66 * color + texture + space + intensity


class References:
    """Summarize a take once. Do not retain source waveforms in the index."""

    def __init__(self, path, phrases, ranks):
        self.path = path
        self.phrases = phrases
        self.ranks = ranks
        self.default = ranks[min(len(ranks) - 1, 1)]
        self.index = None

    def pool(self):
        for rank, j in enumerate(self.ranks):
            q = self.phrases[j]
            dt = sum(n for w, n in q["units"]) / FPS
            if (
                len(q["units"]) < 3
                or dt < 1.78
                or dt > 5.4
                or not len(q.get("pitches", ()))
            ):
                continue
            start = q["start"]
            x = extract(self.path, start, start + dt)
            if len(x) < 0.90 * dt * RATE or rms(x) < 0.003:
                continue
            color = describe(x)
            if color["voiced"] < 0.18 or not np.isfinite(pitch(q)):
                continue
            yield rank, j, dt, pitch(q), color

    def nearest(self, phrase, start, end):
        if self.index is None:
            self.index = list(self.pool())
        if not self.index or end - start < 0.1:
            return self.default
        mid = extract(self.path, start, end)
        full = extract(self.path, max(0.0, start - 33500 / RATE), end + 32000 / RATE)
        if len(mid) < 0.087 * RATE or rms(mid) < 0.001 or rms(full) < 0.001:
            return self.default
        target = describe(mid)
        surround = describe(full)
        note = pitch(phrase)
        choices = []
        for rank, j, dt, register, color in self.index:
            difference = 0.73 * distance(surround, color) + 0.27 * distance(
                target, color
            )
            cost = (
                0.88 * difference
                + 0.080 * min(10, abs(register - note))
                + 0.11 * abs(dt - 3.5)
                + 0.07 * max(0, (4 - len(self.phrases[j]["units"])))
                + 0.12 * min(rank, 14) / 14
            )
            choices.append((round(cost, 3), j))
        return min(choices)[1]

    def choose(self, phrase, change, layered):
        selected = change.get("reference", "auto")
        if type(selected) is int:
            if selected not in self.ranks:
                raise ValueError(
                    "This singer reference is unavailable. Choose a lead phrase in Timing and preview → Voice and mix settings."
                )
            return selected
        if selected == "closest" or (selected == "auto" and layered):
            return self.nearest(phrase, change["start"], change["end"])
        return self.default
