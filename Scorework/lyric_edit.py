"""Non-destructive lyric punch-ins. Only edited lines are synthesized."""

import copy, json, tempfile, re
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy import signal
import diction, stem_audio, vocal_cues, singing, lyric_rhythm
from singing import RATE, HOP


def changed_lines(before, after, phrases, dictionary):
    original = vocal_cues.lines(before)
    revised = vocal_cues.lines(after)
    if len(original) != len(revised) or any(
        (a, c) != (d, f) for (a, b, c), (d, e, f) in zip(original, revised)
    ):
        raise ValueError(
            "Keep the timestamps and response markers from Latest take. Use Save lyrics and Generate music for structural changes."
        )
    edits = []
    for (start, line, back), (_, new, _) in zip(original, revised):
        if line == new:
            continue
        if back:
            raise ValueError(
                "Edit lead lines only here. Use Save lyrics and Generate music to change backing responses."
            )
        phrase = next(
            (
                q
                for q in phrases
                if abs(q["start"] - start) < 0.012 and not q.get("response")
            ),
            None,
        )
        if not phrase:
            raise ValueError(
                "No matching lead melody. Load Latest take and change only the words."
            )
        tokens = [w for w in new.split() if re.search("[a-zA-Z]", lyric_rhythm.spoken(w))]
        units = phrase["units"]
        n = sum(t for w, t in units)
        if not tokens or n < 7 * len(tokens):
            raise ValueError(
                "Keep at least one English word and allow more space for each word."
            )
        sizes = [
            max(1, sum(p in singing.VOWELS for p in singing.phones(w, dictionary)))
            for w in tokens
        ]
        durations = lyric_rhythm.word_frames(units, tokens, sizes, n)
        q = copy.deepcopy(phrase)
        q["units"] = [[w, int(d)] for w, d in zip(tokens, durations)]
        edits.append(q)
    if not edits:
        raise ValueError("Change the words of a lead line first.")
    return edits


def edit_mask(pos, units, prior):
    """Fade only at the two ends of each run of changed words.

    Two short adjacent words can otherwise briefly bring the old lyric back
    in the middle of a consonant. Match by time so an insertion does not
    disturb later words whose index in the line has changed.
    """
    unchanged = set()
    onset = 0
    for word, frames in prior:
        unchanged.add((onset, word, frames))
        onset += frames
    onset = 0
    left = None
    mask = np.zeros_like(pos)
    for i, (word, frames) in enumerate(units):
        if (onset, word, frames) not in unchanged:
            if left is None:
                lead = min(0.09, 0.30 * units[i - 1][1] * HOP / RATE) if i else 0.09
                left = onset * HOP / RATE - lead
        elif left is not None:
            right = onset * HOP / RATE - 0.028
            mask = np.maximum(mask, np.minimum(pos - left, right - pos) / 0.058 + 0.5)
            left = None
        onset += frames
    if left is not None:
        right = onset * HOP / RATE + 0.16
        mask = np.maximum(mask, np.minimum(pos - left, right - pos) / 0.058 + 0.5)
    return np.minimum(mask, 1)


def replace(x, band, voice, phrase, y, prior=None):
    # Keep one continuous recording bed. A sum of normalized Demucs stems
    # can have a different level and stereo image from the original master.
    import word_flow, word_mix
    start = round(phrase["start"] * RATE)
    length = sum(t for w, t in phrase["units"]) * HOP
    pre = min(start, round(0.09 * RATE))
    a = start - pre
    b = min(len(x), start + length + round(0.16 * RATE))
    dry = y[15 * HOP - pre : 15 * HOP - pre + b - a].copy()
    dry = np.pad(dry, (0, b - a - len(dry)))
    pos = (np.arange(len(dry)) - pre) / RATE
    dry *= np.interp(pos, phrase["times"], phrase["dynamics"])
    dry = signal.sosfilt(signal.butter(2, 90, "highpass", fs=RATE, output="sos"), dry)
    rms = lambda s: np.sqrt(np.mean(s**2))
    dry *= np.clip(0.95 * rms(voice[a:b]) / max(1e-5, rms(dry)), 0.08, 3.0)
    wet = np.repeat(dry[:, None], 2, axis=1)
    for lag, gain in ((0.035, 0.10), (0.068, 0.095), (0.142, 0.075), (0.231, 0.05)):
        for ch in range(2):
            shift = round((lag + 0.009 * ch) * RATE)
            wet[shift:, ch] += dry[:-shift] * gain
    fade = np.minimum(
        np.clip((pos + 0.09) / 0.085, 0, 1),
        np.clip((length / RATE + 0.16 - pos) / 0.145, 0, 1),
    )
    if prior:
        fade = np.minimum(fade, edit_mask(pos, phrase["units"], prior["units"]))
    fade = 0.5 - 0.5 * np.cos(fade * np.pi)
    active = np.flatnonzero(fade > 0)
    if not len(active):
        raise ValueError("No replacement audio. Check the word timing.")
    bed = band[a:b]
    original = x[a:b] - bed
    vocals = original + (wet - original) * fade[:, None]
    vocals = word_flow.fill(original, vocals, fade, bed)
    vocals = word_mix.limit(bed, vocals, original, 1., fade, ceiling=.962)
    # Alter only the new vocal when an unusually hot recording leaves
    # insufficient headroom. Do not normalize the song at the cut.
    change = vocals[active] - original[active]
    current = x[a:b][active]
    x[a:b][active] = current + np.clip(change, -.999999-current, .999999-current)
    groups = np.split(active, np.flatnonzero(np.diff(active) > 1) + 1)
    return [[int(a + g[0]), int(a + g[-1] + 1)] for g in groups]


