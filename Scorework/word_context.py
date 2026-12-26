"""Sing against a real line or its melody, and keep only the word being edited.

All paths point to the local session and optional public weights. Use the same
time grid for previews and the finished mix. Generated context is discarded.
"""

import hashlib
import json
import os
from pathlib import Path
import tempfile

import numpy as np
from scipy import ndimage, signal
import soundfile as sf

from singing import RATE, FPS, VOWELS
import word_edits as we
import word_melody
import word_prosody
import word_timing
import word_texture
from word_voice import (
    compress,
    envelope,
    reflections,
    rms,
    room_tail,
    roughness,
    smoothstep,
)

SEEDS = (666, 427, 135, 4029)
VERSION = "stereo-line-1"
CONTEXT_GUIDES = ("word", "phrase", "contour", "ensemble", "octaves", "infill")


def selection(phrase, patch, duration):
    """Select a lyric with at most a few neighboring words on either side."""
    a, b = patch["start"], patch["end"]
    words, lengths = zip(*phrase["units"])
    edges = phrase["start"] + np.cumsum([0, *lengths]) / FPS
    start, stop = patch["first"], patch["last"]
    i, j = start, stop
    while i and edges[i - 1] > a - 2.85:
        i -= 1
    while j < len(words) and edges[j + 1] < b + 2.35:
        j += 1
    lo = min(a, edges[i]) - (0.068 if i else 0.39)
    hi = max(b, edges[j]) + (0.045 if j < len(words) else 0.18)
    # A trailing held syllable in the automatic score often includes room
    # or an instrumental rest. Keep the release, skip the rest.
    if j == stop:
        hi = min(hi, b + 0.265)
    if i == start:
        lo = max(lo, a - 0.29)
    lo, hi = max(0.0, lo), min(duration, hi)
    old = " ".join(words[i:j])
    new = " ".join(
        [*words[i:start], patch.get("pronounce") or patch["new"], *words[stop:j]]
    )
    return lo, hi, old, new, i == start, j == stop


def neighbors(phrase, patch, duration):
    """Keep up to three words on each side as anchors on the local beat."""
    a, b = patch["start"], patch["end"]
    words, lengths = zip(*phrase["units"])
    i, j = patch["first"], patch["last"]
    edges = phrase["start"] + np.cumsum([0, *lengths]) / FPS
    left, right = i, j
    while left and i - left < 3 and a - edges[left - 1] < 1.6:
        left -= 1
    while right < len(words) and right - j < 3 and edges[right + 1] - b < 1.6:
        right += 1
    lo = max(0.0, min(edges[left], a) - (0.17 if not left else 0.024))
    hi = min(duration, max(edges[right], b) + (0.24 if right == len(words) else 0.04))
    if i == left:
        lo = max(lo, a - 0.19)
    if j == right:
        hi = min(hi, b + 0.29)
    pieces = (
        " ".join(words[left:i]),
        patch.get("pronounce") or patch["new"],
        " ".join(words[j:right]),
    )
    return lo, hi, pieces


def choices(patch, phones):
    selected = we.guide(patch)
    if selected != "auto":
        return [] if selected in we.NOTE_GUIDES else [selected]
    length = patch["end"] - patch["start"]
    if length > 7.5:
        return []
    syllables = sum(x in VOWELS for x in phones)
    if length < 0.46 or syllables == 1 or length < 0.31 * syllables:
        return ["word", "phrase"]
    return ["phrase", "word"]


def pitch_curve(tracker, path, start, end):
    """Track a real syllable with enough context on both sides of the cut."""
    pad = round(RATE * 0.45)
    left = round(start * RATE) - pad
    right = round(end * RATE) + pad
    wave = sf.read(
        path, start=max(0, left), stop=right, dtype="float32", always_2d=True
    )[0]
    wave = np.pad(
        wave.mean(1), (max(0, -left), max(0, right - max(0, left) - len(wave)))
    )
    hz = tracker.pitch(wave * (0.82 / max(0.00001, abs(wave).max())))[1][45:-45]
    active = np.flatnonzero(np.isfinite(hz) & (hz > 0))
    if len(active) < max(7, 0.35 * len(hz)):
        raise ValueError("Too little steady pitch here. Try a word or line guide.")
    notes = np.full(len(hz), np.nan)
    notes[active] = 69 + 12 * np.log2(hz[active] / 440)
    notes = word_melody.dominant(wave[pad:-pad], notes)
    values = np.interp(np.arange(len(hz)), active, notes[active])
    return ndimage.gaussian_filter1d(ndimage.median_filter(values, 3), 1.4)


