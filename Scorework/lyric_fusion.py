"""Build one timed lyric draft from the installed English readers.

Whisper supplies word times but invents captions over quiet singing and can
loop on a chorus. The optional Qwen3 reader hears the words better and has no
word times. Use its text where it is installed, and place each word with the
letter aligner, steered by the Whisper words that both readers agree on.
"""

from difflib import SequenceMatcher
import re
import tempfile
import numpy as np

import align_words

RATE = 50  # letter frames per second
FAR = -1.0e9
# Same per-letter allowance for the blank prior as word_verify.likelihood.
LETTER = 2.1
# Video captions Whisper learned to produce for music or near silence.
CAPTIONS = tuple(
    tuple(line.split())
    for line in (
        "thank you so much for watching",
        "thank you for watching",
        "thanks for watching",
        "please subscribe to my channel",
        "please subscribe",
        "like and subscribe",
        "dont forget to subscribe",
        "see you in the next video",
        "subtitles by the amaraorg community",
    )
)


def key(word):
    return re.sub("[^a-z]", "", word.lower())


def letters(words):
    return [re.sub("[^A-Z]", "", w.upper()) for w in words]


def path(probs, words, bias=None):
    """Best CTC path through the words. Return the score and letter frames."""
    parts = letters(words)
    text = "|".join(parts)
    if not text or not all(parts) or len(text) > len(probs):
        return None, []
    symbols = np.zeros(2 * len(text) + 1, dtype=int)
    symbols[1::2] = [align_words.LABELS.index(c) for c in text]
    skip = (symbols[2:] != symbols[:-2]) & (symbols[2:] != 0)
    state = np.full(len(symbols), FAR)
    state[0] = 0
    back = np.zeros((len(probs), len(symbols)), dtype=np.int8)
    for t in range(len(probs)):
        best = state.copy()
        came = back[t]
        better = state[:-1] > best[1:]
        best[1:][better] = state[:-1][better]
        came[1:][better] = 1
        better = skip & (state[:-2] > best[2:])
        best[2:][better] = state[:-2][better]
        came[2:][better] = 2
        state = best + probs[t, symbols]
        if bias is not None:
            state[1::2] += bias[t]
    pos = len(symbols) - 2 + int(state[-1] > state[-2])
    score = float(state[pos])
    if score < FAR / 2:
        return None, []
    first = np.zeros(len(text), dtype=int)
    last = np.full(len(text), -1)
    for t in range(len(probs) - 1, -1, -1):
        if pos % 2:
            j = pos // 2
            first[j] = t
            if last[j] < 0:
                last[j] = t
        pos -= back[t, pos]
    frames = []
    at = 0
    for part in parts:
        frames.append((first[at : at + len(part)], last[at : at + len(part)]))
        at += len(part) + 1
    return score, frames


def support(probs, words):
    """Acoustic score of a transcript, comparable between texts for one clip."""
    parts = [p for p in letters(words) if p]
    if not parts:
        return float(probs[:, 0].sum())
    score, _ = path(probs, parts)
    return FAR if score is None else score + LETTER * len("|".join(parts))


def steer(words, anchors, count, start):
    """Keep a word that both readers heard near the time Whisper gave it."""
    t = start + np.arange(count) / RATE
    rows = []
    for i, part in enumerate(letters(words)):
        if i:
            rows.append(np.zeros(count))
        cost = np.zeros(count)
        if i in anchors:
            a, b = anchors[i]
            cost = -np.minimum(6, 8 * np.maximum(0, np.maximum(a - 0.35 - t, t - b - 0.35)))
        rows.extend([cost] * len(part))
    return np.stack(rows, axis=1)


def place(tokens, reference, probs, start, end, env=None):
    """Time free-running text against letters and the agreed Whisper words."""
    a = max(0, round(start * RATE))
    clip = probs[a : round(end * RATE)]
    blocks = SequenceMatcher(
        None, [key(w) for w in tokens], [key(w["word"]) for w in reference], autojunk=False
    ).get_matching_blocks()
    agreed = {}
    for i, j, n in blocks:
        for k in range(n):
            # A single short word can match any line of a chorus.
            if n > 1 or len(key(tokens[i + k])) > 4:
                agreed[i + k] = reference[j + k]
    anchors = {i: (w["start"], w["end"]) for i, w in agreed.items()}
    if not len(clip):
        return None
    _, frames = path(clip, tokens, steer(tokens, anchors, len(clip), a / RATE))
    if not frames:
        return None
    result = []
    for i, (token, (first, last)) in enumerate(zip(tokens, frames)):
        onset = max(start, (a + first[0]) / RATE - 0.035)
        heard = np.mean(
            [clip[f, align_words.LABELS.index(c)] for f, c in zip(first, letters([token])[0])]
        )
        if i in agreed:
            confidence = 0.5 + 0.5 * agreed[i].get("confidence", 0.5)
        else:
            confidence = 0.3 + 0.4 * float(np.exp(heard / 3))
        result.append(
            dict(
                word=token,
                start=round(float(onset), 3),
                end=round(float(max(onset + 0.06, (a + last[-1] + 1) / RATE)), 3),
                confidence=round(float(confidence), 3),
                reader="qwen3",
            )
        )
    return result


