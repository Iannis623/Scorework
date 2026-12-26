"""Build one timed lyric draft from the installed English readers.

Whisper supplies word times but invents captions over quiet singing and can
loop on a chorus. The optional Qwen3 reader hears the words better and has no
word times. Use its text where it is installed, and place each word with the
letter aligner, steered by the Whisper words that both readers agree on.
"""

from difflib import SequenceMatcher
from pathlib import Path
import re
import tempfile
import numpy as np

import align_words
import lyric_rhythm
import model_store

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
    return re.sub("[^a-z]", "", lyric_rhythm.spoken(word).lower())


def letters(words):
    return [key(w).upper() for w in words]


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
    # Check feasibility before building a frame-by-letter steering matrix,
    # particularly for a corrupt cache entry or a runaway decoder.
    if not tokens or not len(clip) or len("|".join(letters(tokens))) > len(clip):
        return None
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
        stop = min(end, max(onset + 0.06, (a + last[-1] + 1) / RATE))
        if i + 1 < len(tokens):
            stop = min(stop, (a + frames[i + 1][0][0]) / RATE - 0.035)
        result.append(
            dict(
                word=token,
                start=round(float(onset), 3),
                end=round(float(max(onset + 0.001, stop)), 3),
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


def tokens_in(part):
    return [t for t in part["text"].replace("—", " ").split() if key(t)]


def agreement(first, second):
    """Fraction of the longer reading backed by the same words in order."""
    m = SequenceMatcher(None, first, second, autojunk=False)
    return sum(size for _, _, size in m.get_matching_blocks()) / max(len(first), len(second), 1)


def uncertain(reference, sections, probs):
    """Find passages where the readers disagree and letter evidence is weak."""
    for i, part in enumerate(sections):
        a, b = part["start"], part["end"]
        if not 2 <= b - a <= 66:
            continue
        words = [key(t) for t in tokens_in(part)]
        timed = [key(w["word"]) for w in reference if a <= (w["start"] + w["end"]) / 2 < b]
        if not 4 <= len(words) <= 400 or not 3 <= len(timed) <= 400 or looping(words):
            continue
        overlap = agreement(words, timed)
        if overlap >= 0.93:
            continue
        clip = probs[round(a * RATE) : round(b * RATE)]
        score = support(clip, words)
        # A clipped ending can be lost even when the remaining words have
        # clear letters. In the middle, do not second-guess strong evidence.
        lost_end = words[-1] not in timed[-2:] and timed[-1] not in words[-2:]
        weak = score - support(clip, []) < (LETTER + 1.4) * sum(map(len, words))
        if score > FAR / 2 and (weak or lost_end):
            yield i, overlap, timed, words, score


def prefer_retry(candidate, evidence, clip):
    """A second reading must stay on the same passage and retain support."""
    _, overlap, timed, words, score = evidence
    new = [key(t) for t in tokens_in(candidate)]
    if not new or len(new) > 400 or looping(new) or new == words:
        return False
    shared = agreement(words, new)
    if shared < 0.58:
        return False
    better = agreement(new, timed) - overlap
    if len(new) < len(words) - 1 and better < 0.08:
        return False
    gain = support(clip, new) - score
    # For equal agreement require a local improvement in the letters.
    # Do not reward a shorter reading just because it has fewer letters.
    if better <= 0:
        return better == 0 and len(new) >= len(words) and shared >= 0.8 and gain > LETTER
    return gain >= -0.2 * sum(map(len, words))


def local_corrections(original, candidate, evidence, clip):
    """Keep useful words from a retry that lost the rest of the line.

    Replace one or two words, or restore a single missed word between
    unchanged neighbors. Never remove a word or change the ends here.
    """
    _, overlap, timed, words, score = evidence
    tokens = tokens_in(candidate)
    other = [key(t) for t in tokens]
    if (other == words or not 1 <= len(other) <= 150 or len(words) > 150
            or looping(other) or agreement(words, other) < 0.65):
        return original
    output = tokens_in(original)
    checked = 0
    changes = []
    for tag, i, j, a, b in SequenceMatcher(None, words, other, autojunk=False).get_opcodes():
        insert = tag == "insert" and b - a == 1
        if (not insert and (tag != "replace" or j - i != b - a or j - i > 2)
                or not i or not a or j == len(words) or b == len(other)
                or words[i - 1] != other[a - 1] or words[j] != other[b]):
            continue
        if insert and other[a] in (words[i - 1], words[j]):
            continue
        proposal = words[:i] + other[a:b] + words[j:]
        votes = agreement(proposal, timed) - overlap
        if votes < 0:
            continue
        # Bound the extra alignment work on long, fast passages.
        if checked == 6:
            break
        checked += 1
        gain = support(clip, proposal) - score
        count = sum(map(len, other[a:b]))
        if insert:
            # A filler in a gap is an easy guess. Require evidence in the
            # letters even when the timed reader heard it too.
            if gain > max(0.9, 0.3 * count):
                word = tokens[a]
                if output[i - 1].endswith((".", "!", "?")):
                    word = word[:1].upper() + word[1:]
                changes.append((i, j, [word]))
        elif (votes > 0 and gain >= -0.55 * count) or gain > max(LETTER, 0.3 * count):
            changes.append((i, j, tokens[a:b]))
    for i, j, values in reversed(changes):
        output[i:j] = values
    return dict(original, text=" ".join(output)) if changes else original


def keep_ending(original, candidate, clip):
    """Keep a supported final word when an otherwise better retry clips it."""
    old, new = tokens_in(original), tokens_in(candidate)
    if len(old) < 3 or len(new) < 2:
        return candidate["text"]
    last = key(old[-1])
    if (last == key(old[-2]) or list(map(key, old[-3:-1])) != list(map(key, new[-2:]))
            or looping(new)):
        return candidate["text"]
    with_end = new[:-1] + old[-2:]
    gain = support(clip, with_end) - support(clip, new)
    return " ".join(with_end) if gain > max(LETTER, 0.4 * len(last)) else candidate["text"]


def retry_sections(voice, source, app, backend, reference, sections, probs, notify):
    """Recheck difficult singing with some original context, only for ASR.

    Send just the uncertain stretches through one extra model load. Do not
    change the vocal stem, audio for timing, or the standalone transcript.
    """
    import soundfile as sf
    import word_listen

    if not source or not Path(source).is_file() or Path(voice) == Path(source):
        return sections
    choices = sorted(uncertain(reference, sections, probs), key=lambda v: v[1])
    if not choices:
        return sections
    rate = 44100
    requests, windows = [], []
    written = 0

    def read(stream, a, b):
        stream.seek(a)
        return stream.read(b - a, dtype="float32", always_2d=True).mean(1)

    with tempfile.TemporaryDirectory(prefix="scorework-retry-") as folder:
        sample = Path(folder) / "vocals.flac"
        with sf.SoundFile(voice) as vocal, sf.SoundFile(source) as master:
            if (vocal.samplerate != rate or master.samplerate != rate
                    or abs(len(vocal) - len(master)) > 0.08 * rate):
                return sections
            with sf.SoundFile(sample, "w", samplerate=rate, channels=1) as track:
                for evidence in choices[:8]:
                    part = sections[evidence[0]]
                    a, b = (round(part[k] * rate) for k in ("start", "end"))
                    if a < 0 or b > min(len(vocal), len(master)) or written + b - a > 120 * rate:
                        continue
                    track.write(0.78 * read(vocal, a, b) + 0.22 * read(master, a, b))
                    windows.append((written / rate, (written + b - a) / rate))
                    written += b - a
                    requests.append(evidence)
        if not requests:
            return sections
        notify("Listening again to uncertain singing")
        retries = word_listen.check(sample, app, notify, backend, windows=windows)
    revised = list(sections)
    for evidence, take in zip(requests, retries, strict=True):
        i = evidence[0]
        old = sections[i]
        clip = probs[round(old["start"] * RATE) : round(old["end"] * RATE)]
        if prefer_retry(take, evidence, clip):
            revised[i] = dict(old, text=keep_ending(old, take, clip))
        else:
            revised[i] = local_corrections(old, take, evidence, clip)
    return revised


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
        tokens = tokens_in(part)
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
        retry_source = None
        gpu = (gpu_audio.separator(app, source, backend, warnings)
               if clean_vocals and backend != "cpu" else None)
        if gpu:
            tell(0, f"Isolating a cleaner voice on {gpu['name']}")
            try:
                voice = gpu_audio.lyric_voice(voice, source, app, gpu, folder)
                # Reuse the exact PCM mix the separator heard, including
                # recordings that required resampling or FFmpeg decoding.
                retry_source = Path(folder) / "mix.wav"
            except (RuntimeError, OSError) as exc:
                warnings.append("Read the lyrics from the standard vocal track. " + str(exc))
        words = read(voice, source, app, double_check, tell, warnings, backend,
                     retry_source=retry_source)
        return lyric_rhythm.separate_onsets(words)


def read(voice, source, app, double_check, tell, warnings, backend, *, retry_source=None):
    import lyrics
    import whisper
    import word_listen

    turbo = app / "models/large-v3-turbo.pt"
    use_turbo = double_check and model_store.ready(app, "turbo")
    if double_check and not use_turbo and turbo.is_file():
        warnings.append("Skipped damaged Whisper Turbo files. Check the pack in Models.")
    primary = turbo if use_turbo else app / "models/medium.en.pt"
    reader = double_check and word_listen.available(app)
    share = 0.4 if reader else 0.35 if use_turbo else 0.95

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
            if retry_source is not None:
                # This quick second listen compensates for over-separation.
                # Don't load another large CPU model if the GPU is busy.
                try:
                    parts = retry_sections(
                        voice, retry_source, app, "vulkan", words, parts, probs,
                        lambda text: tell(share + 0.14, text),
                    )
                except Exception as exc:
                    warnings.append("Kept the isolated reading for uncertain lyrics. " + str(exc))
            x = whisper.load_audio(str(voice))
            combined, used = combine(words, parts, probs, envelope(x))
            if used:
                # The second reader can also contribute a caption.
                filtered = drop_captions(combined, probs)
                if any(w.get("reader") for w in filtered):
                    return filtered
        except Exception as exc:
            warnings.append("Skipped the Qwen3 lyric reader. " + str(exc))
    if words and use_turbo and not failed_turbo:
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