def lower_melody(pitch):
    """Stay on the lower line if a layered pitch track jumps between registers.

    Only use this as an automatic guide on independently detected octave
    vocals. Leave solo leaps, clipped estimates and brief ornaments alone.
    """
    curve = np.asarray(pitch, dtype=np.float64)
    if curve.ndim != 1 or len(curve) < 37 or not np.isfinite(curve).all():
        return None
    anchor = np.percentile(curve, 19)
    jumps = np.abs(curve - anchor) > 6.9
    if not 0.18 <= jumps.mean() <= 0.79:
        return None
    upper = np.flatnonzero(curve > anchor + 6.9)
    if len(upper) < 9 or not 9 <= np.median(curve[upper]) - anchor <= 16.8:
        return None
    if np.max(np.diff(np.r_[-1, np.flatnonzero(~jumps), len(curve)])) < 9:
        return None
    notes = curve.copy()
    notes[jumps] -= 12 * np.round((notes[jumps] - anchor) / 12)
    if np.ptp(np.percentile(notes, [10, 90])) > 6.4:
        return None
    return ndimage.gaussian_filter1d(ndimage.median_filter(notes, 7), 1.8)


def trim(wave, first, n, *, head, tail):
    """Keep initial stops and trailing fricatives, even when the guide drifts."""
    level = envelope(wave, 0.009)
    lo = max(0, first - round(RATE * 0.16))
    hi = min(len(wave), first + n + round(RATE * 0.225))
    if hi <= lo or n < 128 or rms(wave[lo:hi]) < 0.00005:
        raise ValueError("The singer did not produce an audible word in this slot.")
    scale = np.max(level[lo:hi])
    if not np.isfinite(scale) or scale < 1e-5:
        raise ValueError("The phrase guide is silent near the word.")
    left, right = first, first + n
    # Only use energy edges where there is no adjacent syllable to steal.
    active = np.flatnonzero(level[lo:hi] > 0.044 * scale) + lo
    if head and len(active):
        left = round(
            np.clip(
                active[0] - 0.028 * RATE, first - 0.123 * RATE, first + 0.125 * RATE
            )
        )
    if tail and len(active):
        right = round(
            np.clip(
                active[-1] + 0.032 * RATE,
                first + n - 0.14 * RATE,
                first + n + 0.20 * RATE,
            )
        )
    # Find a short closure at the entrance. Leave a legato connection alone.
    if not head and first > 0:
        radius = min(round(0.099 * RATE), n // 5)
        begin = max(0, first - radius)
        window = level[begin : first + radius]
        if (
            len(window) > 4
            and window.min() < 0.062 * scale
            and window.max() > 0.12 * scale
        ):
            left = int(begin + np.argmin(window))
    left = max(0, min(left, len(wave) - 2))
    right = min(len(wave), max(right, left + min(round(n * 0.77), len(wave) - left)))
    body = wave[left:right].copy()
    if not len(body) or rms(body) < 1e-5:
        raise ValueError("The singer missed the selected syllable.")
    # Keep a natural breath instead of stretching it to fill a rest.
    if len(body) < n and tail:
        body = wave[left : min(len(wave), left + n)]
    if len(body) < n:
        body = np.pad(body, ((0, n - len(body)), (0, 0)))
    if len(body) > n:
        body = compress(body, n)
    return np.ascontiguousarray(body, dtype="f")


def repeat_key(p):
    """Only share a generated part between identical, unmodified requests."""
    if (
        not we.check_english(p)
        or p.get("sample")
        or p.get("pronounce")
        or p.get("pitch_steps")
        or any(we.rhythm(p))
        or p.get("reference", "auto") != "auto"
        or we.guide(p) != "auto"
        or we.voicing(p) != "auto"
        or we.take_number(p) != 1
    ):
        return None
    return tuple(tuple(map(we.clean, we.TOKEN.findall(p[t]))) for t in ("old", "new"))


def other_lower_part(
    guides, tracker, phrases, patches, index, melody, phones, lex, *, fit_gap=False
):
    """Try another sung interpretation only on a matching repeated melody.

    Neither the other chorus recording nor its room, timing or mix goes into
    this cut. The singer generates just a lower part, then doubles it locally.
    """
    import word_studio

    p = patches[index]
    key = repeat_key(p)
    if key is None:
        return None
    length = p["end"] - p["start"]
    tolerance = min(0.048, 0.045 * length) if fit_gap else min(0.029, 0.03 * length)
    options = [
        (abs(v["start"] - p["start"]), j)
        for j, v in enumerate(patches)
        if j != index
        and v["phrase"] != p["phrase"]
        and abs((v["end"] - v["start"]) - length) <= tolerance
        and repeat_key(v) == key
    ]
    for _, j in sorted(options)[:3]:
        v = patches[j]
        phrase = phrases[v["phrase"]]
        try:
            q = word_studio.make_phrase(tracker, guides.source, phrase, v, lex)
            if not word_studio.same_melody(melody, q, fit_gap=fit_gap):
                continue
            x = word_timing.extract(guides.source, v["start"], v["end"])
            if not word_studio.octave_layer(x, q):
                continue
            low = lower_melody(
                pitch_curve(tracker, guides.source, v["start"], v["end"])
            )
            if low is not None:
                return j, guides.render(phrase, v, phones, "contour", curve=low)
        except ValueError:
            continue
    return None


class Guides:
    """Lazy model and private cache containing only synthesized stereo cuts."""

    def __init__(self, assets, path, cache, lex):
        self.assets = Path(assets)
        self.source = path
        self.duration = sf.info(path).duration
        self.cache = Path(cache)
        import model_store

        self.weights = model_store.fingerprint(self.assets.parent.parent, "guide")
        self.lex = lex
        self.net = None

    def singer(self):
        if self.net is None:
            from word_singer import SingerModel

            self.net = SingerModel(self.assets, self.lex)
        return self.net

    def release(self):
        """Keep the request and its cache, release the mapped phrase voice."""
        if self.net is not None:
            import gc
            self.net = None
            gc.collect()

    def cached(self, digest, size, render):
        """Only keep validated synthesized samples of the changed word."""
        digest = digest.copy()
        digest.update(self.weights.encode())
        file = self.cache / ("phrase-" + digest.hexdigest() + ".npy")
        if (
            file.is_file()
            and not file.is_symlink()
            and file.stat().st_size <= size * 8 + 2048
        ):
            try:
                x = np.load(file, allow_pickle=False)
                if (
                    x.shape == (size, 2)
                    and x.dtype == np.float32
                    and np.isfinite(x).all()
                    and rms(x) > 0.00001
                ):
                    return x
            except (OSError, ValueError, EOFError):
                pass
        try:
            guide = render()
        except (RuntimeError, AssertionError, KeyError, IndexError) as err:
            raise ValueError(
                "Could not sing that phrase. Try a word or note guide."
            ) from err
        if (
            guide.shape != (size, 2)
            or not np.isfinite(guide).all()
            or rms(guide) < 0.00001
        ):
            raise ValueError("The phrase guide missed this word.")
        self.cache.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=self.cache, prefix=".phrase-") as tmp:
            part = Path(tmp) / "guide.npy"
            np.save(part, guide, allow_pickle=False)
            os.replace(part, file)
        return guide

    def infill(self, phrase, patch, tracks, tracker, prompt=None, target_frames=None):
        """Use the original as a pitch reference and generated voices for context."""
        lo, hi, pieces = neighbors(phrase, patch, self.duration)
        a, b = patch["start"], patch["end"]
        first = round(a * RATE) - round(lo * RATE)
        n = round(b * RATE) - round(a * RATE)
        size = n if target_frames is None else int(target_frames)
        if not (0.69 * n <= size <= 1.61 * n and 0.17 <= b - a <= 3.5 and hi - lo <= 6):
            raise ValueError("Choose a shorter line or try Word guide.")
        left, right, before, *_ = selection(phrase, patch, self.duration)
        if prompt is not None:
            left = max(0, prompt["start"] - 0.17)
            right = prompt["start"] + sum(d for w, d in prompt["units"]) / FPS + 0.21
            before = " ".join(w for w, d in prompt["units"])
        if not tracks or not 0 < right - left <= 10:
            raise ValueError("Use a short vocal reference for the context guide.")
        ref = word_timing.extract(self.source, left, right)
        line = word_timing.extract(self.source, lo, hi)
        previous = sum(word_timing.extract(f, lo, hi) for f in tracks)
        if (
            previous.shape != line.shape
            or first < 0
            or first + n > len(line)
            or min(rms(previous), rms(ref)) < 0.0001
        ):
            raise ValueError("Check that the generated voices cover the selected word.")
        try:
            curve = pitch_curve(tracker, self.source, a, b)
        except ValueError:
            curve = None
        seed = SEEDS[we.take_number(patch) - 1]
        options = [
            "infill-v1",
            seed,
            before,
            pieces,
            first,
            n,
            size,
            len(ref),
            len(line),
        ]
        digest = hashlib.sha256(json.dumps(options, ensure_ascii=False).encode())
        for data in (ref, line, previous):
            digest.update(np.ascontiguousarray(data, dtype="f"))
        if curve is not None:
            digest.update(np.ascontiguousarray(curve, dtype="<f8"))

        def sing():
            trial = self.singer().infill(
                ref, line, previous, before, pieces, first, n, curve, seed
            )
            if trial.shape != (n, 2):
                raise ValueError("Try moving the cut or using another guide.")
            return compress(trial, size) if n != size else trial

        return self.cached(digest, size, sing)

    def adjust_lower(
        self,
        tracker,
        phrase,
        patch,
        phones,
        curve,
        low,
        *,
        prompt=None,
        target_frames=None,
    ):
        """Calibrate a stable lower-part error in the singer, before mixing."""
        notes = _notes(tracker, low.mean(1))
        delta = word_prosody.pitch_bias(notes, curve)
        if delta is None:
            return None
        before = word_prosody.pitch_result(notes, curve)
        trial = self.render(
            phrase,
            patch,
            phones,
            "contour",
            prompt,
            curve=curve - delta,
            target_frames=target_frames,
        )
        after = word_prosody.pitch_result(_notes(tracker, trial.mean(1)), curve)
        if not word_prosody.confirms(before, after):
            return None
        return trial, dict(
            method="sung guide",
            shift=-delta,
            before=before["median"],
            after=after["median"],
            frames=after["frames"],
            within=after["within"],
            octaves=True,
        )

    def render(
        self,
        phrase,
        patch,
        phones,
        kind,
        prompt=None,
        *,
        curve=None,
        target_frames=None,
        previous=None,
        level=9,
        other_lead=None,
        tracker=None,
        alternate=None,
        report=None,
        tracks=None,
    ):
        if kind == "infill":
            return self.infill(phrase, patch, tracks, tracker, prompt, target_frames)
        a, b = patch["start"], patch["end"]
        if kind == "octaves":
            # Keep each constituent available for a single-guide fallback
            # if doubling obscures the new consonants in the actual mix.
            if curve is None or previous is None:
                raise ValueError(
                    "This cut needs two sung registers. Try Ensemble guide."
                )
            if other_lead is None:
                low = self.render(
                    phrase,
                    patch,
                    phones,
                    "contour",
                    prompt,
                    curve=curve,
                    target_frames=target_frames,
                )
            else:
                n = target_frames or (round(b * RATE) - round(a * RATE))
                if (
                    other_lead.ndim != 2
                    or other_lead.shape[1] != 2
                    or not np.isfinite(other_lead).all()
                    or abs(len(other_lead) - n)
                    > (
                        min(0.05 * RATE, 0.05 * n)
                        if alternate
                        else min(0.03 * RATE, 0.031 * n)
                    )
                    or rms(other_lead) < 1e-5
                ):
                    raise ValueError("The other lower voice does not fit this cut.")
                low = other_lead if len(other_lead) == n else compress(other_lead, n)
            group = self.render(
                phrase,
                patch,
                phones,
                "ensemble",
                prompt,
                previous=previous,
                target_frames=target_frames,
                level=level,
            )
            if len(low) != len(previous):
                previous = compress(previous, len(low))
            if tracker is not None and 0.46 * RATE <= len(low) <= 2.5 * RATE:
                try:
                    if alternate is None:
                        correction = self.adjust_lower(
                            tracker,
                            phrase,
                            patch,
                            phones,
                            curve,
                            low,
                            prompt=prompt,
                            target_frames=target_frames,
                        )
                    else:
                        other_phrase, place = alternate
                        other_curve = lower_melody(
                            pitch_curve(
                                tracker, self.source, place["start"], place["end"]
                            )
                        )
                        correction = (
                            self.adjust_lower(
                                tracker,
                                other_phrase,
                                place,
                                phones,
                                other_curve,
                                other_lead,
                            )
                            if other_curve is not None
                            else None
                        )
                except (ValueError, OSError, RuntimeError):
                    correction = None
                if correction is not None:
                    adjusted, check = correction
                    if len(adjusted) != len(low):
                        adjusted = compress(adjusted, len(low))
                    if report is not None:
                        report["register_check"] = check
                    return word_prosody.duet(previous, low, adjusted, group, balance)
            return balance(
                balance(low, previous) + 0.84 * balance(group, previous), previous
            )
        lo, hi, before, after, head, tail = selection(phrase, patch, self.duration)
        if b - a > 7.5 or hi - lo > 9.9:
            raise ValueError("Try the note guide for a long line.")
        line = word_timing.extract(self.source, lo, hi)
        ref = line
        if prompt is not None:
            t = prompt["start"]
            limit = t + sum(length for word, length in prompt["units"]) / FPS
            ref = word_timing.extract(self.source, max(0, t - 0.17), limit + 0.21)
            before = " ".join(w for w, n in prompt["units"])
        if rms(ref) < 1.0e-5:
            raise ValueError("The selected reference is too quiet. Try another line.")
        n = round(b * RATE) - round(a * RATE)
        size = n if target_frames is None else int(target_frames)
        if not n * 0.69 <= size <= n * 1.61:
            raise ValueError("This cut needs more room for natural phrasing.")
        length = n
        if kind in ("word", "contour", "ensemble"):
            line = word_timing.extract(self.source, a, b)
            after = patch.get("pronounce") or patch["new"]
            count = sum(p in VOWELS for p in phones)
            length = max(n, size, min(round(0.228 * RATE * count), round(1.9 * n)))
            if length > n:
                line = compress(line, length)
            first = round(0.10 * RATE)
            line = np.pad(line, ((first, round(0.19 * RATE)), (0, 0)))
            head = tail = True
        else:
            first = round(a * RATE) - round(lo * RATE)
        seed = SEEDS[we.take_number(patch) - 1]
        steps = 24 if kind == "phrase" else 20
        opt = [
            VERSION,
            kind,
            steps,
            seed,
            before,
            after,
            first,
            n,
            length,
            head,
            tail,
            len(ref),
            len(line),
        ]
        if size != n:
            opt.append(size)
        digest = hashlib.sha256(json.dumps(opt, ensure_ascii=False).encode())
        settings = {}
        if kind == "ensemble":
            if (
                previous is None
                or previous.shape != (n, 2)
                or not np.isfinite(previous).all()
                or rms(previous) < 0.0002
                or level not in (9, 10, 11, 12)
            ):
                raise ValueError(
                    "Ensemble guide needs the generated vocal tracks for this word."
                )
            prior = previous if n == length else compress(previous, length)
            prior = np.pad(prior, ((first, round(0.19 * RATE)), (0, 0)))
            settings["ensemble"] = (prior, first / RATE, length / RATE, level)
            digest.update(f"ensemble-v1-{level}".encode())
            digest.update(np.ascontiguousarray(prior, dtype="f"))
        if kind == "contour":
            if curve is None or not len(curve) or not np.isfinite(curve).all():
                raise ValueError("A pitch guide needs a sung note.")
            settings["guide"] = (first / RATE, length / RATE, curve)
            digest.update(np.ascontiguousarray(curve, dtype="<f8"))
        for data in (ref, line):
            digest.update(np.ascontiguousarray(data, dtype="f"))

        def sing():
            audio = self.singer().sing(
                ref, line, before, after, seed=seed, steps=steps, **settings
            )
            guide = trim(audio, first, length, head=head, tail=tail)
            return compress(guide, size) if length != size else guide

        return self.cached(digest, size, sing)


