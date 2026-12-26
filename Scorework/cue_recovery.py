"""Look for missed English lines using only this song's isolated vocal."""

import re
import sys
import numpy as np
from scipy import signal, fft, ndimage
import soundfile as sf


def unprompt(words):
    """Remove an exact decoder instruction leaked as sung words."""
    keys = [re.sub("[^a-z]", "", w["word"].lower()) for w in words]
    out = []
    i = 0
    while i < len(words):
        if keys[i : i + 7] == [
            "song",
            "lyrics",
            "including",
            "background",
            "vocals",
            "in",
            "parentheses",
        ]:
            i += 7
        elif keys[i : i + 3] == ["english", "song", "lyrics"]:
            i += 3
            if keys[i : i + 5] == ["with", "backing", "vocals", "and", "echoes"]:
                i += 5
        else:
            out.append(dict(words[i]))
            i += 1
    return out


def features(path):
    # 10 ms frames. Keep amplitude and time-varying spectral shape separate.
    with sf.SoundFile(path) as f:
        rate = f.samplerate
        x = np.concatenate(
            [
                b.mean(axis=1)
                for b in f.blocks(blocksize=rate * 10, dtype="float32", always_2d=True)
            ]
        )
    if rate != 12000:
        x = signal.resample_poly(x, 12000, rate)
    n = len(x) // 120
    if n < 1:
        return np.empty(0), np.empty((0, 60))
    e = np.sqrt((x[: n * 120].reshape(-1, 120) ** 2).mean(1))
    z = np.lib.stride_tricks.sliding_window_view(np.pad(x, (300, 420)), 720)[::120][:n]
    win = np.hanning(720).astype("f")
    spec = np.vstack(
        [
            abs(fft.rfft(row * win, n=960))[:, :480].reshape(len(row), 60, 8).mean(2)
            for row in np.array_split(z, max(1, n // 300))
        ]
    )
    s = np.log(0.02 + spec / (np.percentile(e, 95) + 0.001))
    s -= s.mean(1)[:, None]
    s -= ndimage.uniform_filter1d(s, 115, axis=0)
    s /= np.maximum(2.0, np.linalg.norm(s, axis=1, keepdims=True))
    return e, s


def gaps(words, e):
    if not len(e):
        return []
    threshold = max(0.003, np.percentile(e, 99.5) * 0.11)
    active = ndimage.uniform_filter1d(e, 12) > threshold
    uncovered = ndimage.binary_closing(np.pad(active, 40), np.ones(40))[40:-40]
    for w in words:
        begin = max(0, round(100 * w["start"]) - 16)
        end = round(100 * min(w["end"] + 0.23, w["start"] + 2.6))
        uncovered[begin:end] = False
    return [
        (g.start, g.stop)
        for (g,) in ndimage.find_objects(ndimage.label(uncovered)[0])
        if g.stop - g.start >= 175
        and active[g].sum() >= 115
        and e[g].max() > threshold * 2
    ]


def matches(e, s, holes):
    # Only propagate a line when the same delay wins in nearby windows.
    n = 260
    if len(e) < n * 2 or not holes:
        return
    u = e.astype("d")

    def energy(x):
        c = np.r_[0, np.cumsum(x)]
        return c[n:] - c[:-n]

    denom = np.sqrt(np.maximum(1e-8, energy(u * u) - energy(u) ** 2 / n))
    for left, right in holes:
        clusters = []
        for t in range(left + 40, right, 85):
            a = max(0, min(t - n // 2, len(e) - n))
            v = u[a : a + n] - u[a : a + n].mean()
            corr = (
                signal.correlate(u, v, mode="valid")
                / denom
                / max(1e-5, np.linalg.norm(v))
            )
            top = signal.find_peaks(corr, distance=50, height=0.50)[0]
            for i in top[np.argsort(corr[top])[-12:]]:
                delay = int(a - i)
                if abs(delay) < n:
                    continue
                d = float(np.mean(np.sum(s[i : i + n] * s[a : a + n], axis=1)))
                if d < 0.34:
                    continue
                item = (t, delay, d + float(corr[i]))
                for group in reversed(clusters):
                    if abs(group[-1][1] - delay) <= 3 and t - group[-1][0] <= 175:
                        group.append(item)
                        break
                else:
                    clusters.append([item])
        for group in clusters:
            if len(group) < 2 or max(x[2] for x in group) < 1.02:
                continue
            offset = round(np.median([x[1] for x in group]))
            yield (
                max(left, group[0][0] - 125),
                min(right, group[-1][0] + 125),
                offset,
                float(np.mean([x[2] for x in group])),
            )


def repeat(words, e, s):
    candidates = []
    for a, b, offset, score in matches(e, s, gaps(words, e)):
        found = []
        for w in words:
            start = round(100 * w["start"]) + offset
            if a <= start < b and w["end"] - w["start"] < 2.8:
                found.append(
                    dict(
                        w,
                        start=start / 100,
                        end=min(round(w["end"] + offset / 100, 3), b / 100),
                        confidence=round(min(0.7, w.get("confidence", 0.5)), 3),
                        recovered="repeat",
                    )
                )
        if len(found) > 1:
            candidates.append((score + min(20, len(found)) * 0.01, a, b, found))
    occupied = np.zeros(len(e), bool)
    additions = []
    for _, a, b, found in sorted(candidates, key=lambda x: -x[0]):
        fresh = [w for w in found if not occupied[round(100 * w["start"])]]
        if len(fresh) > 1:
            additions += fresh
            occupied[a:b] = True
    return additions


def merge_repeats(words, additions):
    """Resolve shifted timestamps before inserting a second copy of a lyric.

    A decoder can timestamp several consecutive words at one late instant.
    A matched recording then appears to fill a gap immediately before the
    same words. Keep the text once, anchored to the matched onset.
    """
    from second_pass import key

    ordered = sorted(words + additions, key=lambda w: w["start"])
    fresh = {id(w) for w in additions}
    revised = []
    moved = 0
    i = 0
    while i < len(ordered):
        j = i
        while j < len(ordered) and id(ordered[j]) in fresh:
            j += 1
        count = j - i
        if not count:
            revised.append(ordered[i])
            i += 1
            continue
        proposal = ordered[i:j]
        following = ordered[j : j + count]
        tokens = list(map(key, proposal))
        if (
            3 <= count <= 10
            and len(set(tokens)) >= 2
            and tokens == list(map(key, following))
            and not any(w.get("backing") for w in proposal + following)
            and 0 <= following[0]["start"] - proposal[-1]["end"] <= 0.4
            and following[0]["start"] - proposal[0]["start"] < 2.6
            and min(np.diff([w["start"] for w in proposal])) > 0.08
            and min(np.diff([w["start"] for w in following])) < 0.05
            and min(w.get("confidence", 1) for w in following) < 0.5
        ):
            for new, old in zip(proposal, following):
                revised.append(
                    dict(old, start=new["start"], end=new["end"], recovered="timing")
                )
            revised[-1]["end"] = following[-1]["end"]
            moved += count
            j += count
        else:
            revised.extend(proposal)
        i = j
    return revised, moved


def decode_clip(model, clip, scale, left, start, end):
    """Decode without a text prompt. Convert word times to the original clock."""
    from second_pass import decode

    result = model.transcribe(
        clip,
        language="en",
        fp16=False,
        beam_size=3,
        sample_len=min(180, 18 + round((end - start) * 11)),
        condition_on_previous_text=False,
        temperature=0,
        word_timestamps=True,
        verbose=None,
    )
    return unprompt(decode(result, scale, left, start, end))


def agreed_gap(decodes, words, start, end):
    """Keep only matching text and timing from two contextual decodes.

    Both passes have to recognize the words just before the gap. A fade may
    contain real syllables below the activity threshold, but never expand
    into a later line, another detected gap or a long instrumental outro.
    """
    from second_pass import key

    before = [w for w in words if w["start"] < start]
    if len(before) < 2:
        return []
    lower = max(start - 0.18, before[-1]["end"] + 0.01)
    if lower >= end:
        return []
    groups = []
    for raw in decodes:
        prior = [w for w in raw if w["start"] < lower]
        if (
            len(prior) < 2
            or list(map(key, prior[-2:])) != list(map(key, before[-2:]))
            or abs(prior[-1]["end"] - before[-1]["end"]) > 0.7
        ):
            return []
        group = [w for w in raw if lower <= w["start"] < end - 0.05]
        if len(group) < 2 or any(w["end"] - w["start"] > 2.8 for w in group):
            return []
        groups.append(group)
    first, second = groups
    keys = list(map(key, first))
    if keys != list(map(key, second)) or any(
        abs(a["start"] - b["start"]) > 0.5 for a, b in zip(first, second)
    ):
        return []
    scores = [np.mean([w["confidence"] for w in g]) for g in groups]
    if min(scores) < 0.36 or max(scores) < 0.61:
        return []
    if len(set(keys)) < max(2, len(keys) * 0.22):
        # Permit short, separately timed calls such as two sustained vowels.
        if (
            len(keys) > 4
            or len(keys[0]) > 5
            or any(min(np.diff([w["start"] for w in g])) < 0.7 for g in groups)
        ):
            return []
    chosen = groups[int(np.argmax(scores))]
    result = [dict(w, end=min(end, w["end"]), recovered="context") for w in chosen]
    # A reply immediately repeats the end of the preceding line. Preserve
    # it in the backing part, as in the main recognizer.
    for n in range(min(4, len(result), len(before)), 1, -1):
        if (
            keys[:n] == list(map(key, before[-n:]))
            and 1 < result[0]["start"] - before[-n]["start"] < 3
            and not any(w.get("backing") for w in before[-n:])
        ):
            for w in result[:n]:
                w["backing"] = True
            break
    return result


def contextual_retry(model, x, start, stop, words, last_gap):
    """Recheck a rejected short segment with its neighbors and two vocal speeds."""
    if start < 1 or not words:
        return []
    # Leave room for context in Whisper's 30-second input at both speeds.
    left = max(0, start - 3.25)
    right = min(len(x) / 16000, stop + 4.35)
    clip = x[round(left * 16000) : round(right * 16000)]
    if len(clip) < 16000 or right - left > 24:
        return []
    limit = stop
    if last_gap and not any(w["start"] >= start for w in words):
        # Follow a fading voice only while it is audible. Ignore near silence
        # or unrelated late sounds beyond a continuous half-second pause.
        tail = x[round(stop * 16000) : round(right * 16000)]
        if len(tail) >= 8000:
            frames = tail[: len(tail) // 800 * 800].reshape(-1, 800)
            active = np.sqrt((frames**2).mean(1)) > 0.005
            quiet = np.flatnonzero(np.convolve(active, np.ones(10), mode="valid") == 0)
            extent = int(quiet[0]) if len(quiet) else len(active)
            limit = min(right, stop + extent * 0.05)
    power = ndimage.uniform_filter1d(clip**2, 14000)
    gain = 1 / (0.005 + np.sqrt(np.maximum(0, power)))
    leveled = clip * np.minimum(8, 0.135 * gain)
    decodes = [
        decode_clip(
            model, signal.resample_poly(src, 100, speed), speed / 100, left, left, right
        )
        for src, speed in ((leveled, 90), (clip, 82))
    ]
    return agreed_gap(decodes, words, start, limit)


def retry(path, app, holes, tell, words=()):
    import whisper
    import second_pass
    import model_store

    model_path = app / "models/large-v3-turbo.pt"
    if not model_store.ready(app, "turbo"):
        return []
    x = whisper.load_audio(str(path))
    import whisper_local

    model = whisper_local.load(model_path)
    extra = []
    for i, (a, b) in enumerate(holes):
        tell(17, f"Listening for missing lines  ·  {i + 1} of {len(holes)}")
        for l in range(a, b, 1600):
            r = min(l + 1600, b)
            left = max(0, l / 100 - 0.22)
            clip = x[round(left * 16000) : round((r / 100 + 0.2) * 16000)]
            raw = decode_clip(model, clip, 1, left, l / 100, r / 100)
            batch = [
                dict(w, end=min(r / 100, w["end"]), recovered="retry")
                for w in raw
                if l / 100 <= w["start"] < r / 100 - 0.05
                and w["end"] - w["start"] < 2.8
            ]
            if (
                len(batch) < 2
                or np.mean([w["confidence"] for w in batch]) < 0.46
                or len(set(map(second_pass.key, batch))) < max(2, len(batch) * 0.22)
            ):
                if l != a or r != b:
                    continue
                batch = contextual_retry(
                    model, x, l / 100, r / 100, words, i == len(holes) - 1
                )
            extra += batch
    return extra


def choruses(e, s):
    """Find three or more independent, closely synchronized vocal repeats."""
    runs = [
        (a, b, d)
        for a, b, d, f in matches(e, s, [(0, len(e))])
        if b - a > 620 and d > b - a and f > 1.17
    ]
    seen = []
    for a, b, d in runs:
        l, r = a - d, b - d
        if any(lo - 75 <= l <= hi for lo, hi in seen):
            continue
        offsets = sorted(
            {
                0,
                *[
                    dd
                    for aa, bb, dd in runs
                    if abs(aa - dd - l) <= 115 and abs(bb - dd - r) <= 185
                ],
            }
        )
        if len(offsets) < 3 or min(np.diff(offsets)) < r - l + 100:
            continue
        seen.extend((l + off, r + off) for off in offsets)
        yield l - 20, r - 18, offsets


def consensus(words, e, s):
    """Check uncertain phrases across a repeated chorus. Don't count a copy as a vote."""
    from difflib import SequenceMatcher
    from second_pass import key

    if not any(w.get("recovered") == "repeat" for w in words):
        return words, 0

    def confidence(group):
        return sum(w.get("confidence", 0.5) for w in group) / max(1, len(group))

    def keys(group):
        return tuple(map(key, group))

    def shift(w, dt):
        return dict(w, start=round(w["start"] + dt, 3), end=round(w["end"] + dt, 3))

    # A sequence independently recognized elsewhere at high confidence
    # should survive disagreement with a single decoder, even in a loud mix.
    supported = set()
    for i in range(len(words)):
        for size in range(2, 7):
            block = words[i : i + size]
            if (
                len(block) != size
                or any(w.get("recovered") for w in block)
                or confidence(block) < 0.86
            ):
                continue
            if block[-1]["start"] - block[0]["start"] < size * 0.8:
                supported.add(keys(block))

    new_words = []
    replaced = set()
    for l, r, offsets in choruses(e, s):
        takes = []
        for d in offsets:
            group = [
                dict(shift(w, -d / 100), index=i)
                for i, w in enumerate(words)
                if l + d <= round(w["start"] * 100) < r + d
            ]
            takes.append(group)
        if min(map(len, takes)) < 7 or not any(
            w.get("recovered") for take in takes for w in take
        ):
            continue
        base = max(takes, key=confidence)
        if confidence(base) < 0.7:
            continue
        for d, take in zip(offsets, takes):
            if take is base:
                continue
            align = SequenceMatcher(None, keys(take), keys(base), autojunk=False)
            if align.ratio() < 0.45:
                continue
            for op, a, b, c, k in align.get_opcodes():
                if op != "replace" or max(b - a, k - c) > 10:
                    continue
                prev = take[a:b]
                new = base[c:k]
                if keys(prev) in supported or confidence(new) < max(
                    0.62, confidence(prev) + 0.13
                ):
                    continue
                if (
                    max(
                        abs(prev[0]["start"] - new[0]["start"]),
                        abs(prev[-1]["end"] - new[-1]["end"]),
                    )
                    > 0.72
                ):
                    continue
                if any(w.get("backing") for w in prev + new):
                    continue
                if (a and take[a - 1]["start"] >= new[0]["start"]) or (
                    b < len(take) and take[b]["start"] <= new[-1]["start"]
                ):
                    continue
                if not any(
                    w.get("recovered") or w.get("confidence", 0.5) < 0.55 for w in prev
                ):
                    continue
                replaced.update(w["index"] for w in prev)
                for w in new:
                    item = shift(w, d / 100)
                    del item["index"]
                    item.update(
                        recovered="consensus",
                        confidence=min(0.7, item.get("confidence", 0.5)),
                    )
                    new_words.append(item)
    ordered = sorted(
        [w for i, w in enumerate(words) if i not in replaced] + new_words,
        key=lambda w: w["start"],
    )
    return ordered, len(new_words)


def classify(words, e, probs=None):
    """Separate likely sustained sounds from untranscribed words.

    Blank CTC frames and long vowels are normal in singing. Only defer a
    repeat listen if there is an adjacent lyric and no new consonant attack.
    Keep the estimated intervals available for review either way.
    """
    import align_words

    missing, held = [], []
    for a, b in gaps(words, e):
        if (
            probs is not None
            and len(probs)
            and any(
                0 <= a / 100 - min(w["end"], w["start"] + 2.6) <= 0.36 for w in words
            )
        ):
            # Exclude anticipation of the following word near an ASR boundary.
            tail = 40 if any(0 <= w["start"] - b / 100 < 0.4 for w in words) else 0
            region = probs[a // 2 : (b - tail) // 2]
            if len(region) > 30:
                pred = region.argmax(1)
                consonants = [
                    i
                    for i in np.unique(pred)
                    if align_words.LABELS[i] not in "-|AEIOUY'"
                ]
                if not consonants:
                    held.append([a / 100, b / 100])
                    continue
        missing.append((a, b))
    return missing, held


def recover(
    words, path, app, tell, warnings, double_check=True, probs=None, backend="auto"
):
    tell(17, "Checking missed lines against repeated vocals")
    import lyric_fusion

    # Saved words from earlier versions can still contain both.
    clean = lyric_fusion.drop_captions(unprompt(words), probs)
    stats = dict(
        removed_prompt_words=len(words) - len(clean), repeat_words=0, retry_words=0
    )
    try:
        e, s = features(path)
        added = repeat(clean, e, s)
        clean, moved = merge_repeats(clean, added)
        stats["repeat_words"] = len(added) - moved
        if moved:
            stats["retimed_words"] = moved
        gaps_to_review, held = classify(clean, e, probs)
        holes = [(a, b) for a, b in gaps_to_review if b - a >= 255]
        if double_check and holes:
            sys.path.insert(0, str(app / "song-libs"))
            try:
                more = lyric_fusion.drop_captions(
                    retry(path, app, holes, tell, clean), probs
                )
                clean = sorted(clean + more, key=lambda w: w["start"])
                stats["retry_words"] = len(more)
            except Exception as exc:
                warnings.append("Skipped the extra lyric pass. " + str(exc))
            finally:
                sys.path.pop(0)
        if double_check and added:
            clean, revised = consensus(clean, e, s)
            stats["consensus_words"] = revised
        if double_check and clean:
            import refrains
            clean, timed, trimmed = refrains.retime(clean, e, s)
            if trimmed:
                stats["duplicate_words"] = trimmed
            try:
                clean, revised = refrains.reduce_errors(clean, choruses(e, s), app, path, tell)
                if revised:
                    stats["refrain_words"] = revised
            except Exception as exc:
                warnings.append("Skipped the comparison of repeated lines. " + str(exc))
            clean, shifted = refrains.squeezed(clean, probs, e)
            if timed or shifted:
                stats["retimed_words"] = stats.get("retimed_words", 0) + timed + shifted
            # Words that already came from this reader may have used a cleaner
            # voice. Do not compare them with a reading of the standard track.
            fused = any(w.get("reader") for w in clean)
            if len(clean) >= 6 and probs is not None and len(probs) and not fused:
                try:
                    import word_listen, word_verify
                    if word_listen.available(app):
                        tell(17, "Comparing a second local transcript")
                        parts = word_listen.check(
                            path, app, lambda message: tell(17, message), backend
                        )
                        clean, revised = word_verify.repair(clean, parts, probs, e)
                        stats["second_reader_words"] = revised
                        stats["second_reader_ranges"] = [
                            [w["start"], w["end"]] for w in clean
                            if w.get("recovered") == "second_reader"
                        ]
                except Exception as exc:
                    warnings.append("Skipped the optional lyric cross-check. " + str(exc))
        gaps_to_review, held = classify(clean, e, probs)
        stats["review_ranges"] = [[a / 100, b / 100] for a, b in gaps_to_review]
        if held:
            stats["sustained_ranges"] = held
        guessed = []
        for w in clean:
            if "recovered" not in w or w.get("recovered") == "second_reader":
                continue
            if guessed and w["start"] <= guessed[-1][1] + 0.8:
                guessed[-1][1] = max(guessed[-1][1], w["end"])
            else:
                guessed.append([w["start"], w["end"]])
        if guessed:
            stats["estimated_ranges"] = guessed
    except Exception as exc:
        warnings.append("Could not check every lyric gap. " + str(exc))
    return clean, stats
