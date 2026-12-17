"""Render a symbolic arrangement using only the supplied model bank and score."""

import numpy as np
import soundfile as sf
from scipy import signal
from tinysoundfont import Synth
import mido

RATE = 44100
PATCH = {
    "bass": (1, 34),
    "drums": (9, 0),
    "guitar": (2, 29),
    "piano": (3, 0),
    "other": (4, 61),
    "vocals": (5, 53),
    "backing": (7, 52),
}
LABELS = {
    "bass": "Bass",
    "drums": "Drums",
    "guitar": "Guitar",
    "piano": "Piano",
    "other": "Keys",
    "vocals": "Singing",
    "backing": "Backing",
}
MIX = "Generated performance.flac"


def event_stream(notes):
    return sorted(
        (t, action, p, v)
        for a, b, p, v in notes
        if b > a
        for t, action in [(a, 1), (b, 0)]
    )


def write_midi(score, dest):
    mid = mido.MidiFile(ticks_per_beat=960)
    tempo = mido.bpm2tempo(score.get("bpm", 120))
    meta = mido.MidiTrack([mido.MetaMessage("set_tempo", tempo=tempo)])
    mid.tracks.append(meta)
    for name, (ch, program) in PATCH.items():
        if name not in score["notes"]:
            continue
        track = mido.MidiTrack()
        mid.tracks.append(track)
        track.name = LABELS[name]
        track.append(mido.Message("program_change", channel=ch, program=program))
        events = [
            (
                t,
                mido.Message(
                    "note_on" if on else "note_off",
                    channel=ch,
                    note=p,
                    velocity=v if on else 0,
                ),
            )
            for t, on, p, v in event_stream(score["notes"][name])
        ]
        if name == "guitar" and score.get("articulations"):
            import guitar

            events = []
            for t, op, c, x, v in sorted(
                guitar.events(score["notes"]["guitar"], score["articulations"])
            ):
                if op == 1:
                    msg = mido.Message("program_change", channel=c, program=x)
                elif op == 2:
                    msg = mido.Message("pitchwheel", channel=c, pitch=x - 8192)
                else:
                    msg = mido.Message(
                        "note_on" if op else "note_off", channel=c, note=x, velocity=v
                    )
                events.append((t, msg))
        if name in ("vocals", "backing"):
            for q in (
                score["phrases"]
                if name == "vocals"
                else score["backing"] + score.get("choir", [])
            ):
                start = q["start"]
                for word, d in q["units"]:
                    events.append(
                        (
                            start,
                            mido.MetaMessage(
                                "lyrics",
                                text=word.encode("ascii", "ignore").decode() + " ",
                            ),
                        )
                    )
                    start += d * 512 / RATE
        last = 0
        for t, event in sorted(events, key=lambda e: e[0]):
            tick = round(mido.second2tick(t, mid.ticks_per_beat, tempo))
            track.append(event.copy(time=tick - last))
            last = tick
    mid.save(dest)


def instrumental(name, notes, frames, bank):
    y = np.zeros((frames, 2), "float32")
    if not notes:
        return y
    ch, patch = PATCH[name]
    synth = Synth(samplerate=RATE, gain=-8)
    synth.sfload(str(bank))
    synth.program_change(ch, patch, is_drums=ch == 9)
    # Layer a quiet sawtooth synth with the brass for a clear attack on quick runs.
    if name == "other":
        synth.program_change(6, 81)
    last = 0
    for t, on, p, v in event_stream(notes) + [(frames / RATE, 0, 0, 0)]:
        end = min(frames, round(t * RATE))
        while last < end:
            stop = min(end, last + RATE)
            y[last:stop] = np.frombuffer(
                synth.generate(stop - last), dtype="float32"
            ).reshape(-1, 2)
            last = stop
        if on:
            synth.noteon(ch, p, v)
        else:
            synth.noteoff(ch, p)
        if name == "other":
            if on:
                synth.noteon(6, p, round(0.58 * v))
            else:
                synth.noteoff(6, p)
    return y


