"""Refine the time of a word in isolated stereo singing."""

from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy import ndimage, signal
import soundfile as sf
from singing import FPS, RATE
import vocal_activity
import model_audio
from word_edits import clean, minimum_ms


def extract(path, start, end):
    return sf.read(
        path,
        start=max(0, round(start * RATE)),
        stop=round(end * RATE),
        always_2d=True,
        dtype="float32",
    )[0]


def _repetitions(phrases, changes):
    """Include *unchanged* occurrences as timing references.

    Replacing only the first line should give it the same alignment as a
    replace-all operation. Never turn a reference into an additional edit.
    """
    import collections

    by_context = collections.defaultdict(list)
    by_index = {
        (p["phrase"], p["first"]): p
        for p in changes
        if not p.get("reviewed")
        and not p.get("detected_delivery")
        and p.get("timing") != "swap"
        and p["last"] == p["first"] + 1
    }
    selected = set()
    history = []
    for j, q in enumerate(phrases):
        if q.get("response") or "start" not in q:
            continue
        a = q["start"]
        for i, (raw, count) in enumerate(q.get("units", ())):
            word = clean(raw)
            b = a + count * 512 / RATE
            if len(history) >= 2:
                context = (*history[-2:], word)
                actual = by_index.get((j, i))
                if actual is not None:
                    by_context[context].append(actual)
                    selected.add(context)
                else:
                    by_context[context].append(dict(start=a, end=b, reference=True))
            history.append(word)
            a = b
    for context in sorted(selected):
        items = by_context[context]
        if len(items) >= 3:
            yield context, items


def _runs(values):
    indexes = np.flatnonzero(np.diff(np.r_[False, values, False].astype("i1")))
    return zip(indexes[::2], indexes[1::2])


def joined_stop(x):
    """Allow a stop consonant to finish before the next sung vowel.

    The closure is a deep low-frequency dip, often followed by a short
    burst. When the following vowel opens more slowly, find its sustained
    upper harmonics. The 315 ms input starts 150 ms before the prior cut.
    """
    from word_voice import envelope

    if len(x) < 0.31 * RATE:
        return 0
    grid = np.arange(-150, 159, 2)
    sample = np.rint((grid + 150) * RATE / 1000).astype(int)

    def band(f):
        filt = signal.butter(4, f, btype="bandpass", fs=RATE, output="sos")
        return envelope(signal.sosfiltfilt(filt, x), 0.007)[sample]

    low = band((100, 850))
    middle = band((900, 3800))
    level = np.median(low[(grid >= 15) & (grid <= 105)])
    opening = np.median(middle[(grid >= 87) & (grid <= 135)])
    if (
        level < 0.009
        or np.min(low[(grid >= -68) & (grid <= -3)]) > 0.57 * level
        or np.mean(middle[(grid >= -25) & (grid <= 0)]) > 0.40 * opening
        or opening < 0.155 * level
    ):
        return 0
    burst = band((5200, 11000))
    if np.max(burst[(grid >= -48) & (grid <= 10)]) < 0.045 * opening:
        return 0
    for j in np.flatnonzero((grid > 0) & (grid <= 102) & (middle > 0.78 * opening)):
        if np.quantile(middle[j : j + 15], 0.22) > 0.68 * opening:
            # Centre the release crossfade on this edge.
            return int(grid[j]) + 11 if grid[j] >= 32 else 0
    return 0