def sustain(words, env):
    """Extend held vowels to the next word while the voice is still sounding."""
    if env is None or not len(env):
        return words
    floor = max(0.003, np.percentile(env, 99.5) * 0.09)
    out = []
    for i, w in enumerate(words):
        limit = min(
            w["start"] + 2.6, words[i + 1]["start"] if i + 1 < len(words) else len(env) / 100
        )
        stop = round(100 * w["end"])
        while stop < limit * 100 and stop < len(env) and env[stop : stop + 8].max() > floor:
            stop += 1
        out.append(dict(w, end=round(max(w["end"], min(limit, stop / 100)), 3)))
    return out


def echoes(words, reference, probs):
    """Add responses that only Whisper heard, in a gap with letters to match."""
    out = list(words)
    groups = []
    prev = None
    for w in reference:
        if not key(w["word"]) or any(
            v["start"] < w["end"] and v["end"] > w["start"] for v in words
        ):
            prev = None
            continue
        if (
            prev is None
            or w["start"] - prev["end"] > 0.6
            or prev["word"].endswith((".", "?", "!"))
            or len(groups[-1]) >= 8
        ):
            groups.append([])
        groups[-1].append(w)
        prev = w
    for group in groups:
        if len(group) < 2 or np.mean([w["confidence"] for w in group]) < 0.55:
            continue
        a, b = group[0]["start"], group[-1]["end"]
        # Rapid lines leave slivers between words. A response has its own room.
        left = max([w["end"] for w in words if w["start"] <= a], default=0)
        right = min([w["start"] for w in words if w["start"] > a], default=np.inf)
        if b - a < 0.5 or right - left < 1.2:
            continue
        clip = probs[max(0, round(a * RATE) - 8) : round(b * RATE) + 8]
        if not len(clip) or support(clip, [w["word"] for w in group]) <= support(clip, []):
            continue
        before = [w for w in words if w["start"] < a][-len(group) :]
        answer = [key(w["word"]) for w in before] == [key(w["word"]) for w in group]
        out.extend(dict(w, backing=True) if answer else dict(w) for w in group)
    return sorted(out, key=lambda w: w["start"])


def looping(tokens):
    """A reader stuck on one phrase. Choruses repeat with more variety."""
    keys = [key(t) for t in tokens]
    return len(keys) >= 24 and len(set(keys)) < 0.12 * len(keys)


def combine(reference, sections, probs, env=None):
    """Choose the better supported transcript for each stretch of singing."""
    result = []
    covered = []
    used = 0
    for i, part in enumerate(sections):
        start, end = part["start"], part["end"]
        # The reader overlaps breaths for context. Give each instant to only
        # one section when matching and retaining the timed Whisper words.
        if i and sections[i - 1]["end"] > start:
            start = (sections[i - 1]["end"] + start) / 2
        if i + 1 < len(sections) and sections[i + 1]["start"] < end:
            end = (end + sections[i + 1]["start"]) / 2
        tokens = [t for t in part["text"].replace("—", " ").split() if key(t)]
        local = [w for w in reference if start <= 0.5 * (w["start"] + w["end"]) < end]
        clip = probs[round(start * RATE) : round(end * RATE)]
        timed = None
        if tokens and len(clip) and not looping(tokens):
            timed = place(tokens, local, probs, start, end)
        if timed:
            count = len(timed)
            timed = echoes(timed, local, probs)
            # Only a reader that lost its place falls clearly behind. The letter
            # model cannot tell which of two similar wordings makes sense, so
            # near ties keep the reader's text.
            ours, theirs = ([w["word"] for w in group] for group in (timed, local))
            size = max(sum(len(key(w)) for w in group) for group in (ours, theirs))
            if support(clip, theirs) - support(clip, ours) > 0.5 * size:
                timed = None
        if timed:
            result.extend(timed)
            used += count
        else:
            result.extend(local)
        covered.append((start, end))
    for w in reference:
        mid = 0.5 * (w["start"] + w["end"])
        if not any(a <= mid < b for a, b in covered):
            result.append(w)
    return sustain(sorted(result, key=lambda w: w["start"]), env), used