def singing(phrases, frames, assets, notify, singer=None):
    from singing import Singer, HOP

    y = np.zeros((frames, 2), "float32")
    if phrases:
        model = singer or Singer(assets)
        for i, q in enumerate(phrases):
            notify(i, len(phrases))
            x = model.sing(q)
            fade = min(2205, len(x) // 2)
            x[:fade] *= np.linspace(0, 1, fade)
            x[-fade:] *= np.linspace(1, 0, fade)
            a = round(q["start"] * RATE) - HOP * 15
            start = max(0, a)
            stop = min(a + len(x), len(y))
            pos = (np.arange(len(x)) - 15 * HOP) / RATE
            if "dynamics" in q:
                x *= np.interp(pos, q["times"], q["dynamics"])
            # Even out large phrase-to-phrase level jumps and retain the singer's attacks.
            rms = np.sqrt(np.mean(x * x))
            x *= np.clip(0.13 / max(rms, 0.001), 0.64, 1.8)
            presence = signal.butter(2, 2400, btype="high", fs=RATE, output="sos")
            x += 0.39 * signal.sosfilt(presence, x)
            if q.get("role") == "response":
                x *= 1.23
            if len(q["units"]) == 1 and q["times"][-1] > 1.35:
                # A controlled release and a breath before the following phrase.
                tail = q["times"][-1] - pos
                x *= np.clip((tail - 0.055) / 0.24, 0.0, 1.0)
            if stop <= start:
                continue
            if q.get("role") == "harmony":
                y[start:stop, 0] += 0.56 * x[start - a : stop - a]
                lag = round(0.018 * RATE)
                n = min(stop, frames - lag) - start
                if n > 0:
                    y[start + lag : start + lag + n, 1] += (
                        0.69 * x[start - a : start - a + n]
                    )
            else:
                y[start:stop] += x[start - a : stop - a, None]
    return y


def finish(y, name, strength):
    # Balance on active 100 ms windows. Quiet stems must not become full-volume leakage.
    n = len(y) // 4410
    rms = np.sqrt((y[: n * 4410].reshape(n, 4410, 2) ** 2).mean(axis=(1, 2)))
    if not n or rms.max() < 0.000001:
        return y
    active = rms[rms > rms.max() * 0.08]
    target = {
        "vocals": 0.156,
        "backing": 0.077,
        "piano": 0.049,
        "guitar": 0.056,
        "bass": 0.089,
        "other": 0.092,
        "drums": 0.107,
    }[name]
    target *= min(1, max(0.10, strength / 0.055) ** 0.75)
    ref = np.percentile(active, 82)
    y *= target / ref
    if name in ("vocals", "backing", "guitar", "other", "piano"):
        # Short stereo reflections, generated from the virtual instrument itself.
        highpass = signal.butter(
            2, 105 if name == "vocals" else 76, fs=RATE, btype="high", output="sos"
        ).astype("float32")
        y = signal.sosfilt(highpass, y, axis=0)
        pan = {
            "vocals": 0,
            "backing": 0.10,
            "guitar": -0.13,
            "other": 0.16,
            "piano": 0.12,
        }[name]
        y *= np.array([1 - pan, 1 + pan], dtype="float32")
        for d, w in [
            (0.041, 0.06),
            (0.077, 0.058),
            (0.124, 0.052),
            (0.213, 0.045),
            (0.302, 0.034),
        ]:
            for j in [0, 1]:
                lag = int(RATE * (d + j * 0.011))
                y[lag:, j] += w * (0.45 if name == "vocals" else 1) * y[:-lag, 1 - j]
    return 0.82 * np.tanh(y / 0.82)


def render(score, assets, out, progress, singer=None, guides_only=False):
    write_midi(score, out / "Arrangement.mid")
    frames = score["frames"]
    mix = None if guides_only else np.zeros((frames, 2), dtype="float32")
    for i, name in enumerate(PATCH):
        if name not in score["notes"]:
            continue
        progress(i, 0, 1)
        path = out / (LABELS[name] + ".flac")
        if name in ("vocals", "backing"):
            x = singing(
                score["phrases" if name == "vocals" else "backing"],
                frames,
                assets,
                lambda j, n: progress(i, j, n),
                singer if name == "vocals" else getattr(singer,"backing",None),
            )
        elif name == "guitar" and score.get("partials"):
            import partials

            x = partials.stereo(score["partials"], frames)
        elif name == "guitar" and score.get("articulations"):
            from guitar import perform

            x = perform(
                score["notes"][name],
                score["articulations"],
                frames,
                assets / "FluidR3_GM.sf2",
            )
        else:
            x = instrumental(
                name, score["notes"][name], frames, assets / "FluidR3_GM.sf2"
            )
        additive = name == "guitar" and bool(score.get("partials"))
        y = x if additive else finish(x, name, score["levels"][name])
        del x
        import balance

        if not additive and not (guides_only and name=="vocals"):
            y = balance.level(y, score.get("dynamics", {}).get(name), name)
        if name == "backing":
            y = balance.backing_space(y, score["backing"])
            if score.get("choir"):
                choir = singing(
                    score["choir"], frames, assets, lambda j, n: progress(7, j, n),getattr(singer,"backing",None)
                )
                y += 0.81 * finish(choir, name, score["levels"][name])
                np.clip(y, -0.98, 0.98, out=y)
                del choir
        sf.write(path, y, RATE, subtype="PCM_24")
        if mix is not None: mix += y
        del y
    if guides_only: return 1.0
    peak = float(np.max(abs(mix)))
    if not np.isfinite(peak) or peak < 0.0001:
        raise ValueError("No generated sound detected.")
    gain = min(1.6, 0.94 / peak)
    sf.write(out / MIX, mix * gain, RATE, subtype="PCM_24")
    return gain
