"""One private short audition, without publishing an edit."""

import base64
import io
import json
from pathlib import Path
import sys


def samples(
    paths, rendered, cut, *, pad=0.78, details=None, passage=None, compare=False
):
    """Provide the new music and voice on exactly the same sample clock."""
    import word_edits
    import numpy as np
    import soundfile as sf
    from singing import RATE

    edits, cuts = passage or ([rendered], [cut])
    lo, hi = edits[0][0], edits[-1][1]
    a = round(word_edits.audible_span(cuts[0])[0] * RATE)
    b = round(word_edits.audible_span(cuts[-1])[1] * RATE)
    start = max(0, min(lo, a - round(RATE * pad)))
    stop = min(sf.info(paths[0]).frames, max(hi, b + round(RATE * pad)))
    if not start <= lo < hi <= stop or len(paths) < 2 or len(edits) != len(cuts):
        raise ValueError("This cut falls outside the available recording.")
    previous = start
    for left, right, tracks in edits:
        if (
            not previous <= left < right <= stop
            or len(paths) != len(tracks)
            or any(t.shape != (right - left, 2) for t in tracks)
        ):
            raise ValueError(
                "Review the timing of the nearby edits. The cuts must not overlap."
            )
        previous = right
    mix = []
    unchanged = []
    for i, path in enumerate(paths):
        clip, sr = sf.read(
            path, start=start, stop=stop, dtype="float32", always_2d=True
        )
        if sr != RATE or clip.shape != (stop - start, 2):
            raise ValueError("The rehearsal needs synchronized stereo tracks.")
        if details is not None and not mix:
            # Keep the unedited performance on its own level and clock.
            # Never normalize the two halves separately.
            details["before"] = encode(clip)
            details["offset"] = start
            details["bounds"] = [lo - start, hi - start]
        if compare and mix:
            unchanged.append(clip.copy())
        for left, right, tracks in edits:
            clip[left - start : right - start] = tracks[i]
        mix.append(clip)
    voice = sum(mix[1:])
    if not np.isfinite(voice).all() or not np.isfinite(mix[0]).all():
        raise ValueError("This take produced invalid audio.")
    peak = float(np.max(np.abs(voice)))
    if compare and details is not None and unchanged:
        before = sum(unchanged)
        peak = max(peak, float(np.max(np.abs(before))))
        details["before_voice"] = encode(before * min(1.0, 0.97 / max(peak, 1.0e-6)))
    if details is not None:
        details["solo_gain"] = 0.97 / peak if peak > 0.97 else 1.0
    if peak > 0.97:
        voice *= 0.97 / peak
    return mix[0], voice, a - start, b - start


def checked(cut, phrases):
    import word_edits
    import word_samples

    i = cut["phrase"]
    if (
        type(i) is not int
        or not 0 <= i < len(phrases)
        or not 0 <= cut["first"] < cut["last"] <= len(phrases[i]["units"])
    ):
        raise ValueError("Choose a lead word from the selected performance.")
    if not cut.get("pitch_only") and not word_edits.TOKEN.search(cut.get("new", "")):
        raise ValueError("Type a replacement before trying a new take.")
    if cut["end"] - cut["start"] > 30:
        raise ValueError("Use Render lyric edit for passages longer than 30 seconds.")
    word_edits.take_number(cut)
    word_edits.voicing(cut)
    word_edits.guide(cut)
    word_edits.balance(cut)
    word_edits.fine(cut)
    word_samples.assignment(cut)