def nasal_onset(x, t, a, track, full, top):
    """Find a brief nasal closure between two vowels in connected singing.

    Compare to both neighbouring vowels so a naturally dark voice, a bass
    note in the separation or a rest cannot move the cut on its own.
    """
    if not (t[0] <= a - 0.21 and a + 0.21 <= t[-1]):
        return None

    def level(hz):
        band = signal.butter(4, hz, fs=RATE, btype="bandpass", output="sos")
        return track(signal.sosfiltfilt(band, x))

    bass = level((95, 350))
    middle = level((770, 2300))
    floor = 0.016 * top
    color = (bass + floor) / (middle + floor)
    window = np.flatnonzero((t >= a - 0.062) & (t <= a + 0.046))
    peak = window[np.argmax(color[window])]
    if bass[peak] < max(0.23 * top, 0.78 * middle[peak]):
        return None
    sides = []
    for sign in (-1, 1):
        delta = (t - t[peak]) * sign
        nearby = (delta >= 0.091) & (delta < 0.144)
        if (
            np.median(full[nearby]) < 0.27 * top
            or np.median(middle[nearby]) < 1.26 * middle[peak]
            or np.median(bass[nearby]) > 0.51 * bass[peak]
        ):
            return None
        sides.append(np.median(color[nearby]))
    if color[peak] < 3.2 * max(sides):
        return None
    active = (color > max(0.28 * color[peak], 1.5 * max(sides))) & (
        bass > 0.32 * bass[peak]
    )
    for i, j in _runs(active):
        if i <= peak < j and 6 <= j - i <= 30:
            edge = t[i] - 0.012
            if a - 0.104 < edge < a - 0.016:
                return max(a - 0.086, edge)
    return None


