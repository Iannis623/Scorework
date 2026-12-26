"""Generate new lyrics on the pitch trajectory of a local performance."""

import numpy as np
from scipy import ndimage
import singing
import model_audio
import lyric_rhythm
import word_phones
from singing import FPS, RATE
from word_edits import clean, TOKEN
from word_timing import extract
from word_voice import rms
from reference_voice import ReferenceVoice


def prompt_indices(path, phrases):
    # Prefer stable, audible lead phrases. The top two candidates offer a
    # choice between a close microphone and a little more room or harmony.
    choices = []
    for i, q in enumerate(phrases):
        duration = sum(n for w, n in q["units"]) / FPS
        if not (1.7 < duration < 5.4) or q.get("response"):
            continue
        x = extract(path, q["start"], q["start"] + duration)
        lead = model_audio.mono(x)
        mid = rms(lead)
        if mid < 0.003:
            continue
        side = rms(x[:, 0] - lead) / mid
        cost = (
            side
            + 0.10 * abs(duration - 4.1)
            + 0.022 * abs(len(q["units"]) - 6)
            - min(0.1, mid)
        )
        choices.append((cost, i))
    if not choices:
        return [
            i for i, q in enumerate(phrases) if not q.get("response") and q.get("units")
        ]
    return [i for c, i in sorted(choices)]


class WordSinger(ReferenceVoice):
    """Make syllables distinct even in a short slot. Keep the prompt intact."""

    def key(self, q):
        file = super().key(q)
        return file.with_name("words-v1-" + file.name)

    def units(self, phrase):
        if phrase is self.prompt:
            yield from super().units(phrase)
            return
        for index, (word, n) in enumerate(phrase["units"]):
            left, right = word_phones.neighbors(phrase["units"], index, index + 1)
            seq = word_phones.english(word, self.dictionary, left=left, right=right)
            vowels = [i for i, p in enumerate(seq) if p[-1].isdigit()]
            duration = n / FPS
            if len(vowels) > 1 and duration >= 0.118 * len(vowels):
                cuts = word_phones.syllable_cuts(seq, vowels)
                # Let the main vowel carry more of a long note. Keep the
                # total exact, leave short notes evenly spaced and cap any
                # shift so a long sustain cannot swallow the next attack.
                average = duration / len(vowels)
                room = min(1., max(0., (average - .26) / .062), .338 / average)
                weights = [{"1": 1.32, "2": 1., "0": .80}[seq[i][-1]] for i in vowels]
                mean = sum(weights) / len(weights)
                saved = 0.
                for l, r, weight in zip(cuts, cuts[1:], weights):
                    span = average * (1 + room * (weight / mean - 1))
                    if phrase.get("hold_final"):
                        # Shorten long lead-in syllables only. Give all
                        # that time to this word's final vowel. The pitch
                        # curve, word edges and subsequent attacks stay put.
                        if r == len(seq):
                            span += saved
                        elif span > .29:
                            saved += span - .29
                            span = .29
                    # An isolated weak note can disappear under a long
                    # neighbouring vowel. Keep it audible, with less time.
                    part = seq[l:r]
                    if room > 0:
                        part = [ph[:-1] + "1" if ph.endswith("0") else ph for ph in part]
                    yield "en_" + "-".join(part), span
            else:
                yield "en_" + "-".join(seq), duration


def release(singers):
    """Drop all references to the note weights shared by different prompts."""
    for singer in singers:
        singer.model = None
        singer.shared.pop("model", None)


def approximate(word, lex):
    return word_phones.english(word, lex)


def register_pronunciations(singer, dictionary, edits):
    """Ensure every stage uses identical phonemes for an unfamiliar word."""
    for change in edits:
        for token in TOKEN.findall(change.get("pronounce") or change["new"]):
            name = clean(token)
            seq = singer.dictionary.get(name) or singer.dictionary.get(
                name.replace("'", "")
            )
            if not seq:
                seq = approximate(name, singer.dictionary)
                singer.dictionary[name] = seq
            dictionary[name] = word_phones.unstressed(seq)


def melody(tracker, path, st, end, phrase, short=False):
    a = max(0, st - 0.25)
    x = model_audio.mono(extract(path, a, end + 0.25))
    if not len(x) or np.max(abs(x)) < 0.00015:
        raise ValueError("This cut is silent. Check the start and end times.")
    _, f0 = tracker.pitch(x / np.max(abs(x)) * 0.8)
    t = np.arange(len(f0)) * 0.01 + a - st
    voiced = (t > 0) & (t < end - st) & (f0 > 0)
    grid = np.arange(0, end - st + 0.02, 0.01)
    if not voiced.any():
        return grid, np.interp(
            grid + st - phrase["start"], phrase["times"], phrase["pitches"]
        )
    notes = 69 + 12 * np.log2(f0[voiced] / 440)
    center = np.median(notes)
    if np.ptp(notes) > 9:
        # Correct jumps to a harmonic without flattening deliberate long leaps.
        isolated = np.abs(notes - ndimage.median_filter(notes, 21)) > 8
        if short or end - st <= 2.8:
            isolated = np.abs(notes - center) > 6
        notes[isolated] += np.round((center - notes[isolated]) / 12) * 12
    pitch = np.interp(grid, t[voiced], notes)
    return grid, ndimage.gaussian_filter1d(ndimage.median_filter(pitch, 9), 2.6)