def _notes(tracker, x):
    """Pitch in semitones, with NaN for silence and unvoiced consonants."""
    if x.ndim == 2 and x.shape[1] in (1, 2):
        x = x.mean(axis=1)
    if x.ndim != 1:
        raise ValueError("Pitch tracking needs one voice on a single timeline.")
    y = np.pad(x, round(0.25 * RATE))
    hz = tracker.pitch(y * (0.86 / max(0.001, np.max(np.abs(y)))))[1][25:-25]
    return np.where(hz > 0, 69 + 12 * np.log2(np.maximum(1, hz) / 440), np.nan)


def measure_melody(tracker, source):
    """Measure clear lead singing only. A choir or a shout has no single pitch."""
    mid = source.mean(1)
    if (
        not 0.13 * RATE <= len(mid) <= 2.5 * RATE
        or rms(mid) < 0.0001
        or rms(source[:, 0] - mid) > 0.58 * rms(mid)
        or roughness(mid) >= 0.60
    ):
        return None
    target = word_melody.dominant(mid, _notes(tracker, mid))
    if np.isfinite(target).sum() < max(9, 0.45 * len(target)):
        return None

    def compare(trial):
        x = trial.mean(1)
        if rms(x) < 0.0001:
            return None
        current = word_melody.dominant(x, _notes(tracker, x))
        return word_melody.accuracy(target, current)

    return compare


