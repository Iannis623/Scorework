"""Offline lyric recognition, cue grouping and alignment to the ABC vocal line."""

import re
import json
import numpy as np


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


def chunks(spans):
    """Prefer whole vocal phrases to fixed-size cuts through sung words."""
    spans = list(spans)
    while spans:
        left = spans[0][0]
        if spans[0][1] - left > 26:
            spans[0] = (left + 24, spans[0][1])
            yield left, left + 24
            continue
        right = spans.pop(0)[1]
        while spans and spans[0][0] - right < 8 and spans[0][1] - left <= 26:
            right = spans.pop(0)[1]
        yield left, right


def recognize(path, model_path, title, progress):
    import torch, whisper

    torch.set_num_threads(5)
    a = whisper.load_audio(str(path))
    spans = regions(a)
    batches = list(chunks(spans))
    if not batches:
        return [], []
    model = whisper.load_model(str(model_path), device="cpu")
    words = []
    for i, (start, end) in enumerate(batches):
        progress(i, len(batches))
        left = max(0, start - 0.4)
        clip = a[round(left * 16000) : round((end + 0.35) * 16000)]
        res = model.transcribe(
            clip,
            language="en",
            fp16=False,
            beam_size=2,
            condition_on_previous_text=False,
            temperature=0,
            word_timestamps=True,
            initial_prompt=title + ". English song lyrics.",
        )
        for s in res["segments"]:
            if s["avg_logprob"] < -1.2 or s["compression_ratio"] > 2.45:
                continue
            for w in s["words"]:
                text = w["word"].strip()
                begin = max(start - 0.12, left + w["start"])
                finish = min(end + 0.2, left + w["end"])
                if (
                    not re.search("[a-zA-Z]", text)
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
    return words, spans


def clean(words, spans):
    """Reject spurious short bursts and move pause-spanning words to the next attack."""
    result = []
    for src in words:
        w = dict(src)
        start, end = w["start"], w["end"]
        candidates = [
            (a, b)
            for a, b in spans
            if b - a > 0.55 and b + 0.1 >= start and a - 0.2 <= end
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


def sidecars(out, words):
    def stamp(t):
        m, s = divmod(round(t * 100), 6000)
        return f"[{m:02}:{s // 100:02}.{s % 100:02}]"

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
    (out / "Lyrics.lrc").write_text("\n".join(lrc) + "\n")
    (out / "Lyrics.txt").write_text("\n".join(plain) + "\n")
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