def make_phrase(tracker, path, phrase, edit, dictionary, *, target_frames=None):
    a, b = edit["start"], edit["end"]
    i, j = edit["first"], edit["last"]
    words = [
        clean(token) for token in TOKEN.findall(edit.get("pronounce") or edit["new"])
    ]
    n = round((b - a) * FPS)
    if not words or n < max(9, 7 * len(words)):
        raise ValueError(
            "The replacement is too long for this cut. Adjust the boundary or re-sing the line."
        )
    sizes = [
        max(1, sum(p in singing.VOWELS for p in singing.phones(w, dictionary)))
        for w in words
    ]
    original_n = n
    if target_frames and n < sum(sizes) * 5:
        # A reviewed extension can make a new syllable possible without
        # moving the source boundary. Sample pitch on the original clock.
        n = max(n, round(target_frames * FPS / RATE))
    if n < sum(sizes) * 5:
        raise ValueError("Choose a longer interval for these syllables.")
    pre = np.array([v for w, v in phrase["units"]], dtype="f8")
    edges = phrase["start"] + np.r_[0, np.cumsum(pre)] / FPS
    st = min(a, edges[0]) if i else a
    end = max(b, edges[-1]) if j < len(pre) else b
    edges[0], edges[-1] = st, end
    edges[i], edges[j] = a, b
    for h in range(i, 0, -1):
        edges[h - 1] = min(edges[h - 1], edges[h] - 0.085)
    # Use some preceding context to stabilize F0. Ignore wildly displaced
    # text intervals and allow an optional, manually reviewed pitch window.
    context = edit.get("context")
    if context is not None:
        st, end = map(float, context)
        if not (0 <= st <= a <= b <= end and end - st <= 15):
            raise ValueError("Invalid pitch reference range.")
    t, pitches = melody(tracker, path, float(st), float(end), phrase, b - a <= 1.35)
    offset = sum(int(round(v * FPS)) for v in np.diff(edges)[:i]) / FPS
    if context is not None or abs(st + offset - a) > 0.037:
        offset = round((a - st) * FPS) / FPS
    dt = np.arange(0, n / FPS + 0.02, 0.01)
    f = np.interp(dt * (original_n / n) + offset, t, pitches)
    dur = lyric_rhythm.word_frames(phrase["units"][i:j], words, sizes, n)
    return dict(
        start=float(st + offset),
        units=[[w, int(d)] for w, d in zip(words, dur)],
        times=dt.tolist(),
        pitches=f.tolist(),
        dynamics=np.ones_like(dt).tolist(),
    )


def octave_layer(vocals, q):
    """Use a high double only in wide singing with strong even harmonics.

    This is a conservative indication of an octave, not a way to count singers.
    A single voice with a strong second harmonic can also meet this criterion.
    """
    from scipy import signal

    t = q["times"]
    mid = vocals.mean(1)
    if len(mid) < RATE * 0.37 or rms(vocals[:, 0] - mid) < 0.58 * rms(mid):
        return False
    f, times, z = signal.stft(mid, RATE, nperseg=2560, noverlap=2560 - 320)
    hz = 440 * np.exp2((np.interp(times, t, q["pitches"]) - 69) / 12.0)
    if np.median(hz) > 330:
        return False
    power = abs(z) ** 2
    partials = np.array(
        [np.sum(power * (abs(f[:, None] - hz[None, :] * j) < 56)) for j in range(1, 9)]
    )
    return bool(partials[1::2].sum() > 1.9 * max(1.0e-7, partials[0::2].sum()))


def same_melody(prior, current, *, fit_gap=False):
    """Reuse a guide only for a very close rhythmic and melodic repetition."""
    a, b = [sum(d for _, d in q["units"]) / FPS for q in (prior, current)]
    room = min(0.050, 0.05 * max(a, b)) if fit_gap else min(0.029, 0.03 * max(a, b))
    if min(a, b) < 0.25 or abs(a - b) > room:
        return False
    # Ignore unvoiced plosive edges where pitch estimates are unreliable.
    x = np.linspace(0.13, 0.88, 46)
    cents = [
        np.interp(x * length, q["times"], q["pitches"])
        for length, q in zip((a, b), (prior, current))
    ]
    error = np.abs(cents[0] - cents[1])
    return bool(np.median(error) < 0.55 and np.quantile(error, 0.85) < 1.17)


def rehearse(phrase, phones):
    """Sing each syllable before fitting a fast lyric into a shorter note.

    Padding the dry guide gives the singer time to pronounce weak second
    syllables. Keep the same pitch contour and the same final output span.
    """
    units = phrase["units"]
    total = sum(n for _, n in units)
    nuclei = sum(p in singing.VOWELS for p in phones)
    if nuclei < 2 or total >= 0.205 * FPS * nuclei:
        return phrase
    length = min(26 * nuclei, round(2.2 * total), round(5.0 * FPS))
    if length <= total:
        return phrase
    t = np.arange(0, length / FPS + 0.02, 0.01)
    f = np.interp(t * total / length, phrase["times"], phrase["pitches"])
    spans = np.diff(
        np.rint(np.cumsum([0] + [d for _, d in units]) * length / total)
    ).astype(int)
    return dict(
        phrase,
        units=[[w, int(d)] for (w, _), d in zip(units, spans)],
        times=t.tolist(),
        pitches=f.tolist(),
        dynamics=np.ones_like(t).tolist(),
    )