def measure_duet(tracker, source):
    """Compare shared voiced frames in an octave duet. Report octave folding."""

    def path(x):
        y = x.mean(1)
        return word_melody.dominant(y, _notes(tracker, y))

    target = path(source)
    if np.isfinite(target).sum() < max(16, 0.40 * len(target)):
        return None

    def compare(trial):
        observed = path(trial)
        if len(observed) != len(target):
            return None
        measured = word_prosody.pitch_result(observed, target)
        if measured:
            measured["source_frames"] = int(np.isfinite(target).sum())
        return measured

    return compare


def match_register(tracker, source, guide, patch):
    """Correct a stable register error only if a second listen confirms the fix.

    Check the generated singer before adapting the stereo field and before
    applying any deliberate changes to notes from the sheet.
    """
    from word_pitch import shifted

    if len(guide) != len(source) or not 0.13 * RATE <= len(guide) <= 2.5 * RATE:
        return guide
    mid = source.mean(1)
    if (
        rms(mid) < 0.0001
        or rms(source[:, 0] - mid) > 0.58 * rms(mid)
        or roughness(mid) >= 0.60
    ):
        return guide
    target = word_melody.dominant(mid, _notes(tracker, mid))
    minimum = max(8, int(np.ceil(0.53 * len(target))))
    if np.isfinite(target).sum() < minimum:
        return guide
    fresh = _notes(tracker, guide.mean(1))
    diff = target - fresh
    shared = np.isfinite(diff)
    d = diff[shared]
    if len(d) < minimum:
        return word_melody.align_syllables(
            target, fresh, guide, lambda x: _notes(tracker, x), patch
        )
    delta = float(np.median(d))
    if (
        not 1.65 <= abs(delta) <= 13
        or np.median(np.abs(d - delta)) > 0.65
        or np.mean(np.sign(delta) * d > 1) < 0.75
    ):
        return word_melody.align_syllables(
            target, fresh, guide, lambda x: _notes(tracker, x), patch
        )

    # When a guide jumps down to another register between consonants,
    # pitch-shifting the entire word can smear the very short stops.
    # Require steady evidence on both vowels before replacing their pulses.
    cycles = (
        delta >= 3.5
        and np.count_nonzero(~np.isfinite(fresh)) >= 3
        and np.median(np.abs(d - delta)) < 0.48
        and min(np.nanpercentile(target, 5), np.nanpercentile(fresh, 5)) >= 41
        and np.nanpercentile(target, 95) <= 91
    )
    if cycles:
        trial = word_melody.retune_voiced(guide, fresh, target)
    else:
        # Let the formants follow the new register a little. Preserve the rest
        # of the vocal color with a linked, formant-preserving stereo shift.
        rest = round(0.63 * delta)
        n = round(len(guide) * 2 ** ((rest - delta) / 12))
        trial = compress(signal.resample(guide, n), len(guide))
        try:
            trial = shifted(trial, rest)
        except ValueError:
            # A local build of FFmpeg may lack the optional Rubber Band filter.
            return guide
    if trial.shape != guide.shape or not np.isfinite(trial).all() or rms(trial) < 1e-5:
        return guide
    after = target - _notes(tracker, trial.mean(1))
    joint = shared & np.isfinite(after)
    if joint.sum() < max(7, 0.72 * len(d)):
        return guide
    before_err = float(np.median(np.abs(diff[joint])))
    after_err = float(np.median(np.abs(after[joint])))
    if (
        after_err > min(1.15, 0.5 * before_err)
        or np.mean(np.abs(after[np.isfinite(after)]) < 1.5) < 0.75
    ):
        return guide
    patch["register_check"] = dict(
        shift=round(delta, 2),
        before=round(before_err, 2),
        after=round(after_err, 2),
        frames=int(joint.sum()),
        method="voiced cycles" if cycles else "formants",
    )
    return trial


