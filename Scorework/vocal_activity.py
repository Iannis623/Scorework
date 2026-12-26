"""Quick, pitch-independent timing and delivery estimates for a vocal stem.

The worker reads the audio. The desktop only needs the small envelope and
the sustained intervals. Neither recognition nor a playable note is required.
"""

from bisect import bisect_right
from dataclasses import dataclass
import hashlib
import json
import sys


RATE = 25  # 40 ms per analysis frame, four waveform samples per frame
HOLD = 1.0
LIMIT = 2 * 60 * 60
TECHNIQUES = {"scream": "Sustained scream", "grunt": "Guttural grunt"}

# One byte per frame. The desktop can query a new interval after an edit
# without loading NumPy or reopening the stem.
RESONANT, ROUGH, LOW = 1, 2, 4


def same_call(start, end, interval):
    """Keep a delivery suggestion through small trims, never a moved cut."""
    a, b = interval
    overlap = min(b, end) - max(a, start)
    return overlap >= .65 * max(b - a, end - start)


def follow_times(times, holds):
    """A display-only clock. Keep stepping, saving and editing on the lyric times."""
    return [min([stamp] + [h.start for h in holds.get(stamp, ())
                           if not i or h.start > times[i - 1]]) for i, stamp in enumerate(times)]


@dataclass(frozen=True)
class Activity:
    duration: float
    peaks: bytes
    levels: bytes
    floor: int
    runs: tuple
    identity: str
    colour: bytes = b""

    def held(self, stamp, stop, until, *, single, previous=None, previous_end=None):
        """Associate a steady vowel with one word. Never bridge another cue."""
        k = bisect_right(self.runs, stamp + .12, key=lambda span: span[1])
        if k >= len(self.runs):
            return
        a, b = self.runs[k]
        if a > stamp + .45 or (not single and (a < stamp - .24 or stop < a + .6)):
            return
        if previous is not None and previous >= a - .12:
            return
        if a < stamp - .45 and previous_end is not None and previous_end >= stamp - .12:
            return
        if until >= b - .16 and min(b, until) - a >= HOLD:
            return a, min(b, until)

    def sound(self, start, until):
        """Find the nearby burst of sound for a short one-word cue."""
        db = self.levels
        end = min(len(db), round(until * RATE))
        i = round(start * RATE)
        if not 0 <= i < end:
            return
        # A cue can land on a consonant. Look just ahead for its vowel.
        seed = max(range(i, min(i + 8, end)), key=db.__getitem__)
        gate = max(self.floor, db[seed] - 11)
        if db[seed] < gate:
            return
        left = right = seed
        while left > max(0, i - 6) and db[left - 1] >= gate:
            left -= 1
        while right + 1 < end and db[right + 1] >= gate:
            right += 1
        return left / RATE, min(until, self.duration, (right + 1) / RATE)

    def technique(self, interval):
        """Suggest a delivery only with evidence of a rough, resonant voice.

        These are audible traits. A separated recording cannot establish
        which tissue vibrated, or the musical role of a particular call.
        """
        if not interval or not self.colour:
            return ""
        i, j = (round(t * RATE) for t in interval)
        if not 0 <= i < j <= len(self.colour):
            return ""
        frames = self.colour[i:j]
        n = len(frames)
        voice = sum(bool(x & RESONANT) for x in frames)
        rough = sum(bool(x & ROUGH) for x in frames)
        if n >= HOLD * RATE:
            # A noisy attack alone is common even in clean singing.
            if rough >= .62 * n and voice >= .77 * n:
                return "scream"
        elif 4 <= n <= round(.84 * RATE) and rough >= .40 * n and voice >= .66 * n:
            # A grunt is an isolated, low call. Allow a bright onset and a
            # quick downward sweep, but exclude syllables in running speech.
            tail = frames[n // 2:]
            if sum(bool(x & LOW) for x in tail) < .6 * len(tail):
                return ""
            quiet = max(self.levels[i:j]) - 13
            for gap in (self.levels[max(0, i - 5):i], self.levels[j:j + 5]):
                if sum(x <= quiet for x in gap) < .6 * len(gap):
                    return ""
            return "grunt"
        return ""

    def encode(self):
        return json.dumps([self.duration, self.peaks.hex(), self.levels.hex(), self.floor,
                           self.runs, self.identity, self.colour.hex()])

    @classmethod
    def decode(cls, data):
        duration, peaks, levels, floor, runs, identity, *colour = json.loads(data)
        return cls(duration, bytes.fromhex(peaks), bytes.fromhex(levels), floor,
                   tuple(map(tuple, runs)), identity, bytes.fromhex(colour[0]) if colour else b"")


def voice_colour(energy, freq, size, rate):
    """Measure periodicity twice, before and after softening spectral peaks."""
    import numpy as np

    # A harmonic stack tends to repeat in both autocorrelations. Screamed
    # vowels still have formants, but much less regular excitation. The
    # second test reduces sensitivity to a single loud overtone.
    lo, hi = np.searchsorted(freq, (100, 4500))
    power = energy[:, lo:hi]
    weights = power / np.maximum(1e-12, power.sum(axis=1, keepdims=True))

    def periodicity(spectrum):
        ac = np.fft.irfft(np.pad(spectrum, ((0, 0), (lo, 0))), n=size)
        lags = ac[:, round(.0017 * rate):round(.014 * rate)]
        return lags.max(axis=1) / np.maximum(1e-12, ac[:, 0])

    # Reject rumble, hiss and broadband separation noise. Require a clear
    # resonance somewhere in a 300 Hz window, independently of vocal pitch.
    total = np.maximum(1e-12, energy.sum(axis=1))
    sub, bass, mid, top = np.searchsorted(freq, (125, 325, 750, 3250))
    integral = np.cumsum(np.pad(weights, ((0, 0), (1, 0))), axis=1)
    span = round(300 * size / rate)
    peak = (integral[:, span:] - integral[:, :-span]).max(axis=1)
    centre = (weights * freq[lo:hi]).sum(axis=1)
    voice = ((peak > .205) & (centre < 2800) & (energy[:, :sub].sum(axis=1) < .15 * total)
             & (energy[:, bass:top].sum(axis=1) > .44 * total))
    rough = (voice & (periodicity(weights) < .56) & (periodicity(np.sqrt(weights)) < .245)
             & (weights.max(axis=1) < .25))
    low = voice & (centre < 950) & (energy[:, sub:mid].sum(axis=1) > .42 * total)
    return (voice * RESONANT + rough * ROUGH + low * LOW).astype("u1").tobytes()


def sustained(db, spectrum, floor):
    """Compare short averages either side of each possible syllable break."""
    import numpy as np

    # Compare colour, independently of level, across 160 ms on each side.
    # A pitch tracker can drop a growl or split it into dozens of notes.
    width = 4
    features = np.column_stack((db, spectrum))
    padded = np.pad(features, ((width, width), (0, 0)), mode="edge")
    total = np.cumsum(np.vstack([np.zeros((1, features.shape[1])), padded]), axis=0)
    smooth = (total[width:] - total[:-width]) / width
    bands = smooth[:, 1:]
    bands /= np.maximum(1e-8, np.linalg.norm(bands, axis=1, keepdims=True))
    same = np.sum(bands[:-width] * bands[width:], axis=1)
    step = np.abs(smooth[:-width, 0] - smooth[width:, 0])
    steady = (same[:-1] >= .90) & (step[:-1] < 5.5) & (db >= floor)
    # Bridge a single unstable frame, never a stop in the sound.
    steady[1:-1] |= steady[:-2] & steady[2:] & (db[1:-1] >= floor)
    edges = np.flatnonzero(np.diff(np.r_[False, steady, False]))
    result = []
    for a, b in edges.reshape(-1, 2):
        if b - a < round(.76 * RATE):
            continue
        gate = max(floor, np.median(db[a:b]) - 8)
        # Restore the edges lost to averaging. Include a short release into
        # quiet, but stop before a reverb tail or another sustained syllable.
        left, right = int(a), int(b)
        while left > max(0, a - width) and db[left - 1] >= gate:
            left -= 1
        while right < min(len(db), b + 10) and db[right] >= gate:
            right += 1
        if right == b + 10:
            right = int(b)
        if (right - left) / RATE >= HOLD:
            result.append((left / RATE, right / RATE))
    return tuple(result)


def analyse(path):
    """Stream a local stem in batches. Measure channel power before combining."""
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(path) as audio:
        rate = audio.samplerate
        duration = len(audio) / rate
        if not (0 < duration <= LIMIT and 8000 <= rate <= 192000 and 1 <= audio.channels <= 2):
            raise ValueError("Unsupported vocal track")
        # Restart the frame grid every four seconds to bound rounding error.
        size = round(rate / RATE)
        freq = np.fft.rfftfreq(size, 1 / rate)
        bins = np.unique(np.searchsorted(freq, [
            0, 125, 225, 350, 525, 700, 1050, 1450, 1900, 2600, 3200, 4100, 5200, 7400, 10200,
        ]))
        bins = bins[bins < len(freq)]
        window = np.hanning(size)[None, :, None]
        contours, levels, shapes, colour = [], [], [], []
        # A delivery belongs to this performance, even when two transcriptions
        # disagree about the spelling or start of a word. Hash while decoding.
        identity = hashlib.sha256(f"{rate}/{audio.channels}/".encode("ascii"))
        for data in audio.blocks(blocksize=rate * 4, frames=len(audio), dtype="float32", always_2d=True):
            identity.update(data.astype("<f4", copy=False))
            count = round(len(data) * RATE / rate)
            if not count:
                break
            if len(data) != count * size:
                # Only pad the last partial frame or adjust for rounding.
                data = np.pad(data[:count * size], ((0, max(0, count * size - len(data))), (0, 0)))
            frames = data.reshape(count, size, -1)
            power = np.mean(frames ** 2, axis=(1, 2))
            levels.append(96 + 10 * np.log10(np.maximum(1e-10, power)))
            amplitude = np.max(abs(frames), axis=2)
            contours.append(np.maximum.reduceat(amplitude, np.arange(4) * size // 4, axis=1).ravel())
            fft = np.fft.rfft(frames * window, axis=1)
            energy = np.sum(abs(fft) ** 2, axis=2)
            colour.append(voice_colour(energy, freq, size, rate))
            bands = np.add.reduceat(energy, bins, axis=1)
            shapes.append(np.sqrt(bands / np.maximum(1e-10, bands.sum(axis=1, keepdims=True))))
        if not contours:
            raise ValueError("Empty vocal track")
    db = np.clip(np.concatenate(levels), 0, 96)
    # Ignore the background left by separation, including room noise in gaps.
    floor = max(32, round(float(np.percentile(db, 95))) - 19, round(float(db.max())) - 30)
    runs = sustained(db, np.vstack(shapes), floor)
    peaks = np.clip(np.concatenate(contours), 0, 1) ** .64 * 255
    return Activity(duration, peaks.round().astype("u1").tobytes(),
                    db.round().astype("u1").tobytes(), floor, runs, identity.hexdigest(),
                    b"".join(colour))


if __name__ == "__main__":
    print(analyse(sys.argv[1]).encode())