def render(opts, engine):
    root = Path(opts["session"])
    latest = stem_audio.generated(root)
    if not latest or not stem_audio.complete(root):
        raise ValueError("Generate a performance with saved stems first.")
    assets = engine.APP / "models/performance"
    engine.tell(3, "Reading the latest lead melody")
    phrases = json.loads((latest / "Arrangement.json").read_text())["phrases"]
    if opts.get("singer") == "word_studio":
        import word_mix

        return word_mix.render(opts, engine, root, latest, assets, phrases)
    lyrics = opts["new_text"]
    edits = changed_lines(
        (latest / "Lyrics.lrc").read_text(encoding="utf-8-sig"),
        lyrics,
        phrases,
        singing.dictionary(assets / "cmudict.dict"),
    )
    voice_path = root / "vocals.flac"
    mode = opts.get("singer", "reference")
    anchor = json.loads((latest / "Performance.json").read_text()).get(
        "reference_phrase"
    )
    singer = diction.build(mode, assets, voice_path, root, phrases, anchor)
    diction.prepare_profile(singer, engine.tell, 5)
    description = diction.describe(mode, singer)
    paths = stem_audio.files(root)
    if stem_audio.format_of(paths) != RATE:
        raise ValueError("This edit needs 44.1 kHz stems.")
    with tempfile.TemporaryDirectory(dir=root, prefix=".edit-") as tmp:
        tmp = Path(tmp)
        # Match the 16-bit decoder used by A in the mixer.
        engine.call(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-nostdin",
                "-protocol_whitelist",
                "file",
                "-i",
                opts["source"],
                "-map",
                "0:a:0",
                "-ac",
                "2",
                "-ar",
                str(RATE),
                "-sample_fmt",
                "s16",
                tmp / "source.flac",
            ]
        )
        x = sf.read(tmp / "source.flac", dtype="float32")[0]
        voice = sf.read(voice_path, dtype="float32")[0]
        if len(x) != len(voice):
            raise ValueError("Restore the original synchronized recording first.")
        band = x - voice
        import voice_profile

        profile = (
            voice_profile.fit(phrases, voice, singer, {q["start"] for q in edits})
            if mode == "reference"
            else {}
        )
        ranges = []
        for i, q in enumerate(edits):
            engine.tell(
                10 + int(80 * i / len(edits)),
                f"Editing lead  ·  Line {i + 1} of {len(edits)}",
            )
            prior = (
                next((v for v in phrases if v["start"] == q["start"]), None)
                if opts.get("words_only", True)
                else None
            )
            ranges.extend(
                replace(
                    x,
                    band,
                    voice,
                    q,
                    voice_profile.correct(singer.sing(q), profile.get("gains")),
                    prior,
                )
            )
        engine.tell(94, "Saving lyric edit with the recorded band")
        sf.write(tmp / "mix.flac", x, RATE, subtype="PCM_24")
        idx = 1
        while (root / f"Lyric edit {idx:03d}").exists() or any(root.glob(f"Lyric edit {idx:03d}.*")):
            idx += 1
        file = root / f"Lyric edit {idx:03d}.flac"
        file.with_suffix(".lrc").write_text(lyrics, encoding="utf-8")
        file.with_suffix(".json").write_text(
            json.dumps(
                dict(
                    base=latest.name,
                    original_recording=True,
                    voice=description["voice"],
                    lead_mode=mode,
                    sample_rate=RATE,
                    changed_samples=ranges,
                    local_tone_profile=profile,
                ),
                indent=2,
            )
        )
        (tmp / "mix.flac").rename(file)
    engine.tell(
        100,
        "Ready",
        result=str(root),
        edit=str(file),
        start=max(0, edits[0]["start"] - 1),
    )