def balance(guide, source):
    mid = guide.mean(1)
    side = guide[:, 0] - mid
    target = source.mean(1)
    if rms(side) < 0.04 * rms(mid):
        wet = reflections(mid, 1.1)
        side = wet[:, 0] - wet.mean(1)
    mid = mid * rms(target) / max(0.00001, rms(mid))
    side = side * min(12.0, rms(source[:, 0] - target) / max(0.00001, rms(side)))
    return np.stack((mid + side, mid - side), axis=1).astype("f")


def has_grit(source, guide):
    """Keep a natural shout if both the singer and guide have a rough tone."""
    return (
        len(source) >= round(0.24 * RATE)
        and rms(guide) >= 1e-5
        and roughness(source.mean(1)) > 0.64
        and roughness(guide.mean(1)) > 0.22
    )


def body(source, guide, phones, style):
    dry = balance(guide, source)
    if style == "plain":
        return dry
    lead = dry.mean(1)
    if style == "shout":
        if has_grit(source, guide):
            # A sung shout already contains consonants and noisy excitation.
            # Reinforce its vowel with a small amount of the reconstructed
            # singer's texture instead of vocoding the whole word again.
            color = word_texture.yell(
                source, lead, phones, voice=0.02, blend=0.04, amount=0.70, dist=0.35
            )
            return word_texture.projection(source, balance(dry + 0.42 * color, source))
        return word_texture.recover_presence(
            word_texture.yell(source, lead, phones), source
        )
    if style == "harmony":
        support = word_texture.harmony(source, lead, phones)
    else:
        support = word_texture.match(
            source,
            lead,
            phones,
            color=0.71,
            spread=0.53,
            side=0.7,
            depth=0.83,
            echo=0.82,
            air=0.94,
        )
    # The contextual singer already articulated the consonants. Keep its
    # independent stereo field, with more room on the held harmony notes.
    amount = 0.71 if style == "harmony" else 0.42 if style == "texture" else 0.27
    side = dry[:, 0] - lead
    center = support.mean(1)
    t = np.arange(len(lead)) / RATE
    opening = min(0.115, 0.23 * t[-1])
    mix = amount * smoothstep(t, 0.024, opening)
    u = lead * (1.0 - mix) + mix * center
    s = side * (1.0 - amount) + (support[:, 0] - center) * amount
    return balance(np.stack((u + s, u - s), axis=1), source)


