"""Fit a recorded pronunciation or a real vocal insert to a word.

Guide mode moves the generated singer's sounds, with no samples of the user
in the mix. Voice mode fits the selected recording itself to the new slot.
"""

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import numpy as np
from scipy import signal, ndimage, special

import model_store
import model_audio
import singing
import word_context
import word_edits as we
import word_melody
import word_phones
import word_fit
import word_samples as ws
from word_voice import RATE, envelope, rms, smoothstep, compress, roughness


def decode(pcm):
    if not (
        4 * round(ws.MIN_SEC * RATE) <= len(pcm) <= 4 * ws.MAX_SEC * RATE
        and not len(pcm) % 4
    ):
        raise ValueError("Select between 0.1 and 8 seconds of singing.")
    x = np.frombuffer(pcm, dtype="<i2").astype("f").reshape(-1, 2) / 32768
    if rms(x - x.mean(0)) < 0.00015:
        raise ValueError("That selection is silent. Check the input and select a word.")
    return x


def trim(x):
    """Bound a spoken word without losing a quiet leading consonant."""
    level = envelope(x, 0.008)[::44]
    top = float(np.percentile(level, 99))
    if top < 0.0003:
        return 0, len(x)
    low = np.percentile(level, 10)
    hits = np.flatnonzero(level > max(top * 0.028, min(top * 0.14, low * 3.5)))
    if not len(hits):
        return 0, len(x)
    a = max(0, (hits[0] - 29) * 44)
    b = min(len(x), (hits[-1] + 47) * 44)
    if b - a < 0.10 * RATE:
        return 0, len(x)
    return int(a), int(b)


def clean_phone(seq):
    """Keep the phone inventory understood by both local singing models."""
    answer = []
    for token in seq:
        token = token.rstrip("*")
        for p in {
            "DR": ["D", "R"],
            "TR": ["T", "R"],
            "TS": ["T", "S"],
            "DZ": ["D", "Z"],
            "NK": ["NG", "K"],
            "AR": ["AA1", "R"],
            "IR": ["IH1", "R"],
            "THH": ["TH"],
        }.get(token, [token]):
            if p in word_phones.VOWELS:
                p += "0"
            if p in word_phones.VALID and (not answer or p != answer[-1]):
                answer.append(p)
    vowels = [i for i, p in enumerate(answer) if p[-1].isdigit()]
    if not vowels or len(answer) > 64:
        return []
    if not any(answer[i].endswith("1") for i in vowels):
        answer[vowels[0]] = answer[vowels[0]][:-1] + "1"
    return answer


def check_phones(seq):
    if not (
        isinstance(seq, list)
        and 0 < len(seq) <= 64
        and all(isinstance(s, str) and s in word_phones.VALID for s in seq)
        and any(s[-1].isdigit() for s in seq)
    ):
        raise ValueError(
            "Use English sound codes with a stressed vowel, such as P IY1 T S AH0."
        )
    return seq


@lru_cache(maxsize=1)
def model(location, version):
    return singing.onnx(location / "model.int8.onnx"), {
        v: k for k, v in json.loads((location / "vocab.json").read_text()).items()
    }


def events(assets, x, *, shift=0, combine=False, margin=0):
    """Local English sound peaks, in seconds from the start of the clip."""
    root = Path(assets) / "WordPhones"
    if not model_store.ready(Path(assets).parent.parent, "phones"):
        return []
    net, vocab = model(root, model_store.fingerprint(root.parents[2], "phones"))
    track = model_audio.mono(x)
    padding = 3200 + margin
    wave = np.pad(signal.resample_poly(track, 160, 441), (padding + shift, padding - shift))
    wave = (wave - wave.mean()) / (wave.std() + 1.0e-7)
    pred = net.run(None, {net.get_inputs()[0].name: wave[None].astype("f")})[0][0]
    return sound_peaks(special.softmax(pred, axis=-1), vocab, shift + margin, combine=combine)


