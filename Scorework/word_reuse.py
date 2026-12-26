"""Carry an unchanged performance forward from an explicitly chosen lyric edit."""

import json
import numpy as np
import soundfile as sf
from singing import RATE
import word_edits as we
import word_samples


def key(cut):
    def tokens(field):
        return tuple(we.clean(w) for w in we.TOKEN.findall(cut.get(field, "")))

    return (
        cut["phrase"],
        cut["first"],
        cut["last"],
        tokens("old"),
        tokens("new"),
        # Dropping the final g or choosing exact dictionary sounds can change
        # the pronunciation without changing any of the visible lyric tokens.
        cut.get("pronounce", "").strip().casefold().replace("’", "'"),
        tuple(cut.get("reading_context", ())),
        we.diction(cut),
        cut.get("reference", "auto"),
        we.take_number(cut),
        we.voicing(cut),
        we.delivery(cut),
        cut.get("next_call"),
        we.balance(cut) if "mix_balance" in cut else "raw",
        tuple(we.fine(cut).items()),
        we.guide(cut),
        tuple((word_samples.assignment(cut) or {}).items()),
        round(RATE * cut["start"]),
        round(RATE * cut["end"]),
        tuple(round(RATE * x) for x in cut.get("context", ())),
    )


def retained(root, paths, opts, changes, gain, phrasing=None):
    """Return exact saved samples only if timing, voice options and band agree.

    Never place an old room tail over the next change. Do not copy entire
    vocal files, since this would bring back prior changes the user removed.
    Missing source files or inconsistent metadata just trigger a fresh take.
    """
    name = opts.get("keep_from")
    if not name or not isinstance(name, str) or not we.EDIT.fullmatch(name):
        return {}
    try:
        mix = we.by_name(root, name)
        previous = json.loads(mix.with_suffix(".json").read_text())
        if (
            previous.get("base") != paths[0].parent.name
            or previous.get("original_recording", True)
            or previous.get("lead_mode") != "word_studio"
            or previous.get("sample_rate") != RATE
            or abs(float(previous["master_gain"]) - gain) > 1.0e-7
        ):
            return {}
        sources = [mix, *[mix.with_suffix("") / p.name for p in paths[1:]]]
        length = sf.info(paths[0]).frames
        for p in sources:
            desc = sf.info(p)
            if (desc.samplerate, desc.channels, desc.frames, desc.subtype) != (
                RATE,
                2,
                length,
                "PCM_24",
            ):
                return {}
        # The saved master and its corresponding stems must describe the
        # same audio. An overwritten or moved session must not change the bed.
        checked = {}
        ends = previous["changed_samples"]
        if len(ends) != len(previous["changes"]):
            return {}
        for old, (a, b) in zip(previous["changes"], ends):
            if type(a) is not int or type(b) is not int or not (0 <= a < b <= length):
                return {}
            checked[key(old)] = (old, a, b)
        found = {}
        for i, p in enumerate(changes):
            match = checked.get(key(p))
            if match is None:
                continue
            cut, a, b = match
            if cut.get("pitch_steps") and p.get("pitch_steps") != cut["pitch_steps"]:
                continue
            # A different duration calls for the singer to pronounce the word
            # in its new slot. Keep other confirmed words independently.
            if we.rhythm(p)[1] and we.rhythm(cut) != we.rhythm(p):
                continue
            if (
                bool(cut.get("recognized"))
                != (bool(opts.get("check_words")) and we.check_english(p))
                or (cut.get("octave") and not opts.get("harmonies", True))
                or (
                    0.37 <= p["end"] - p["start"] <= 4.0
                    and bool(cut.get("tone")) != bool(opts.get("match_tone", True))
                )
            ):
                continue
            left = round(p["start"] * RATE)
            right = round(p["end"] * RATE)
            if cut.get("sung_span"):
                plan = (phrasing or {}).get(i)
                if (
                    not plan
                    or we.rhythm(cut) != we.rhythm(p)
                    or (a, b) != plan[:2]
                    or tuple(round(t * RATE) for t in we.audible_span(cut)) != plan[4:]
                    or cut.get("pitch_steps") != p.get("pitch_steps")
                ):
                    continue
            elif (phrasing or {}).get(i) and b > phrasing[i][1]:
                continue
            elif not (
                left <= a <= left + 2
                and right - 2 <= b <= right + round(0.304 * RATE) + 1
            ):
                continue
            if not cut.get("sung_span") and i + 1 < len(changes):
                later = round(changes[i + 1]["start"] * RATE)
                if b > later or (b > right and b > later - round(0.065 * RATE) + 1):
                    continue

            def read(files):
                return [
                    sf.read(f, start=a, stop=b, dtype="float32", always_2d=True)[0]
                    for f in files
                ]

            base = read(paths)
            audio = read(sources)
            residual = base[0] - audio[0] + (sum(audio[1:]) - sum(base[1:])) * gain
            if not np.all(np.abs(residual) < 1.9e-6):
                continue
            meta = dict(cut, **p, kept_from=name)
            if cut.get("pitch_steps"):
                meta["_kept_pitch"] = True
            meta.pop("repeat_guide", None)
            found[i] = (meta, (a, b, audio))
        return found
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RuntimeError,
        OverflowError,
    ):
        return {}