def arrange(old, guide, phones, a, b, extra, style):
    """Splice into the vocal sum. No instrument track enters the envelopes."""
    n = b - a
    if guide.shape != (n, 2):
        raise ValueError("The guide does not match the reviewed timing.")
    take = body(old[a:b], guide, phones, style)
    if rms(take) < 1e-5:
        raise ValueError("No usable singing at this position.")
    hold = min(extra, len(old) - b)
    if hold < 0.11 * RATE:
        hold = 0
    mask = np.zeros(len(old), dtype="f")
    t = np.arange(n) / RATE
    mask[a:b] = smoothstep(t, 0, min(0.018, t[-1] * 0.135))
    y = np.zeros_like(old)
    y[a:b] = take
    if hold:
        mask[b : b + hold] = smoothstep(np.arange(hold), hold - 1, hold * 0.55)
        clean = np.zeros_like(old)
        clean[a:b] = take * smoothstep(t, t[-1], t[-1] - 0.035)[:, None]
        echo = room_tail(clean)
        fade = min(round(0.034 * RATE), n // 3)
        amt = smoothstep(np.arange(fade), 0, fade - 1)[:, None]
        y[b - fade : b] += (0.78 * echo[b - fade : b] - y[b - fade : b]) * amt
        y[b : b + hold] = echo[b : b + hold] * 0.78
    else:
        mask[a:b] *= smoothstep(t, t[-1], t[-1] - min(0.022, t[-1] * 0.135))
    return (old + (y - old) * mask[:, None]).astype("f"), mask