def _combine_variants(prob, vocab, ids, strengths):
    """Pool only stress and allophone variants of the same sound.

    Keep the strongest emitted label for stress. A blank, a different
    vowel or a special token still wins if its probability is higher.
    """
    labels = ids.copy()
    families = {}
    for i, token in vocab.items():
        name = token.rstrip("*")
        vowel = name.rstrip("012")
        if vowel in word_phones.VOWELS:
            name = vowel
        if name in word_phones.VOWELS or name in word_phones.CONS:
            families.setdefault(name, []).append(i)
    for columns in families.values():
        if len(columns) < 2:
            continue
        scores = prob[:, columns]
        total = scores.sum(axis=1)
        active = total > strengths
        ids[active] = columns[0]
        labels[active] = np.asarray(columns)[scores[active].argmax(axis=1)]
        strengths[active] = total[active]
    return labels


def sound_peaks(prob, vocab, shift=0, *, combine=False):
    """Keep one point per CTC run, with its first time and strongest evidence."""
    if not len(prob):
        return []
    ids = prob.argmax(-1)
    strengths = prob[np.arange(len(ids)), ids]
    labels = _combine_variants(prob, vocab, ids, strengths) if combine else ids
    runs = np.r_[0, np.flatnonzero(np.diff(ids)) + 1, len(ids)]
    answer = []
    for a, b in zip(runs, runs[1:]):
        best = a + int(strengths[a:b].argmax())
        token = vocab.get(int(labels[best]), "")
        if not token.strip() or "<" in token or "[" in token:
            continue
        confidence = float(strengths[best])
        if confidence > 0.14:
            time = (320 * int(a) - 3200 - shift) / 16000
            answer.append((max(0.0, time), token, confidence))
    return answer


def heard(assets, x, options=()):
    """Recheck a short ambiguous word on either side of the 20 ms frame grid."""
    combine = bool(options) and len(x) <= 2 * RATE

    def decode_at(shift, margin=0):
        seq = events(assets, x, shift=shift, combine=combine, margin=margin)
        return clean_phone([p for _, p, c in seq if c > (.27 if combine else .29)])

    first = decode_at(0)
    if not options or first in options or len(x) > 2 * RATE:
        return first
    # Change padding by 9 ms, never the sound or playback speed. Let the
    # independent readings agree. Don't fill in a missing sound from the lexicon.
    candidates = [s for s in (first, decode_at(-144), decode_at(144)) if s]
    if len(candidates) < 2:
        return first
    if not first and candidates[0] != candidates[1]:
        return []

    def disagreement(s):
        return sum(distance(s, t) / max(len(s), len(t)) for t in candidates)

    best = min(candidates, key=disagreement)
    if best in options or all(s == best for s in candidates):
        return best
    # A tightly trimmed recording can change the reader's first or last
    # sound. Try 120 ms more silence on each side, still within this
    # selection. Choose an actual reading, never splice phones or add one
    # from the proposed lyric. All five passes count equally.
    candidates.extend(s for s in (decode_at(-144, 1920), decode_at(144, 1920)) if s)
    return min(candidates, key=disagreement)


def options_for(assets, word):
    if len(we.TOKEN.findall(word)) != 1:
        return []
    lex = word_fit.dictionary(Path(assets) / "cmudict.dict")
    return list(word_phones.readings(we.clean(word), lex))


def distance(x, y):
    # A partial agreement on a vowel's stress beats changing a consonant.
    cost = [float(i) for i in range(len(x) + 1)]
    for j, b in enumerate(y, 1):
        next_cost = [float(j)]
        for i, a in enumerate(x, 1):
            d = 0.0 if a == b else 0.18 if a.rstrip("012") == b.rstrip("012") else 1.0
            next_cost.append(min(cost[i - 1] + d, cost[i] + 1, next_cost[-1] + 1))
        cost = next_cost
    return cost[-1]


def check_ending(options, detected):
    """Flag a weak final consonant without rejecting an accent or a soft close.

    The overall edit distance can rate a short word highly even when the last
    sound changes its meaning. Permit any dictionary variant and avoid treating
    small voicing differences as reliable evidence for another take.
    """
    if not options or not detected:
        return False
    endings = {phones[-1] for phones in options}
    pairs = ("B P", "D T", "G K", "CH JH", "S Z", "SH ZH", "F V TH DH", "M N NG")
    heard = detected[-1]
    for pair in pairs:
        group = set(pair.split())
        if group & endings and heard in group:
            return False
    return endings.issubset(set(" ".join(pairs).split()))