def _single(path, q, cut, length):
    """Refine a single cue using local pauses and fricatives.

    Onset priors are retained for legato words with no clear acoustic edge.
    The release is refined when the next line sounds under a final sibilant.
    """
    from word_voice import roughness

    a, b = cut["start"], cut["end"]
    if b - a < 0.17 or b - a > 3.5:
        return
    start = max(0.0, a - 0.54)
    stop = min(length, b + 0.34)
    x = model_audio.mono(extract(path, start, stop))
    if len(x) < 0.14 * RATE:
        return
    step = round(0.005 * RATE)
    t = start + np.arange(0, len(x), step) / RATE

    def track(y):
        return np.sqrt(
            np.maximum(
                0, ndimage.uniform_filter1d(y.astype("d") ** 2, round(0.022 * RATE))
            )
        )[::step]

    full = track(x)
    hp = signal.sosfilt(
        signal.butter(4, 4700, btype="highpass", fs=RATE, output="sos"), x
    )
    high = track(hp)
    frame = (t >= a) & (t < b)
    if frame.sum() < 15:
        return
    top = np.quantile(full[frame], 0.84)
    if top < 0.002:
        return
    ratio = high / (full + 0.006 * top)
    units = q["units"]
    first, last = cut["first"], cut["last"]
    initial = clean(units[first][0])
    final = clean(units[last - 1][0])
    candidates = []
    # Protect quiet s, f, th and sh attacks, even in a gap before a line.
    sibilance = (ratio > 0.31) & (high > top * 0.029)
    if initial.startswith(("s", "sh", "z", "f", "th", "ch")):
        for i, j in _runs(sibilance):
            if j - i >= 5 and a - 0.26 < t[i] < a + 0.087:
                candidates.append((0.7 * abs(t[i] - a), t[i] - 0.012))
    # A true breath or plosive gap can be a better boundary than a letter.
    for i, j in _runs(full < top * 0.155):
        if j - i < 4 or j >= len(t) or not a - 0.21 < t[j] < a + 0.151:
            continue
        if not (full[j : j + 29] > 0.39 * top).any():
            continue
        pos = t[j] - 0.019
        if i and t[j] - t[i] < 0.135:
            pos = max(t[i], t[j] - 0.070)
        # A soft friction sound can be quieter than the breath threshold.
        # Keep it with the word if it runs up to the voiced onset.
        if (
            initial.startswith(("th", "f", "sh", "s"))
            and i
            and 0.033 < t[j] - t[i] < 0.18
            and t[i] >= a - 0.18
        ):
            soft = (ratio[i:j] > 0.26) & (high[i:j] > 0.012 * top)
            if soft.sum() >= 5 and soft[-9:].any():
                # The 22 ms envelope includes the preceding vowel. In a
                # continuous line, avoid cutting back into its decay. Keep
                # a longer lead-in for soft consonants after a real rest.
                fading = (
                    i >= 4 and full[i - 4] > 0.25 * top and full[i - 1] < full[i - 4]
                )
                pos = t[i] - (0.004 if fading else 0.009)
        if pos < a - 0.265 or pos > b - 0.151:
            continue
        candidates.append((abs(t[j] - a) + 0.022, pos))
    if candidates:
        a = min(candidates)[1]
    elif initial.startswith(("m", "n", "l", "r", "w", "y")):
        # A nasal onset before the new vowel often has almost no treble.
        ids = np.flatnonzero((t >= a - 0.155) & (t <= a + 0.067))
        if ids.size:
            i = ids[np.argmin(high[ids])]
            window = high[max(0, i - 26) : i + 20]
            if (
                len(window) >= 25
                and high[i] < 0.31 * np.quantile(window, 0.74)
                and full[i] < 0.76 * top
            ):
                a = t[i] - 0.054
        if (
            a == cut["start"]
            and initial.startswith(("m", "n"))
            and first
            and clean(units[first - 1][0]).endswith(tuple("aeiouy"))
        ):
            edge = nasal_onset(x, t, a, track, full, top)
            if edge is not None:
                a = edge
    elif first and initial[:1] in "aeiou" and b - a > 0.37:
        ids = np.flatnonzero((t >= a - 0.14) & (t <= a + 0.05))
        if ids.size:
            i = ids[np.argmin(high[ids])]
            if high[i] < 0.46 * np.median(high[ids]) and full[i] > 0.3 * top:
                a = t[i]
            elif b - a > 0.49 and roughness(x) > 0.75:
                # Shouted words can have a sharp burst rather than a silence.
                burst = np.flatnonzero((t >= a - 0.22) & (t < a + 0.03))
                if burst.size:
                    j = burst[np.argmax(ratio[burst])]
                    if ratio[j] > 0.55 and ratio[j] > 1.8 * np.median(ratio[burst]):
                        # A bright burst a syllable earlier may be the
                        # previous word's consonant. A strong vowel after
                        # it belongs to that word. Keep the nearer dip.
                        prior = (t > t[j] + 0.035) & (t < a - 0.040)
                        carried = (full > 0.60 * top) & (ratio < 0.28)
                        if np.count_nonzero(prior & carried) >= 12:
                            nearby = np.flatnonzero((t > a - 0.060) & (t < a + 0.025))
                            if nearby.size:
                                k = nearby[np.argmin(full[nearby])]
                                if full[k] < 0.83 * top:
                                    a = t[k]
                        else:
                            a = t[j] + 0.007
    if last < len(units) and final.endswith(("s", "ss", "sh", "ce", "x", "z")):
        # Use the first release near the cue. Avoid stealing the next
        # consonant if two words end in similar fricatives.
        for i, j in _runs(ndimage.binary_closing(sibilance, structure=np.ones(4))):
            if j - i < 8 or j >= len(t):
                continue
            if max(a + 0.135, b - 0.46) < t[j] < b + 0.15 and t[i] > a + 0.064:
                b = t[j] + 0.012
                break
    if last < len(units) and not final.endswith(("s", "ss", "sh", "ce", "x", "z")):
        # A short break near the right edge, followed by another clear attack.
        ids = np.flatnonzero((t >= max(a + 0.18, b - 0.24)) & (t <= b + 0.103))
        if ids.size:
            i = ids[np.argmin(full[ids])]
            if full[i] < 0.42 * top and np.max(full[i : i + 22]) > 0.77 * top:
                b = t[i] + 0.014
        # A stop followed by a vowel can have just a few milliseconds of
        # closure before the following syllable. Look for an isolated deep
        # dip and a sustained new onset on the far side of the burst.
        if (
            final.endswith(("k", "p", "t"))
            and b - a > 0.36
            and clean(units[last][0]).startswith(tuple("aeiou"))
        ):
            from word_voice import envelope

            fine = envelope(x, 0.0054)[::step]
            hits = []
            for u, v in _runs(fine < 0.34 * top):
                if (
                    u < 17
                    or v + 15 >= len(fine)
                    or not 2 <= v - u <= 14
                    or t[u] < max(a + 0.19, b - min(0.31, 0.53 * (b - a)))
                    or t[v] > b + 0.094
                ):
                    continue
                if (
                    np.max(fine[u - 16 : u]) > 0.63 * top
                    and np.median(fine[v + 3 : v + 16]) > 0.63 * top
                    and np.max(high[u : v + 3]) > 0.012 * top
                ):
                    hits.append(t[v] + 0.012)
            if hits:
                b = min(hits, key=lambda z: abs(z - b))
            if cut["end"] - b > 0.09:
                loc = round(b * RATE) - round(start * RATE)
                left = loc - round(0.15 * RATE)
                if left >= 0:
                    extend = joined_stop(x[left : loc + round(0.165 * RATE)])
                    if extend:
                        b = min(cut["end"], b + extend / 1000)
    a, b = round(max(0.0, a), 5), round(min(length, b), 5)
    delta = abs(cut["start"] - a) + abs(cut["end"] - b)
    if delta > 0.008 and b - a >= max(0.12, 0.45 * (cut["end"] - cut["start"])):
        cut.update(start=a, end=b, timing="vocal boundary")


