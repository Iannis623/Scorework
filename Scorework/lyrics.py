"""Offline lyric recognition, cue grouping and alignment to the ABC vocal line."""

import re
import json
import numpy as np
import lyric_rhythm


def regions(a, rate=16000):
    """Split on quiet gaps, keeping a little context for soft consonants."""
    stride = rate // 20
    if len(a) < stride:
        return []
    rms = np.sqrt(
        np.mean(a[: len(a) // stride * stride].reshape(-1, stride) ** 2, axis=1)
    )
    high = max(0.003, np.percentile(rms, 99.5) * 0.09)
    voiced = np.flatnonzero(rms >= high)
    groups = np.split(voiced, np.flatnonzero(np.diff(voiced) > 9) + 1)
    return [
        (g[0] / 20, (g[-1] + 1) / 20)
        for g in groups
        if len(g) >= 5 and max(rms[g]) >= high * 2
    ]


def valley(a, lo, hi, rate=16000):
    """Find the quietest moment between two times, away from both edges."""
    clip = a[round(lo * rate) : round(hi * rate)]
    power = np.square(clip[: len(clip) // 160 * 160]).reshape(-1, 160).mean(1)
    if len(power) < 60:
        return (lo + hi) / 2
    energy = np.convolve(power, np.hanning(29), mode="same")
    return float(lo + 0.15 + np.argmin(energy[15:-15]) * 0.01)


def chunks(spans, audio=None):
    """Prefer whole vocal phrases to fixed-size cuts through sung words."""
    spans = list(spans)
    while spans:
        left = spans[0][0]
        if spans[0][1] - left > 26:
            # Continuous singing has to be cut somewhere. Take a breath.
            cut = left + 24 if audio is None else valley(audio, left + 16, left + 25)
            spans[0] = (cut, spans[0][1])
            yield left, cut
            continue
        right = spans.pop(0)[1]
        while spans and spans[0][0] - right < 8 and spans[0][1] - left <= 26:
            right = spans.pop(0)[1]
        yield left, right


class _DecodeLoop(Exception):
    """Every remaining candidate is stuck repeating the same tokens."""


class _LoopCheck:
    """Read-only check for the local Whisper decoder, after its normal filters."""

    def __init__(self, start, end):
        self.start, self.end = start, end

    def stuck(self, row):
        # Ignore the two newest tokens, where beam alternatives can still
        # differ. Count only uninterrupted lyrics, never the prompt or a
        # chorus with advances in the timestamp tokens.
        tail = row[-58:-2]
        for i in range(len(tail) - 1, -1, -1):
            if tail[i] >= self.end:
                tail = tail[i + 1:]
                break
        for period in range(1, 8):
            size = max(32, period * 8)
            if len(tail) >= size and tail[-size:-period] == tail[-size + period:]:
                return True
        return False

    def apply(self, logits, tokens):
        count = tokens.shape[-1] - self.start
        if count >= 36 and count % 4 == 0:
            rows = tokens[:, self.start:].tolist()
            if rows and all(self.stuck(row) for row in rows):
                raise _DecodeLoop


class _WhisperReader:
    """Keep the loop check local to timed lyric recognition."""

    def __init__(self, model):
        self.model = model

    def __getattr__(self, key):
        return getattr(self.model, key)

    def __call__(self, *args, **kwargs):
        return self.model(*args, **kwargs)

    def transcribe(self, audio, **kwargs):
        import whisper

        return whisper.transcribe(self, audio, **kwargs)

    def decode(self, mel, options):
        # Whisper's transcribe() calls decode() once per audio window.
        # Build the same task as the pinned whisper.decode, without editing
        # shared model state or changing scores, timing or the beam size.
        from whisper.decoding import DecodingTask

        if mel.ndim != 2:
            return self.model.decode(mel, options)
        task = DecodingTask(self.model, options)
        task.logit_filters.append(_LoopCheck(task.sample_begin, task.tokenizer.eot))
        return task.run(mel.unsqueeze(0))[0]


def decode(model, a, start, end, depth=0):
    """Read one passage without a text prompt.

    A title or an instruction in the prompt can replace the sung words or make
    the decoder repeat it. Reread a looping passage in two shorter phrases.
    """
    left = max(0, start - 0.4)
    try:
        res = model.transcribe(
            a[round(left * 16000) : round((end + 0.35) * 16000)],
            language="en",
            fp16=False,
            beam_size=5,
            condition_on_previous_text=False,
            temperature=0,
            word_timestamps=True,
        )
        segments = res["segments"]
        retry = end - start > 8 and any(s["compression_ratio"] > 2.45 for s in segments)
    except _DecodeLoop:
        # A scream or held vowel can fill all 224 tokens. Splitting once
        # more on a short phrase can still recover words before that vowel.
        segments = []
        retry = end - start > 4
    if depth < 2 and retry:
        third = (end - start) / 3
        cut = valley(a, start + third, end - third)
        return decode(model, a, start, cut, depth + 1) + decode(model, a, cut, end, depth + 1)
    words = []
    for s in segments:
        if s["avg_logprob"] < -1.2 or s["compression_ratio"] > 2.45:
            continue
        for w in s["words"]:
            text = w["word"].strip()
            begin = max(start - 0.12, left + w["start"])
            finish = min(end + 0.2, left + w["end"])
            if (
                not re.search("[a-zA-Z]", lyric_rhythm.spoken(text))
                or begin >= end + 0.04
                or finish < start
            ):
                continue
            words.append(
                dict(
                    word=text,
                    start=round(float(begin), 3),
                    end=round(float(max(finish, begin)), 3),
                    confidence=round(float(w["probability"]), 3),
                )
            )
    return words


def recognize(path, model_path, progress):
    import torch, whisper

    torch.set_num_threads(5)
    a = whisper.load_audio(str(path))
    spans = regions(a)
    batches = list(chunks(spans, a))
    if not batches:
        return [], []
    import whisper_local

    model = _WhisperReader(whisper_local.load(model_path))
    words = []
    for i, (start, end) in enumerate(batches):
        progress(i, len(batches))
        words.extend(decode(model, a, start, end))
    return words, spans


def clean(words, spans):
    """Reject spurious short bursts and move pause-spanning words to the next attack."""
    result = []
    for i, src in enumerate(words):
        w = dict(src)
        start, end = w["start"], w["end"]
        # A clipped consonant can decode into a chain like “T -T -T”.
        # Keep the first letter. Leave vowels, spelled-out names and
        # hyphenated words alone. This only touches model output.
        fragment = re.fullmatch(r"[-‐‑]([bcdfghjklmnpqrstvwxz])[,.!?]?", w["word"], re.I)
        if fragment and i and start - words[i - 1]["end"] <= 0.18:
            previous = words[i - 1]["word"].lstrip("-‐‑").rstrip(",.!?")
            if previous.casefold() == fragment[1].casefold():
                continue
        candidates = [
            (a, b)
            for a, b in spans
            if b + 0.1 >= start and a - 0.2 <= end
            and (
                b - a > 0.55
                or (
                    # Preserve short, emphatic answers but not a guessed
                    # word whose timestamp only grazes a transient.
                    b - a >= 0.25
                    and w.get("confidence", 0) >= 0.78
                    and min(b, end) - max(a, start) >= max(0.1, 0.55 * (end - start))
                )
            )
        ]
        if not candidates:
            continue
        onset = min(candidates, key=lambda ab: abs(ab[0] - start))[0]
        if end - start > 0.75:
            later = [
                a for a, b in candidates if start + 0.4 < a <= end and end - a < 0.6
            ]
            if later:
                onset = later[-1]
        if start < onset or start - onset < 0.15:
            start = onset
        if result:
            start = max(start, result[-1]["start"])
        w.update(
            start=round(float(start), 3), end=round(float(max(end, start + 0.06)), 3)
        )
        result.append(w)
    return result


def group_words(words):
    """Keep sidecars, reference matching and the singer on the same cues."""
    if words and all("lyric_line" in w for w in words):
        from itertools import groupby

        return [list(group) for _, group in groupby(words, key=lambda w: w["lyric_line"])]
    lines = []
    for w in words:
        if lines:
            prev = lines[-1][-1]
            gap = w["start"] - prev["start"]
            cut = (
                w.get("backing", False) != prev.get("backing", False)
                or gap > 1.55
                or w["start"] - prev["end"] > 0.75
                or len(lines[-1]) >= 10
                or prev["word"].endswith((".", "?", "!"))
                or w["start"] - lines[-1][0]["start"] > 5.8
            )
        if not lines or (cut and w["start"] > lines[-1][0]["start"] + 0.12):
            lines.append([])
        lines[-1].append(w)
    return lines


def _retitle(line, body):
    """Keep onset times for replacements. Fit added words inside this cue only."""
    import word_edits

    def correct(previous, word):
        result = dict(previous, word=word)
        if word_edits.clean(previous.get("word", "")) != word_edits.clean(word):
            # Recognition confidence describes the previous word only.
            result.pop("confidence", None)
            result["from_reference"] = True
        return result

    tokens = body.split()
    if not tokens:
        return []
    if len(tokens) == len(line):
        return [correct(w, word) for w, word in zip(line, tokens)]
    # Matching works even on a machine without a singer or its dictionary.
    # Approximate syllables here. The singer refines them against the voice.
    times = [round(w["start"] * 1000) for w in line] + [round(line[-1]["end"] * 1000)]
    weights = [
        max(1, len(re.findall("[aeiouy]+", word_edits.clean(w).rstrip("e"))))
        for w in tokens
    ]
    boundaries, fixed = lyric_rhythm.boundaries(
        [w["word"] for w in line], tokens, times, weights,
        max(1, min(55, (times[-1] - times[0]) // len(tokens))),
    )
    result = []
    for i, token in enumerate(tokens):
        w = correct(line[fixed[i]] if i in fixed else {}, token)
        start, end = (t / 1000 for t in boundaries[i : i + 2])
        if i + 1 < len(tokens) and w.get("end", end) > start:
            end = min(w.get("end", end), end)
        w.update(start=round(start, 3), end=round(end, 3))
        result.append(w)
    return result


def match_words(words, reference, warnings):
    """Apply the same reviewed rules as the editor before engraving or singing."""
    import lyric_reference
    import vocal_cues

    if not words:
        warnings.append("No timed words were recognized for matching the supplied lyrics.")
        return words, None
    try:
        original = vocal_cues.from_words(words)
        plan = lyric_reference.compare(reference, vocal_cues.to_lrc(original))
        summary = plan["summary"]
        if not plan["aligned"] and summary["differences"]:
            warnings.append("Too few matching words. Check the version and repeats in Match lyrics.")
        if not summary["applied"]:
            return words, summary
        corrected = vocal_cues.lines(plan["text"])
        result = []
        for i, (line, (_, body, _)) in enumerate(zip(group_words(words), corrected, strict=True)):
            updated = line if body == original[i][1] else _retitle(line, body)
            result.extend(dict(w, lyric_line=i) for w in updated)
        return result, summary
    except ValueError as exc:
        warnings.append("Kept the recognized words. " + str(exc))
        return words, None


def sidecars(out, words):
    def stamp(t):
        m, s = divmod(round(t * 100), 6000)
        return f"[{m:02}:{s // 100:02}.{s % 100:02}]"

    lines = group_words(words)
    lrc = []
    plain = []
    for i, line in enumerate(lines):
        s = " ".join(w["word"] for w in line)
        if line[0].get("backing"):
            s = "(" + s + ")"
        plain.append(s)
        lrc.append(stamp(line[0]["start"]) + s)
        end = line[-1]["end"]
        if i == len(lines) - 1 or lines[i + 1][0]["start"] - end > 4:
            lrc.append(stamp(end + 1.1))
    (out / "Lyrics.lrc").write_text("\n".join(lrc) + "\n", encoding="utf-8")
    (out / "Lyrics.txt").write_text("\n".join(plain) + "\n", encoding="utf-8")
    (out / "Words.json").write_text(json.dumps(words, indent=2, ensure_ascii=False))


def underlay(abc, words, notes, times):
    """Align the recognizer's imperfect word boundaries to a sequence of sung attacks."""
    from songpulse import at
    import pyphen

    syllables = pyphen.Pyphen(lang="en_US", left=2, right=2)
    starts = at(times, [t for t, p, d in notes])
    if not len(starts):
        return abc, 0
    tokens = []
    for w in words:
        word = re.sub("[^A-Za-z',.?!]", "", w["word"].replace("’", "'"))
        if not word or np.min(abs(starts - w["start"])) > 1.2:
            continue
        parts = (
            syllables.inserted(word.rstrip(",.?!")).split("-")
            if "'" not in word
            else [word]
        )
        if len(parts) > 1:
            parts[-1] += word[len("".join(parts)) :]
        else:
            parts = [word]
        tokens.append((w, parts))
    if not tokens:
        return abc, 0
    # Assign sequential words, allowing melisma, skipped notes, and shared attacks.
    back = []
    cost = np.zeros(len(notes))
    for j, (w, parts) in enumerate(tokens):
        dt = starts - w["start"]
        penalties = (dt / 0.34) ** 2
        if j:
            prev, sy = tokens[j - 1]
            step = np.arange(len(notes))[:, None] - np.arange(len(notes))[None, :]
            mat = cost[None, :] + np.where(
                step < 0,
                np.inf,
                np.where(
                    step == 0,
                    3.8,
                    1.65 * np.maximum(len(sy) - step, 0)
                    + 0.16 * np.maximum(step - len(sy), 0),
                ),
            )
            back.append(mat.argmin(axis=1))
            cost = mat.min(axis=1)
        cost = cost + penalties
    indices = [int(np.argmin(cost))]
    for row in reversed(back):
        indices.append(int(row[indices[-1]]))
    indices.reverse()
    text = ["*"] * len(notes)
    for k, ((w, parts), pos) in enumerate(zip(tokens, indices)):
        end = indices[k + 1] if k + 1 < len(tokens) else len(notes)
        end = min(
            end, int(np.searchsorted(starts, max(w["end"] + 0.45, w["start"] + 0.9)))
        )
        n = max(1, end - pos)
        pieces = parts[: n - 1] + ["".join(parts[n - 1 :])] if len(parts) > n else parts
        for r, part in enumerate(pieces):
            piece = part + ("-" if r + 1 < len(pieces) else "")
            text[pos + r] = (
                piece if text[pos + r] == "*" else text[pos + r] + "~" + piece
            )
        for r in range(pos + len(pieces), end):
            text[r] = "_"
    lines = []
    voice = ""
    carry = False
    pos = 0
    for line in abc.splitlines():
        lines.append(line)
        if line.startswith("V:"):
            voice = line[2:].strip().split()[0]
        if not line or line.startswith("%") or line[1:2] == ":" or voice != "Vocal":
            continue
        row = []
        # ABC notes without a length take the default duration, including
        # short notes adjacent to rests. Skip decorations and inline fields.
        notes_only = re.sub(r'"[^"]*"|![^!]*!|\[[A-Za-z]:[^\]]*\]|%.*', "",line)
        for note in re.findall(r"[=^_]?[a-gA-G][,']*(?:[0-9]+)?(?:/+[0-9]*)?-?", notes_only):
            if carry:
                row.append("_")
            else:
                if pos>=len(text):
                    raise ValueError("Vocal note and syllable counts differ")
                row.append(text[pos])
                pos += 1
            carry = note.endswith("-")
        if row and any(x != "*" for x in row):
            lines.append("w: " + " ".join(row))
    if pos != len(notes):
        raise ValueError("Vocal note and syllable counts differ")
    return "\n".join(lines) + "\n", len(tokens)