def focus(assets, x, word):
    """Suggest a reversible selection when a spoken take includes extra words.

    Only English dictionary words have a target. Compare short contiguous phone
    spans, then look for quiet edges near the best match. Keep the whole waveform
    available to the caller, including every excluded lead-in and tail.
    """
    a, b = trim(x)
    default = dict(start=a, end=b, changed=False, uncertain=False, score=None)
    if (
        len(we.TOKEN.findall(word)) != 1
        or not (Path(assets) / "WordPhones/model.int8.onnx").is_file()
    ):
        return default
    options = options_for(assets, word)
    options = [q for q in options if 2 <= len(q) <= 18]
    if not options:
        return default
    seq = events(assets, x)
    if not seq:
        return dict(default, uncertain=True, score=0.0)
    best = None
    for standard in options:
        n = len(standard)
        for i in range(len(seq)):
            for j in range(i + max(2, n - 2), min(len(seq), i + n + 2) + 1):
                group = seq[i:j]
                detected = clean_phone([s for _, s, _ in group])
                if not detected:
                    continue
                score = 1.0 - distance(standard, detected) / max(n, len(detected))
                score += 0.05 * sum(c for t, p, c in group) / len(group)
                if i or j != len(seq):
                    score -= 0.08
                if group[-1][0] - group[0][0] > max(0.8, 0.21 * n):
                    score -= 0.12
                candidate = (score, j - i, -i, j)
                if best is None or candidate > best:
                    best = candidate
    if best is None:
        return dict(default, uncertain=True, score=0.0)
    score, _, i, j = best
    i = -i
    default.update(
        score=round(float(np.clip(score, 0.0, 1.0)), 3), uncertain=score < 0.45
    )
    # A quiet, closely spaced consonant can be a false detection. Move
    # boundaries only when there is a clear gap or a sizeable extra word.
    if score < 0.53:
        return default
    default["check_ending"] = check_ending(
        options, clean_phone([sound for _, sound, _ in seq[i:j]])
    )
    first, last = seq[i][0], seq[j - 1][0]
    new_a, new_b = a, b
    e = envelope(x, 0.006)

    def quiet(lo, hi, preferred):
        indexes = np.arange(max(0, round(lo * RATE)), min(len(x), round(hi * RATE)), 44)
        if not len(indexes):
            return round(preferred * RATE)
        loss = e[indexes] / max(0.0001, float(e.max())) + 0.28 * abs(
            indexes / RATE - preferred
        )
        return int(indexes[loss.argmin()])

    if (i and first - seq[i - 1][0] > 0.13) or first - a / RATE > 0.49:
        new_a = max(
            a,
            quiet(
                max(first - 0.18, seq[i - 1][0] + 0.04 if i else 0),
                first - 0.018,
                first - 0.055,
            ),
        )
    if j < len(seq) and seq[j][0] - last > 0.25:
        new_b = min(b, quiet(last + 0.09, seq[j][0] - 0.02, seq[j][0] - 0.07))
    elif b / RATE - last > 1.14:
        new_b = min(b, quiet(last + 0.13, last + 0.88, last + 0.26))
    if new_b - new_a < 0.115 * RATE or new_b - new_a > ws.MAX_SEC * RATE:
        return default
    return dict(
        default, start=int(new_a), end=int(new_b), changed=(new_a != a or new_b != b)
    )


def analyze(assets, x, word):
    options = options_for(assets, word)
    found = heard(assets, x, options)
    # Prefer a close *valid* variant, especially for soft consonants.
    # No phoneme substitutions are inferred for a phrase or a scream.
    expected = (
        min(options, key=lambda x: distance(x, found))
        if found and options
        else options[0]
        if options
        else []
    )
    return dict(
        heard=found,
        check_ending=check_ending(options, found),
        standard=expected,
        ambiguous=bool(found and expected and found != expected),
        peak=round(float(abs(x).max()), 5),
        clipped=bool(np.mean(abs(x) > 0.9997) > 0.003),
    )


def pronounce(cut, entry, lex, dictionary):
    """Register a private alias, never change the normal spelling in the lexicon."""
    if (
        we.diction(cut) != "en"
        or cut.get("pronounce")
        or len(we.TOKEN.findall(cut["new"])) != 1
        or not entry.get("phones")
    ):
        return None
    phones = check_phones(entry["phones"])
    key = "swrec" + hashlib.sha256(" ".join(phones).encode()).hexdigest()[
        :22
    ].translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
    if key in lex and list(lex[key]) != phones:
        raise ValueError("Choose another pronunciation for this word.")
    lex[key] = phones.copy()
    dictionary[key] = word_phones.unstressed(phones)
    return key