def earlier_release(x):
    """Find an early sibilant release in a repeated line, relative to its cut.

    The chorus template estimates the usual boundary. One performance can
    still be a few tens of milliseconds early. Only trust a local correction
    when the previous hiss peaks in a distinct gap between two voiced sounds
    and has already decayed at the template boundary.
    """
    from word_voice import envelope

    if len(x) < round(0.28 * RATE):
        return 0
    stride = round(0.0025 * RATE)
    t = np.arange(0, len(x), stride) / RATE - 0.185

    def band(kind, freq):
        filt = signal.butter(4, freq, btype=kind, fs=RATE, output="sos")
        return envelope(signal.sosfiltfilt(filt, x), 0.009)[::stride]

    low = band("bandpass", (100, 1100))
    hiss = band("highpass", 5600)
    area = np.flatnonzero((-0.085 < t) & (t < 0.015))
    h = area[np.argmax(hiss[area])]
    d = area[np.argmin(low[area])]
    vowel = min(
        np.median(low[(-0.185 < t) & (t < -0.115)]),
        np.median(low[(0.022 < t) & (t < 0.088)]),
    )
    after = np.median(hiss[(t >= 0) & (t < 0.012)])
    if (
        vowel < 0.003
        or hiss[h] < 1.7 * after
        or abs(t[h] - t[d]) > 0.028
        or t[h] > -0.024
    ):
        return 0
    quiet = (
        (hiss > max(0.35 * hiss[h], 0.38 * vowel))
        & (low < 0.58 * vowel)
        & (abs(t - t[d]) < 0.040)
    )
    offset = round(1000 * (max(t[d], t[h]) + 0.012))
    return offset if quiet.sum() >= 4 and -67 <= offset <= -14 else 0


def protect_edges(file, phrase, original, cut, length):
    """Keep a neighbour's sibilant when the loudest dip falls inside it."""
    units = phrase["units"]
    first, last = cut["first"], cut["last"]
    sounds = ("s", "z", "f", "th", "ch", "sh")
    release = ("s", "z", "sh", "ce", "se", "ze", "ch", "th", "f", "x")
    a, b = cut["start"], cut["end"]
    if b - a > 3.5 or b - a < 0.16:
        return
    if (
        cut.get("timing") == "repeated phrase"
        and not cut.get("reviewed")
        and a >= 0.185
        and first
        and b - a >= 0.45
        and clean(units[first - 1][0]).endswith(release)
        and not clean(units[first][0]).startswith(sounds)
    ):
        offset = earlier_release(model_audio.mono(extract(file, a - 0.185, a + 0.1)))
        if offset:
            a = round(a + offset / 1000, 5)
            cut.update(start=a, edge_checked=True, early_release_ms=offset)
    protect_before = (
        first
        and b - a < 0.45
        and clean(units[first - 1][0]).endswith(release)
        and not clean(units[first][0]).startswith(sounds)
    )
    protect_after = (
        last < len(units)
        and clean(units[last][0]).startswith(sounds)
        and not clean(units[last - 1][0]).endswith(release)
    )
    if not (protect_before or protect_after):
        return
    left = max(0.0, a - 0.21)
    x = model_audio.mono(extract(file, left, min(length, b + 0.34)))
    if len(x) < 0.14 * RATE:
        return
    step = round(0.005 * RATE)
    from word_voice import envelope

    full = envelope(x, 0.01)[::step]
    amp = np.quantile(full, 0.83)
    if amp < 0.002:
        return
    hp = signal.sosfilt(
        signal.butter(4, 4700, fs=RATE, btype="highpass", output="sos"), x
    )
    high = envelope(hp, 0.009)[::step]
    active = (high > 0.39 * full) & (high > 0.045 * amp)
    hits = [
        (left + i * step / RATE, left + j * step / RATE)
        for i, j in _runs(active)
        if 8 <= j - i < 53 and i and j < len(full) - 1
    ]
    if protect_before:
        choices = [v for u, v in hits if u < a < v and v - a < 0.085]
        if choices:
            a = min(choices) - 0.006
    if protect_after:
        target = original["end"] if abs(original["end"] - b) < 0.21 else b
        choices = [
            u
            for u, v in hits
            if max(a + 0.135, b - 0.218) < u < b + 0.145
            and u - 0.145 < target < v + 0.07
        ]
        if choices:
            b = min(choices, key=lambda u: abs(u - target)) - 0.006
    if b - a >= 0.13 and abs(a - cut["start"]) + abs(b - cut["end"]) > 0.008:
        cut.update(start=round(a, 5), end=round(b, 5), edge_checked=True)
        if cut.get("timing") != "repeated phrase":
            cut["timing"] = "vocal boundary"