def drop_captions(words, probs=None):
    """Remove stock video captions unless the letters clearly support them."""
    keys = [key(w["word"]) for w in words]
    out = []
    i = 0
    while i < len(words):
        size = next(
            (len(c) for c in CAPTIONS if tuple(keys[i : i + len(c)]) == c), 0
        )
        if size and probs is not None and len(probs):
            group = words[i : i + size]
            a, b = group[0]["start"], group[-1]["end"]
            clip = probs[max(0, round(a * RATE) - 8) : round(b * RATE) + 8]
            text = [w["word"] for w in group]
            if b - a < 4 and len(clip) and support(clip, text) > support(clip, []) + 4 * size:
                size = 0
        if size:
            i += size
        else:
            out.append(words[i])
            i += 1
    return out


def envelope(x, rate=16000):
    """Vocal level every 10 ms."""
    step = rate // 100
    return np.sqrt((x[: len(x) // step * step].reshape(-1, step) ** 2).mean(1))


def transcribe(voice, source, app, double_check, tell, warnings, backend="auto", *, clean_vocals=True):
    """Return timed words for a song. tell() takes a 0 to 1 fraction and text.

    With the optional GPU separator, read a cleaner voice made from the source
    recording. The project keeps its own vocal track either way.
    """
    import gpu_audio

    with tempfile.TemporaryDirectory(prefix="scorework-voice-") as folder:
        gpu = (gpu_audio.separator(app, source, backend, warnings)
               if clean_vocals and backend != "cpu" else None)
        if gpu:
            tell(0, f"Isolating a cleaner voice on {gpu['name']}")
            try:
                voice = gpu_audio.lyric_voice(voice, source, app, gpu, folder)
            except (RuntimeError, OSError) as exc:
                warnings.append("Read the lyrics from the standard vocal track. " + str(exc))
        return read(voice, source, app, double_check, tell, warnings, backend)


def read(voice, source, app, double_check, tell, warnings, backend):
    import lyrics
    import whisper
    import word_listen

    turbo = app / "models/large-v3-turbo.pt"
    primary = turbo if double_check and turbo.is_file() else app / "models/medium.en.pt"
    reader = double_check and word_listen.available(app)
    share = 0.4 if reader else 0.35 if double_check and turbo.is_file() else 0.95

    def progress(i, n):
        tell(share * i / n, f"Whisper  ·  English vocals {i + 1} of {n}")

    failed_turbo = False
    try:
        data, spans = lyrics.recognize(voice, primary, progress)
    except Exception as exc:
        if primary != turbo:
            raise
        failed_turbo = True
        warnings.append("Whisper Turbo failed. Using the standard lyric model. " + str(exc))
    if failed_turbo:
        data, spans = lyrics.recognize(voice, app / "models/medium.en.pt", progress)
    if not spans:
        return []
    words = lyrics.clean(data, spans)
    probs = None
    try:
        tell(share, "Listening for letters in the isolated voice")
        probs = align_words.emissions(voice, app / "models/performance/align.pth")
    except Exception as exc:
        warnings.append("Skipped the letter check of the lyrics. " + str(exc))
    words = drop_captions(words, probs)
    if reader and probs is not None:
        try:
            tell(share + 0.05, "Qwen3  ·  Reading the isolated voice")
            parts = word_listen.check(
                voice, app, lambda text: tell(share + 0.1, text), backend
            )
            x = whisper.load_audio(str(voice))
            combined, used = combine(words, parts, probs, envelope(x))
            if used:
                # The second reader can also contribute a caption.
                filtered = drop_captions(combined, probs)
                if any(w.get("reader") for w in filtered):
                    return filtered
        except Exception as exc:
            warnings.append("Skipped the Qwen3 lyric reader. " + str(exc))
    if words and double_check and not failed_turbo:
        try:
            import second_pass

            resume = min(1.0, share + (0.1 if reader else 0.05))
            words = second_pass.check(
                words,
                voice,
                spans,
                app,
                source,
                lambda i, n: tell(
                    resume + (1 - resume) * i / n,
                    f"Checking English lyrics  ·  {i + 1} of {n}",
                ),
            )
            words = drop_captions(words, probs)
        except Exception as exc:
            warnings.append("Using first-pass lyrics. " + str(exc))
    return words