def curve(x, points=96):
    """A level-independent description of rests, voiced sounds and friction."""

    def level(y):
        e = envelope(y, 0.009)[::220]
        return np.interp(np.linspace(0, len(e) - 1, points), np.arange(len(e)), e)

    energy = level(x)
    scale = max(0.00001, np.percentile(energy, 86))

    def band(lo, hi):
        y = signal.sosfilt(
            signal.butter(3, (lo, hi), btype="bandpass", fs=RATE, output="sos"),
            x,
            axis=0,
        )
        return level(y)

    high = band(4350, 13000) / (energy + 0.02 * scale)
    vowel = band(150, 2050) / (energy + 0.02 * scale)
    dry = np.sqrt(np.clip(energy / scale, 0, 1.4))
    return np.stack((dry, high * 1.55, vowel * 0.6, np.gradient(dry) * 1.8), axis=1)


def align(x, y):
    """Map new singer positions to the timing of the named example.

    Constrained dynamic alignment in relative time. No path may reverse,
    skip a syllable, or move an edge outside the destination.
    """
    a, b = curve(x), curve(y)
    n = len(a)
    err = ((a[:, None] - b[None, :]) ** 2).sum(2)
    costs = np.full((n, n), np.inf)
    via = np.zeros((n, n, 2), dtype=np.int16)
    costs[0, 0] = 0
    for i in range(1, n):
        for j in range(max(1, i - 19), min(n, i + 20)):
            val, p, q = min(
                (costs[i - u, j - v] + (0.026 if u != v else 0), i - u, j - v)
                for u, v in ((1, 1), (2, 1), (1, 2))
                if i >= u and j >= v
            )
            costs[i, j] = val + err[i, j] + 0.00034 * (i - j) ** 2
            via[i, j] = [p, q]
    i = j = n - 1
    pairs = []
    while i or j:
        pairs.append((i, j))
        i, j = map(int, via[i, j])
    pairs.append((0, 0))
    left, right = zip(*reversed(pairs))
    t = np.arange(n)
    delta = ndimage.gaussian_filter1d(np.interp(t, right, left) - t, 2.4)
    delta *= smoothstep(np.minimum(t, t[::-1]), 0, 8)
    return np.clip(delta / (n - 1), -0.17, 0.17), b