@lru_cache(maxsize=1)
def _activity(path, stamp):
    # A worker may review several candidate takes from the same file.
    # Do not keep stem samples, or reuse measurements after a new separation.
    return vocal_activity.analyse(path)


def _deliveries(file, phrases, edits, suggestions=None):
    """Use the same isolated-vocal evidence as the desktop lyric display."""
    possible = []
    neighbors = []
    for row, p in enumerate(edits):
        p.pop("detected_delivery", None)
        p.pop("next_call", None)
        i = p.get("phrase")
        if p.get("pitch_only") or p.get("timing") == "swap" or i is None:
            continue
        phrase = phrases[i]
        if phrase.get("response") or "start" not in phrase:
            continue
        if p.get("last") == len(phrase["units"]) and i + 1 < len(phrases):
            following = phrases[i + 1]
            if (not following.get("response") and "start" in following
                    and len(following.get("units", ())) == 1):
                neighbors.append((p, i + 1))
        if (p.get("last") == p.get("first", -2) + 1
                and (len(phrase["units"]) == 1 or p["end"] - p["start"] >= .6)):
            possible.append((row, p))
    if not possible and not neighbors:
        return
    try:
        stat = Path(file).stat()
        track = _activity(Path(file), (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
    except (OSError, RuntimeError, ValueError):
        # Optional analysis may be unavailable, e.g. for very long stems.
        return
    def measure(i, first):
        phrase = phrases[i]
        single = len(phrase["units"]) == 1
        start = phrase["start"] + sum(d for _, d in phrase["units"][:first]) / FPS
        stop = start + phrase["units"][first][1] / FPS
        until = track.duration
        for j in range(i + 1, len(phrases)):
            if phrases[j].get("start", 0) > start:
                until = min(until, phrases[j]["start"])
                break
        if first + 1 < len(phrase["units"]):
            until = min(until, stop)
        previous = None
        if first:
            previous = start - phrase["units"][first - 1][1] / FPS
        elif i and "start" in phrases[i - 1]:
            prior = phrases[i - 1]
            # Arrangement frames can stretch the preceding lyric across a
            # late cue. Protect its last onset, not its inferred release.
            previous = prior["start"] + sum(d for _, d in prior["units"][:-1]) / FPS
        interval = track.held(start, stop, until, single=single, previous=previous)
        if not interval and single:
            burst = track.sound(start, until)
            if burst and burst[1] - burst[0] < vocal_activity.HOLD:
                interval = burst
        return track.technique(interval), interval

    for row, p in possible:
        kind, interval = measure(p["phrase"], p["first"])
        if not kind:
            continue
        a, b = interval
        if suggestions is not None:
            suggestions[row] = (kind, interval)
        if p.get("reviewed"):
            # Respect a user trim. A moved cut might refer to a different
            # sound entirely, so never trust a suggestion from an old draft.
            if not vocal_activity.same_call(p["start"], p["end"], interval):
                continue
        else:
            if (b - a) * 1000 < minimum_ms(p.get("pronounce") or p.get("new", "")):
                continue
            p.update(start=a, end=b, timing="vocal boundary")
        p["detected_delivery"] = kind

    # A late cue can give the preceding word several seconds of the scream.
    # Reserve its attack even if the user only changed that preceding word.
    for p, following in neighbors:
        kind, interval = measure(following, 0)
        if not kind or p.get("detected_delivery"):
            continue
        onset = interval[0]
        if p["start"] < onset <= p["end"] + .4:
            p["next_call"] = onset


def timings(file, phrases, edits, *, suggestions=None):
    """Adjust repeated words by matching vocal spectra across their phrases.

    Word alignments in an empty instrumental gap can be seconds early or
    late. Estimate a common template only with three or more occurrences
    of the same words. Nonrepeating edits keep the original cue as a prior.
    """
    changes = [dict(p) for p in edits]
    _deliveries(file, phrases, changes, suggestions)
    if all(p.get("reviewed") for p in changes):
        return changes
    length = sf.info(file).duration
    for context, items in _repetitions(phrases, changes):
        regions = []
        total = np.median([p["end"] - p["start"] for p in items])
        for p in items:
            start = max(0, p["start"] - 2.85)
            x = model_audio.mono(extract(file, start, p["end"] + 2.35))
            if len(x) < RATE:
                continue
            f, ts, z = signal.stft(
                signal.resample_poly(x, 160, 441), 16000, nperseg=768, noverlap=608
            )
            feature = np.log1p(abs(z) * 2300)
            feature -= feature.mean(axis=0)
            feature /= np.maximum(np.linalg.norm(feature, axis=0), 0.00001)
            regions.append((p, start, x, feature))
        if len(regions) < 3:
            continue
        opts = []
        for p, start, x, z in regions[:: max(1, len(regions) // 7)][:10]:
            offset = round((p["start"] - start) * 100)
            a = offset - 83
            if a < 0:
                continue
            clip = z[:, a : offset + round(100 * min(1.13, total))]
            scores = []
            for q, t, y, v in regions:
                if v.shape[1] < clip.shape[1]:
                    break
                cc = (
                    signal.fftconvolve(v, clip[::-1, ::-1], mode="valid")[0]
                    / clip.shape[1]
                )
                prior = (q["start"] - t) * 100 - 83
                idx = int(
                    (cc - 0.024 * ((np.arange(len(cc)) - prior) / 100) ** 2).argmax()
                )
                scores.append((float(cc[idx]), t + idx * 0.01 + 0.83))
            if len(scores) == len(regions):
                penalty = np.median(
                    [
                        abs(a["start"] - time)
                        for (a, _, _, _), (_, time) in zip(regions, scores)
                    ]
                )
                opts.append(
                    (sum(c for c, u in scores) - penalty * len(regions) / 4, scores)
                )
        if not opts:
            continue
        _, matches = max(opts, key=lambda x: x[0])
        if np.median([v for v, t in matches]) < 0.52:
            continue
        # A preceding fricative is a reliable boundary between two words.
        shifts = []
        has_fricative = context[-2].endswith(("s", "z", "sh", "ch", "x", "ce"))
        for (p, start, x, v), (confidence, onset) in zip(regions, matches):
            t = np.arange(len(x)) / RATE + start
            if has_fricative:
                hp = signal.sosfilt(
                    signal.butter(4, 6400, btype="highpass", fs=RATE, output="sos"), x
                )
                hf = ndimage.uniform_filter1d(hp**2, round(0.024 * RATE))
                near = (t >= onset - 0.46) & (t <= onset + 0.09)
                if near.any() and hf[near].max() > 6 * np.median(hf[near]):
                    shifts.append(t[(near * hf).argmax()] - onset + 0.030)
        shift = float(np.median(shifts)) if len(shifts) >= 2 else 0
        widths = []
        for (p, start, x, v), (confidence, onset) in zip(regions, matches):
            t = np.arange(len(x)) / RATE + start - (onset + shift)
            env = ndimage.uniform_filter1d(x**2, round(0.036 * RATE))
            level = env[(t > 0) & (t < min(total, 0.6))]
            if confidence < 0.44 or not len(level):
                continue
            active = env >= 0.38 * np.quantile(level, 0.80)
            quiet = np.flatnonzero((~active) & (t >= 0.48 * total) & (t < total * 1.1))
            for z in quiet[::110]:
                if active[z : z + int(0.102 * RATE)].mean() < 0.12:
                    widths.append(t[z])
                    break
        width = float(np.median(widths)) if len(widths) >= 2 else total
        for (p, _, _, _), (confidence, onset) in zip(regions, matches):
            a = round(onset + shift, 4)
            b = min(length, round(a + width, 4))
            if (
                confidence >= 0.44
                and a > 0
                and b > a + 0.10
                and abs(p["start"] - a) < 1.55
            ):
                p.update(start=a, end=b, timing="repeated phrase")
    for original, p in zip(edits, changes):
        if p.get("reviewed") or p.get("timing") == "swap" or p.get("detected_delivery"):
            continue
        phrase = phrases[p["phrase"]]
        if p.get("timing") != "repeated phrase":
            _single(file, phrase, p, length)
            if p["last"] == len(phrase["units"]) and p["last"] - p["first"] == 1:
                # The transcript generally omits an answer from a delay.
                # A following singer or a neighbouring edit takes precedence.
                from word_echo import bounds

                next_start = min(
                    [length]
                    + [v["start"] for v in phrases if v["start"] > phrase["start"]]
                )
                prev = clean(phrase["units"][p["first"] - 1][0]) if p["first"] else ""
                this = clean(phrase["units"][p["first"]][0])
                span = bounds(
                    file,
                    p["start"],
                    p["end"],
                    next_start - p["end"],
                    vowel=prev.endswith(("m", "n", "ng"))
                    and this.startswith(tuple("aeiou")),
                )
                if span:
                    p.update(
                        start=span[0],
                        end=span[1],
                        timing="vocal boundary",
                        echo_checked=True,
                    )
        protect_edges(file, phrase, original, p, length)
        if "next_call" in p and p["next_call"] < p["end"]:
            p.update(end=p["next_call"], timing="vocal boundary")
    return changes


def matching_cuts(file, phrases, cut, exclude):
    """Find repeated contexts as references for a single new chorus word.

    Only the requesting word is changed. These local templates go through
    the same acoustic timing checks as an edit of all occurrences.
    """
    if cut["last"] != cut["first"] + 1 or not 0 <= cut["phrase"] < len(phrases):
        return []
    seen = []
    context = None
    found = []
    for j, q in enumerate(phrases):
        if q.get("response") or "start" not in q:
            continue
        a = q["start"]
        for i, (word, duration) in enumerate(q.get("units", ())):
            b = a + duration * 512 / RATE
            seen = [*seen[-2:], clean(word)]
            if j == cut["phrase"] and i == cut["first"]:
                context = tuple(seen)
            if len(seen) == 3 and clean(word) == clean(cut["old"]):
                found.append(
                    (
                        tuple(seen),
                        dict(
                            phrase=j,
                            first=i,
                            last=i + 1,
                            start=a,
                            end=b,
                            old=word,
                            new=cut["new"],
                        ),
                    )
                )
            a = b
    rows = [row for prefix, row in found if prefix == context]
    if not 3 <= len(rows) <= 40:
        return []
    rows = [
        p
        for p in rows
        if p["phrase"] != cut["phrase"] and (p["phrase"], p["first"]) not in exclude
    ]
    if not rows:
        return []
    return [
        p for p in timings(file, phrases, rows) if p.get("timing") == "repeated phrase"
    ]


if __name__ == "__main__":
    import engine  # noqa: F401 - apply the offline worker sandbox
    import sys, json
    from pathlib import Path
    import stem_audio

    request = json.load(sys.stdin)
    root = Path(request["session"])
    take = stem_audio.generated(root)
    phrases = json.loads((take / "Arrangement.json").read_text())["phrases"]
    suggestions = {}
    rows = timings(root / "vocals.flac", phrases, request["patches"], suggestions=suggestions)
    if request.get("references"):
        from word_studio import prompt_indices

        references = []
        for i in sorted(prompt_indices(root / "vocals.flac", phrases)):
            q = phrases[i]
            start = q["start"]
            duration = sum(d for _, d in q["units"]) * 512 / RATE
            references.append([i, start, duration, " ".join(w for w, _ in q["units"])])
        print(json.dumps(dict(rows=rows, references=references, base=take.name,
                              suggestions=suggestions)))
    else:
        print(json.dumps(rows))