def references(root, recording, details, length):
    """Decode just this interval, using the same clock for all A/B choices."""
    import numpy as np
    import soundfile as sf
    import subprocess
    from word_clips import RATE

    start = details["offset"]
    isolated, rate = sf.read(
        root / "vocals.flac",
        start=start,
        frames=length,
        dtype="float32",
        always_2d=True,
    )
    if rate == RATE and isolated.shape == (length, 2):
        details["isolated"] = encode(isolated)
    if not recording or not Path(recording).is_file():
        return
    try:
        # Include pre-roll for MP3 bit reservoirs and other codecs that need
        # the previous packets. Discard it before handing the clip to Qt.
        first = max(0, start - RATE)
        skip = start - first
        result = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-protocol_whitelist",
                "file",
                "-ss",
                f"{first / RATE:.10f}",
                "-i",
                str(Path(recording).absolute()),
                "-map",
                "0:a:0",
                "-vn",
                "-t",
                f"{(skip + length + 8) / RATE:.10f}",
                "-ac",
                "2",
                "-ar",
                str(RATE),
                "-f",
                "f32le",
                "-",
            ],
            timeout=25,
            capture_output=True,
            check=True,
        )
        raw = np.frombuffer(result.stdout, dtype="<f4").reshape(-1, 2)[
            skip : skip + length
        ]
        if len(raw) >= length - round(0.030 * RATE) and np.isfinite(raw).all():
            details["recording"] = encode(np.pad(raw, ((0, length - len(raw)), (0, 0))))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def audition(request, engine, *, details=None, use_cache=False):
    import word_clips
    import word_edits
    import stem_audio

    root = Path(request["session"])
    latest = stem_audio.generated(root)
    if not latest or (request.get("base") and request["base"] != latest.name):
        raise ValueError("The selected performance changed. Reopen Edit vocals.")
    phrases = json.loads((latest / "Arrangement.json").read_text())["phrases"]
    cut = dict(request["cut"], reviewed=True)
    checked(cut, phrases)
    passage = [cut]
    focus = 0
    until = request.get("until")
    final = bool(request.get("final"))
    options = dict(
        match_tone=final and bool(request.get("match_tone", True)),
        check_words=final and bool(request.get("check_words", True)),
        _preview_neighbors=request.get("neighbors"),
        _final_preview=final,
    )
    if final and request.get("related"):
        related = request["related"]
        row = request["index"]
        if (
            type(row) is not int
            or not 0 <= row < len(related)
            or related[row] != request["cut"]
            or any(
                type(p.get("phrase")) is not int or not 0 <= p["phrase"] < len(phrases)
                for p in related
            )
        ):
            raise ValueError("Review the other words on this performance again.")
        left, right = (
            word_edits.clip_window(related, row)
            if request.get("nearby")
            else (row, row + 1)
        )
        focus = row - left
        passage = [dict(p, reviewed=True) for p in related[left:right]]
        for p in passage:
            checked(p, phrases)
        if len(passage) > 1:
            neighbors = [
                related[left - 1] if left else None,
                related[right] if right < len(related) else None,
            ]
            options["_preview_neighbors"] = neighbors
            until = neighbors[1]["start"] if neighbors[1] else None
        options.update(_related=related, _index=left)
    # A single word can switch profiles without asking for a new take.
    # A group needs a final check on the whole line with its selected
    # balances already applied. Retain the completed line in that case.
    group = len(passage) > 1
    modes = ["raw" if p.get("pitch_only") else word_edits.balance(p) for p in passage]
    controls = [word_edits.fine(p) for p in passage]

    def unbalanced(item):
        if item is None:
            return None
        return {
            k: v for k, v in item.items() if k not in ("mix_balance", "vocal_controls")
        }

    if group:
        options["_finish_balance"] = True
    else:
        passage = [unbalanced(p) for p in passage]
    for key in ("_related", "_preview_neighbors"):
        if options.get(key):
            options[key] = [unbalanced(p) for p in options[key]]
    store = (
        word_clips.Clips(engine.APP, latest, options, passage, until)
        if use_cache and final
        else None
    )
    cached = store.get() if store else None
    if cached is not None:
        paths, gain, cuts, edits = cached
    else:
        import word_mix

        paths, gain, _, _, cuts, edits = word_mix.perform(
            options,
            engine,
            root,
            latest,
            engine.APP / "models/performance",
            phrases,
            passage,
            until=until,
        )
    if store and cached is None:
        store.save(gain, cuts, edits)
    import word_balance

    cuts = [dict(p) for p in cuts]
    edits = list(edits)
    compare = final and details is not None and bool(request.get("references"))
    switch = (
        compare
        and request.get("balances")
        and len(cuts) == 1
        and not cuts[0].get("pitch_only")
        and cuts[0]["end"] - cuts[0]["start"] <= 8.0
    )
    profiles = {}

    def adjust(cut, audio, values, meta):
        if not values:
            return audio
        import word_fine

        cut["vocal_controls"] = values
        if switch:
            # Reopen controls against the same unmodified performance.
            # This also makes Reset exact when an earlier edit is recalled.
            clean = {}
            m, v, _, _ = samples(paths, audio, cut, pad=1.65, details=clean)
            meta["neutral"] = dict(
                mix=encode(m), voice=encode(v), solo_gain=clean["solo_gain"]
            )
        return word_fine.apply(cut, gain, audio)

    for i, (p, mode) in enumerate(zip(cuts, modes)):
        if group or p.get("pitch_only"):
            continue
        if not switch and mode == "raw" and not controls[i]:
            p["mix_balance"] = mode
            p.pop("smooth_heard", None)
            p.pop("smooth_fit", None)
            continue
        passage_mix = word_balance.Passage(paths, gain, p, edits[i])
        if switch:
            for other in word_edits.BALANCES:
                if other == mode:
                    continue
                audio, stats = passage_mix.make(other)
                item_cut = dict(p)
                word_balance.finish(item_cut, other, stats)
                meta = {}
                audio = adjust(item_cut, audio, controls[i], meta)
                mx, vocal, _, _ = samples(
                    paths, audio, item_cut, pad=1.65, details=meta, compare=True
                )
                profiles[other] = dict(
                    mix=encode(mx),
                    voice=encode(vocal),
                    before_voice=meta["before_voice"],
                    solo_gain=meta["solo_gain"],
                    check=word_clips.checks(item_cut),
                )
                if "neutral" in meta:
                    profiles[other]["neutral"] = meta["neutral"]
        edits[i], stats = passage_mix.make(mode)
        word_balance.finish(p, mode, stats)
        edits[i] = adjust(p, edits[i], controls[i], details)
    if switch:
        details["balances"] = profiles
    if details is not None and final:
        details["band_gain"] = gain
        details["check"] = word_clips.checks(cuts[focus])
        details["cached"] = cached is not None
        details["count"] = len(cuts)
        details["focus"] = focus
        details["intervals"] = [word_edits.audible_span(c) for c in cuts]
    result = samples(
        paths,
        edits[focus],
        cuts[focus],
        pad=1.65 if final else 0.78,
        details=details if final else None,
        passage=(edits, cuts),
        compare=compare,
    )
    if compare:
        references(root, request.get("recording"), details, len(result[0]))

        def item(pick):
            times = [pick["start"], pick["end"], *word_edits.audible_span(pick)]
            return dict(
                limits=[round(t * word_clips.RATE) - details["offset"] for t in times],
                new=pick["new"],
                pitch_only=bool(pick.get("pitch_only")),
                diction=word_edits.diction(pick),
            )

        details["audit_request"] = dict(
            **item(cuts[focus]),
            band_gain=gain,
            solo_gain=details["solo_gain"],
        )
        if len(cuts) > 1:
            details["audit_request"]["changes"] = [item(p) for p in cuts]
            details["audit_request"]["focus"] = focus
            details["clip_words"] = [
                dict(old=p.get("old", ""), new=p["new"], check=word_clips.checks(p))
                for p in cuts
            ]
    return *result, cuts[focus].get("guide_used")


def encode(clip):
    import soundfile as sf
    from singing import RATE

    stream = io.BytesIO()
    sf.write(stream, clip, RATE, format="WAV", subtype="PCM_16")
    return base64.b64encode(stream.getvalue()).decode("ascii")


if __name__ == "__main__":
    import engine  # Apply the same offline worker filter as the full render.

    try:
        details = {}
        mix, voice, start, stop, guide = audition(
            json.load(sys.stdin), engine, details=details, use_cache=True
        )
        engine.tell(
            100,
            "Ready",
            mix=encode(mix),
            voice=encode(voice),
            start=start,
            stop=stop,
            guide=guide,
            **details,
        )
    except Exception as exc:
        engine.tell(
            0, "Couldn't preview this take", error=str(exc) or type(exc).__name__
        )
        sys.exit(1)