def warp(x, n, relative):
    """Variable-rate stereo overlap-add with shared waveform offsets."""
    size = len(x)
    n = int(n)
    if min(n, size) < 2100:
        return compress(x, n)
    step = min(round(0.014 * RATE), min(size, n) // 5)
    width = 2 * step
    jitter = min(step // 2, round(0.005 * RATE))
    out = np.zeros((n, 2), dtype="f")
    out[:width] = x[:width]
    mono, side = model_audio.fold(x)
    prev = 0
    count = int(np.ceil((n - width) / step))
    for j in range(1, count + 1):
        off = round((n - width) * j / count)
        overlap = prev + width - off
        part = out[off : off + overlap]
        ref = (part[:, 0] - part[:, 1]) * 0.5 if side else part.mean(1)
        at = j / count
        where = at + np.interp(at, np.linspace(0, 1, len(relative)), relative)
        goal = round((size - width) * np.clip(where, 0, 1))
        lo, hi = max(0, goal - jitter), min(size - width, goal + jitter)
        data = mono[lo : hi + overlap]
        norm = np.r_[0, np.cumsum(data.astype("d") ** 2)]
        norms = norm[overlap:] - norm[:-overlap] + np.dot(ref, ref)
        fit = 2 * signal.correlate(data, ref, mode="valid") / np.maximum(1.0e-8, norms)
        source = lo + int(
            np.argmax(fit - 0.12 * ((np.arange(lo, hi + 1) - goal) / jitter) ** 2)
        )
        w = smoothstep(np.arange(overlap), 0, overlap - 1)[:, None]
        out[off : off + overlap] += (
            x[source : source + overlap] - out[off : off + overlap]
        ) * w
        out[off + overlap : off + width] = x[source + overlap : source + width]
        prev = off
    return out


def stress(x, reference, style):
    """Use only the example's rhythm and emphasis, retaining the chosen singer."""
    if min(len(x), len(reference)) < 0.107 * RATE:
        return x, 0.0
    delta, features = align(x, reference)
    t = np.linspace(0, 1, len(delta))
    move = delta * 0.67
    if style == "short":
        move += 0.066 * np.sin(np.pi * t)
    elif style in ("held", "scream"):
        move -= 0.046 * np.sin(np.pi * t)
    # Limit displacement in long held notes.
    move = np.clip(move, -0.140 * RATE / len(x), 0.140 * RATE / len(x))
    sung = (
        warp(x, len(x), move) if np.max(abs(move)) * len(x) > 0.005 * RATE else x.copy()
    )
    y = curve(sung)
    target = features[:, 0]
    weight = np.clip((target - y[:, 0]) * 0.28, -0.19, 0.18)
    if style == "short":
        weight -= 0.23 * smoothstep(t, 0.69, 0.97)
    if style == "scream":
        weight += 0.08 * smoothstep(t, 0.24, 0.63)
        sung = np.tanh(sung * 1.25) * 0.87
    weight *= smoothstep(np.minimum(t, 1 - t), 0, 0.05)
    gain = np.interp(
        np.linspace(0, 1, len(x)), t, ndimage.gaussian_filter1d(weight, 2.2)
    )
    return (sung * (1 + gain[:, None])).astype("f"), round(
        float(np.max(abs(move)) * len(x) * 1000 / RATE), 1
    )


def stretch(x, n, style="auto"):
    """Lengthen the stable center of a held note, protecting its attack and coda."""
    if n == len(x):
        return x.copy()
    if not 0.12 * RATE <= n <= ws.MAX_SEC * RATE:
        raise ValueError("Choose a destination from 0.12 to 8 seconds long.")
    ratio = n / len(x)
    if not 0.115 <= ratio <= 8.5:
        raise ValueError(
            "These lengths are too different. Choose Pronunciation or trim the recording."
        )
    if min(len(x), n) < 0.17 * RATE or 0.9 < ratio < 1.09:
        return compress(x, n)
    # Reserve more of the recording's natural consonant lengths on
    # large stretches. Repeated grains belong on the voiced vowel.
    if ratio > 1.0:
        f = curve(x)
        hold = np.clip((f[:, 0] + 0.5 * f[:, 2] - 1.4 * f[:, 1]) ** 2, 0, 1.7)
        hold *= smoothstep(
            np.minimum(np.arange(len(f)), np.arange(len(f))[::-1]), 1, 12
        )
        speed = 0.12 + hold
        speed = 1 + (ratio - 1) * speed / speed.mean()
    else:
        f = curve(x)
        protect = np.clip(f[:, 1] * 1.3, 0, 1)
        speed = 1 + 1.9 * protect
    t = np.linspace(0, 1, len(speed) + 1)
    edges = np.r_[0, np.cumsum(speed)]
    edges /= edges[-1]
    delta = np.interp(t, edges, t) - t
    if style == "short":
        delta += 0.046 * np.sin(t * np.pi)
    if style in ("held", "scream"):
        delta -= 0.02 * np.sin(t * np.pi)
    return warp(x, n, delta)


def release_map(x, n):
    """Keep long, quiet friction from taking the place of a held vowel.

    Measured on 1 ms blocks of the supplied take. Only a clear vowel and
    a trailing unvoiced sound qualify. Ignore an internal stop or a scream.
    """
    if min(n, len(x)) < 0.32 * RATE or not 0.42 <= n / len(x) <= 3.25:
        return None
    treble = signal.sosfiltfilt(
        signal.butter(4, 3800, fs=RATE, btype="highpass", output="sos"), x, axis=0
    ).astype("f")
    body = envelope(x, 0.011)
    peak = max(1e-5, float(np.percentile(body, 93)))
    h = (envelope(treble, 0.011) / np.maximum(body, 0.009 * peak))[::44]
    r = body[::44] / peak
    ids, groups = ndimage.label(
        ndimage.binary_closing((h > 0.54) & (r > 0.012), iterations=10)
    )
    if not groups:
        return None
    (part,) = ndimage.find_objects(ids)[-1]
    if part.stop < 0.86 * len(h) or part.start < 130 or part.stop - part.start < 155:
        return None
    good = np.flatnonzero((h[: part.start] < 0.38) & (r[: part.start] > 0.30))
    if not len(good) or good[-1] - good[0] < 96:
        return None
    if r[part].mean() > 0.255 or r[part.stop :].max(initial=0) > 0.18:
        return None
    vowel = int(good[-1])
    attack = min(int(good[0]) + 24, vowel * 0.4)
    if vowel < part.start * 0.5 or vowel < part.start - 142:
        return None
    size = len(x) / 44
    dest = n / 44
    tail = size - part.start
    hiss = min(tail * 0.9, max(78, min(128, dest * 0.14))) * 0.70
    fall = min((part.start - vowel) * 0.78, 44) * 0.70
    stretch_ratio = (dest - hiss - fall - attack) / (vowel - attack)
    if not 0.76 <= stretch_ratio <= 5.8:
        return None
    before = np.array([0, attack, vowel, part.start, size])
    after = np.array([0, attack, dest - hiss - fall, dest - hiss, dest])
    t = np.linspace(0, 1, 160)
    return np.interp(t, after / dest, before / size) - t


def retune(tracker, x, reference, *, song=False):
    """Fit the pitched part of an insert to the isolated melody where reliable."""

    def notes(v):
        mono = model_audio.mono(v)
        return word_melody.dominant(mono, word_context._notes(tracker, mono))

    dest = notes(reference)
    initial = notes(x)
    if len(initial) != len(dest) or not len(dest):
        return x, None
    shared = np.isfinite(initial) & np.isfinite(dest)
    count = int(shared.sum())
    if count < max(8, 0.20 * len(dest)):
        return x, None
    delta = dest - initial
    # Smooth singer jumps to another octave without transposing the
    # entire take's register or flattening the note bends.
    delta = np.where(shared, delta, np.nan)
    wrapped = delta - 12 * np.rint(delta / 12)
    med = float(np.nanmedian(delta))
    folded = float(np.nanmedian(wrapped))
    if abs(med) > 7 or np.nanpercentile(abs(delta - med), 85) > 7:
        delta = wrapped
        delta += np.where(delta - folded > 6, -12, np.where(delta - folded < -6, 12, 0))
    if np.nanmedian(abs(delta)) < (0.85 if song else 0.5):
        return x, None
    desired = initial + np.clip(delta, -8, 8)
    trial = word_melody.retune_voiced(x, initial, desired)
    if not np.isfinite(trial).all() or rms(trial) < 1.0e-5:
        return x, None
    result = notes(trial)
    keep = np.isfinite(result) & shared
    if keep.sum() < count * 0.65:
        return x, None
    prior = np.median(abs(desired[keep] - initial[keep]))
    after = np.median(abs(desired[keep] - result[keep]))
    if after > min(1.7, prior * 0.76):
        return x, None
    return trial, dict(
        before=round(float(prior), 2),
        after=round(float(after), 2),
        frames=int(keep.sum()),
    )


class Recording:
    """One immutable take can be placed in many slots of different lengths."""

    def __init__(self, root, cut):
        link = ws.assignment(cut)
        self.entry, data = ws.load(root, link["id"], full=True)
        self.mode = link["mode"]
        self.audio = decode(data)
        self.style = self.entry["style"]

    def describe(self, n):
        entry = self.entry
        return dict(
            name=entry["name"],
            word=entry["word"],
            origin=entry["origin"],
            mode=self.mode,
            style=self.style,
            input_ms=round(len(self.audio) * 1000 / RATE),
            output_ms=round(n * 1000 / RATE),
            source_start=entry.get("source_start"),
            large_fit=bool(not 0.45 <= n / len(self.audio) <= 2.25),
        )

    def guide(self, word, cut):
        data = self.describe(len(word))
        fresh, data["max_move_ms"] = stress(word, self.audio, self.style)
        cut["sample_info"] = data
        return fresh

    def voice(self, reference, tracker, cut):
        data = self.describe(len(reference))
        delta = None
        if self.style == "auto" and self.entry["origin"] in ("file", "tts", "mic"):
            delta = release_map(self.audio, len(reference))
        if delta is not None:
            x = warp(self.audio, len(reference), delta)
            data["held_vowel"] = True
        else:
            x = stretch(self.audio, len(reference), self.style)
        if self.style != "scream" and roughness(model_audio.mono(x)) < 0.69:
            x, check = retune(
                tracker,
                x,
                reference,
                song=self.entry["origin"] in ("isolated", "generated"),
            )
            if check:
                data["pitch_fit"] = check
        cut["sample_info"] = data
        return x
