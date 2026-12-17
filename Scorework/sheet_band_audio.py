"""Non-destructive instrument edits against the generated band stems.

Keep the performance between changed events. A sparse layer contains only
differences for a changed part. The mixer can seek and switch versions with
the same faders and clock without rendering another copy of a whole song.
"""

from contextlib import ExitStack
from pathlib import Path
import platform_support as host
from collections import defaultdict
import bisect
import json
import math
import numpy as np
from scipy import ndimage, signal
import soundfile as sf

import band_render
import sheet_band as sb
import sheet_model as sm
import stem_audio
import word_edits as we
from word_pitch import shifted
from word_voice import RATE, compress, rms, smoothstep

MIX = "Edited band.flac"


def sources(source, raw, vocals=None):
    """Choose one complete, sample-synchronous performance."""
    folder = Path(source).parent
    session = folder.parent
    if not sm.band_source(session, source):
        raise ValueError("This arrangement changed. Reopen the generated performance.")
    if vocals:
        if vocals not in sb.vocals(session, source):
            raise ValueError("Select a complete vocal edit for this arrangement.")
        master = we.by_name(session, vocals)
        meta = master.with_suffix(".json")
        tracks = we.tracks(session, vocals)
    else:
        master = folder / stem_audio.GENERATED_MIX
        meta = folder / "Performance.json"
        tracks = stem_audio.generated_files(folder)
    gain = float(json.loads(meta.read_text()).get("master_gain", 1.0))
    if (
        not math.isfinite(gain)
        or gain <= 0
        or stem_audio.format_of([master, *tracks]) != RATE
        or sf.info(master).frames != raw["frames"]
    ):
        raise ValueError("The band and vocals no longer use the same timeline.")
    parts = {s.stem: s for s in tracks}
    if not set(sb.NAMES.values()) <= parts.keys():
        raise ValueError("The generated band is missing a part.")
    return master, tracks, gain


def read(file, lo, hi):
    x = sf.read(file, start=lo, stop=hi, dtype="float32", always_2d=True)[0]
    if x.shape != (hi - lo, 2) or not np.isfinite(x).all():
        raise ValueError("Check the stereo part at this position.")
    return x


def drum_type(p):
    if p in (35, 36):
        return "kick"
    if p in (37, 38, 39, 40):
        return "snare"
    if p in (41, 43, 45, 47, 48, 50):
        return "tom"
    return "cymbal"


def drum_band(p, freq):
    # Overlapping hits share a soft boundary rather than a hard crossover.
    bands = {
        "kick": (
            [0, 72, 125, 240, 600, 1700, 3200, 6400],
            [1, 1, 0.75, 0.22, 0.07, 0.07, 0.13, 0.025],
        ),
        "tom": (
            [0, 58, 98, 315, 620, 1300, 4300],
            [0.12, 0.28, 0.97, 1, 0.45, 0.18, 0.08],
        ),
        "snare": (
            [0, 85, 157, 490, 1550, 3850, 8500],
            [0.015, 0.09, 0.69, 0.98, 1, 0.79, 0.24],
        ),
        "cymbal": ([0, 470, 1800, 4100, 7600], [0.01, 0.035, 0.28, 0.84, 1]),
    }
    return np.interp(freq, *bands[drum_type(p)]).astype("f")[:, None]


def support(kind, a, b, key):
    """Seconds including a short attack and natural release."""
    if kind == "drums":
        ring = {
            "kick": 0.18,
            "tom": 0.23,
            "snare": 0.19,
            "cymbal": 0.34 if key in (46, 49, 51, 55, 57) else 0.125,
        }[drum_type(key)]
        return a - 0.007, max(b, a + ring) + 0.022
    return a - 0.018, b + (0.095 if kind == "bass" else 0.110)


def window(times, kind, a, b, key):
    lo, hi = support(kind, a, b, key)
    start = smoothstep(times, lo, a)
    tail = hi - min(0.064, (hi - b) * 0.89) if kind == "drums" else b
    return (start * smoothstep(times, hi, tail)).astype("f")


def harmonics(kind, key, f, t, curve=(), resolution=None):
    """A linked stereo mask follows a guitar bend and nearby partials."""
    if kind == "drums":
        return drum_band(key, f)
    if curve:
        times, values = np.asarray(curve, float).T
        delta = np.interp(t, times, np.clip(values, -2, 2), left=0, right=0)
        base = (440 * np.exp2((key - 69 + delta) / 12)).astype("f")[None]
    else:
        base = np.float32(440 * 2 ** ((key - 69) / 12))
    floor = {"bass": 8.4, "guitar": 18.8, "other": 17.8, "piano": 15.5}[kind]
    freq = f[:, None].astype("f")
    order = np.maximum(1, np.rint(freq / base))
    center = order * base
    distance = np.abs(freq - center)
    spread = 0.025 if kind == "guitar" else 0.016
    width = np.maximum(floor, np.minimum(0.245 * base, spread * center + floor * 0.55))
    broad = np.exp(-0.5 * (distance / width) ** 2) * (freq < 13200)
    if resolution is None:
        return broad
    # Preserve a second voice on a close interval. Prefer fundamentals
    # over high harmonics in ambiguous lower octaves. Detuned vibrato
    # and bends use the same centers as the wider pluck mask.
    sigma = np.maximum(0.90 * resolution, center * 0.012 + 0.96)
    narrow = np.exp(-0.5 * (distance / sigma) ** 2) / np.minimum(12.0, order**2.05)
    return broad, narrow


def part_mask(k, uid, event, near, curve, buf, start):
    """Estimate a note. Protect other active notes, especially common harmonics."""
    a, b, p, v = event
    n = min(len(buf), 6144 if k == "bass" else 1536 if k == "drums" else 3584)
    if n < 64:
        return np.zeros_like(buf)
    near = list(near)
    pitched = k != "drums"
    if pitched:
        hz = 440 * 2 ** ((p - 69) / 12)
        for hid, (left, right, key, velocity) in near:
            if hid == uid or not min(b, right) - max(a, left) > 0.105:
                continue
            delta = abs(440 * 2 ** ((key - 69) / 12) - hz)
            if 0 < delta < 55:
                size = int(RATE * min((b - a) * 0.46, 0.395, 3.5 / delta))
                n = max(n, min(len(buf), size))
    hop = min(n // 4, 192 if k == "drums" else max(384, n // 12))
    args = dict(fs=RATE, nperseg=n, noverlap=n - hop, nfft=1 << (n - 1).bit_length())
    f, t, z = signal.stft(buf.T, **args)
    time = start / RATE + t
    resolution = RATE / n if pitched else None
    target = harmonics(k, p, f, time, curve.get(uid), resolution)
    if pitched:
        target, core = target
        rival = np.zeros(z.shape[1:], dtype="f")
    rests = np.zeros(z.shape[1:], dtype="f")
    duty = np.zeros(len(t), dtype="f")
    for hid, (left, right, key, velocity) in near:
        if hid == uid:
            continue
        lo, hi = support(k, left, right, key)
        if hi < time[0] or lo > time[-1]:
            continue
        active = window(time, k, left, right, key)
        if k == "drums":
            # Never move another simultaneous strike of the same kit piece.
            decay = {"kick": 0.121, "tom": 0.155, "snare": 0.129, "cymbal": 0.208}[
                drum_type(key)
            ]
            active *= np.exp(-np.maximum(0, time - left) / decay)
        strength = active * np.clip((velocity / max(v, 24)) ** 0.61, 0.48, 1.55)
        mask = harmonics(k, key, f, time, curve.get(hid), resolution)
        if pitched:
            mask, fine = mask
            np.maximum(rival, fine * strength[None], out=rival)
        np.maximum(rests, mask * strength[None], out=rests)
        np.maximum(duty, active, out=duty)
    if k == "drums":
        # A lone drum has a broadband transient. Only divide its spectrum
        # while another drum is sounding.
        local = target / (target + 1.42 * rests + 1.0e-5)
        portion = (1 - duty) + duty * local
    else:
        # Keep the characteristic noise of a pluck low in the presence of
        # other notes. Partial ownership is ambiguous on exact octaves.
        ownership = target / (target + 1.4 * rests + 0.18 * (1 - target) + 1.0e-7)
        contrast = core / (core + 1.18 * rival + 1e-8)
        confidence = np.minimum(1, 5.0 * (core + rival)) * np.minimum(
            1, 4.0 * (target + rests)
        )
        ownership += confidence * (contrast**1.26 - ownership)
        portion = ownership * (0.7 + 0.3 * target)
        floor = 0.22 if k == "bass" else 0.055
        portion += (1 - duty) * floor * (1 - portion)
    z *= np.clip(portion, 0, 1)
    y = signal.istft(z, **args)[1].T[: len(buf)]
    times = (np.arange(len(buf)) + start) / RATE
    return (y * window(times, k, a, b, p)[:, None]).astype("f")


def protect(original, change, ceiling):
    """Upper bound for a linked edit gain, allowing the unedited samples through."""
    # Do not attenuate the band or vocals when a new note uses up headroom.
    up = lambda y: signal.resample_poly(y, 4, 1, axis=0)
    x, y = up(original), up(change)
    bounds = np.maximum(ceiling, np.abs(x))
    head = bounds - x * np.sign(y)
    room = np.divide(head, np.abs(y), out=np.ones_like(y), where=np.abs(y) > 1.0e-7)
    return np.minimum(1, room.reshape(len(original), -1).min(axis=1))


def guard(master, delta, tracks, gain):
    total = sum(delta.values()) * gain
    scale = protect(master, total, 0.943)
    for k, data in delta.items():
        np.minimum(scale, protect(tracks[k], data, 0.975), out=scale)
    if np.min(scale) < 1:
        hold = ndimage.minimum_filter1d(scale, round(0.008 * RATE))
        scale = np.minimum(scale, ndimage.gaussian_filter1d(hold, 44))
        for wave in delta.values():
            wave *= scale[:, None]
    return float(np.min(scale))


class Notes:
    """Extract small, synchronized parts of a performance on demand."""

    def __init__(self, source, raw, vocals=None, assets=None):
        self.master, self.tracks, self.gain = sources(source, raw, vocals)
        self.files = {
            k: next(p for p in self.tracks if p.stem == label)
            for k, label in sb.NAMES.items()
        }
        self.frames = raw["frames"]
        self.assets = (
            Path(assets)
            if assets
            else host.app_dir() / "models/performance"
        )
        self.events = {}
        self.starts = {}
        self.horizon = {}
        self.pitches = defaultdict(list)
        self.curve = {}
        self.cache = {}
        self.moves = []
        for k in sb.NAMES:
            rows = sorted(sb.items(raw, k), key=lambda p: p[1][0])
            self.events[k] = rows
            self.starts[k] = [r[0] for _, r in rows]
            self.horizon[k] = max((b - a for _, (a, b, p, v) in rows), default=0) + 0.5
            for uid, event in rows:
                self.pitches[k, event[2]].append((uid, event))
        for i, art in enumerate(raw.get("articulations", ())):
            if art and art.get("bend"):
                self.curve[f"guitar:{i}"] = art["bend"]

    def nearby(self, k, start, end):
        times = self.starts[k]
        i = bisect.bisect_left(times, start - self.horizon[k])
        j = bisect.bisect_right(times, end + 0.075)
        for uid, rec in self.events[k][i:j]:
            lo, hi = support(k, *rec[:3])
            if lo <= end and hi >= start:
                yield uid, rec

    def isolate(self, k, uid, event):
        if uid in self.cache:
            return self.cache[uid]
        a, b, p, v = event
        first, last = support(k, a, b, p)
        # Pad before analysis so the taper and pitch shift are well defined
        # even at frame zero or on the last hit of the song.
        base = round(RATE * a)
        n = max(1, round(RATE * b) - base)
        lo = base - round((a - first) * RATE)
        hi = round(last * RATE)
        chunks = []
        pad = round(0.135 * RATE)
        for l in range(lo, hi, 4 * RATE):
            r = min(hi, l + 4 * RATE)
            start = max(0, l - pad)
            stop = min(self.frames, r + pad)
            if stop <= start:
                break
            buf = read(self.files[k], start, stop)
            near = self.nearby(k, start / RATE, stop / RATE)
            y = part_mask(k, uid, event, near, self.curve, buf, start)
            left, right = max(0, l - start), min(stop - start, r - start)
            body = y[left : max(left, right)]
            chunks.append(
                np.pad(body, ((max(0, start - l), max(0, r - stop)), (0, 0)))[: r - l]
            )
        x = np.concatenate(chunks) if chunks else np.zeros((hi - lo, 2), "f")
        value = (x, base - lo, n)
        if len(self.cache) >= 16:
            self.cache.pop(next(iter(self.cache)))
        if len(x) < 8 * RATE:
            self.cache[uid] = value
        return value

    def candidate(self, k, event, preferred=None):
        a, b, p, v = event
        if preferred:
            uid, rec = preferred
            if (k == "drums" and rec[2] == p) or (
                k != "drums" and abs(rec[2] - p) <= 12
            ):
                yield uid, rec
        span = 0 if k == "drums" else 5
        choices = []
        for key in range(p - span, p + span + 1):
            for uid, rec in self.pitches[k, key]:
                if preferred and uid == preferred[0]:
                    continue
                t, u, n, vel = rec
                cost = (
                    abs(n - p) * 0.33
                    + abs(vel - v) / 137
                    + 0.34 * abs(math.log(max(0.01, u - t) / (b - a)))
                    + min(1.35, abs(t - a) / 44)
                )
                choices.append((cost, uid, rec))
        favored = []
        for cost, uid, rec in sorted(choices)[:14]:
            overlap = sum(1 for h, _ in self.nearby(k, *rec[:2]) if h != uid)
            favored.append((cost + overlap * 0.18, uid, rec))
        for _, uid, rec in sorted(favored)[:4]:
            yield uid, rec

    def synth(self, k, event, old=None):
        a, b, p, v = event
        n = round(b * RATE) - round(a * RATE)
        if n < 1:
            raise ValueError("Lengthen this note before playing it.")
        for uid, rec in self.candidate(k, event, old):
            z, head, size = self.isolate(k, uid, rec)
            pitch = p - rec[2]
            if rms(z) < 0.00015:
                continue
            if k != "drums" and (n > 5 * size or n < 0.16 * size):
                continue
            if pitch:
                try:
                    moved = shifted(z, pitch, instrument=True)
                except ValueError:
                    break
                if rms(moved) < 0.0001:
                    continue
                z = moved * min(2.0, rms(z) / rms(moved))
            if n != size and k != "drums":
                # Keep the pluck and release separate from the held note.
                # Include guard samples in both ends of a WSOLA change.
                lead = max(0, head - round(0.009 * RATE))
                end = min(len(z), head + size + round(0.015 * RATE))
                body = compress(z[lead:end], n + (end - lead - size))
                z = np.concatenate((z[:lead], body, z[end:]))
            if k == "drums" and old and n < size * 0.75:
                release = min(
                    len(z), head + max(round(0.06 * RATE), n + round(0.02 * RATE))
                )
                z = (
                    z[:release]
                    * smoothstep(
                        np.arange(release), release - 1, max(0, release - 0.025 * RATE)
                    )[:, None]
                )
            level = np.clip((v / max(rec[3], 12)) ** 0.82, 0.38, 1.95)
            z = (level * z).astype("f")
            if pitch or old is None:
                t = np.arange(len(z))
                z *= smoothstep(
                    np.minimum(t, t[-1] - t), 0, min(0.004 * RATE, len(z) * 0.15)
                )[:, None]
            self.moves.append(dict(part=k, source=uid, shift=pitch))
            return round(a * RATE) - head, z
        # A newly introduced pitch or kit sound can have no audible example.
        bank = self.assets / "FluidR3_GM.sf2"
        if not bank.is_file():
            raise ValueError(
                "Install the local sound bank to add a new instrument sound."
            )
        trail = round(RATE * (0.31 if k == "drums" else 0.23))
        z = band_render.instrumental(k, [[0, n / RATE, p, v]], n + trail, bank)
        around = read(
            self.files[k],
            max(0, round(a * RATE) - RATE),
            min(self.frames, round(b * RATE) + RATE),
        )
        level = np.clip(rms(around), 0.024, 0.15) * (v / 86) ** 0.62
        if rms(z) < 1.0e-7 or not np.isfinite(z).all():
            raise ValueError("The local sound bank could not play this note.")
        z *= min(level / max(0.0001, rms(z[:n])), 0.7 / max(0.0001, abs(z).max()))
        z *= smoothstep(np.arange(len(z)), len(z) - 1, len(z) - 0.037 * RATE)[:, None]
        self.moves.append(dict(part=k, source="local sound bank", shift=0))
        return round(a * RATE), z

    def deltas(self, changes, notify=None):
        for i, item in enumerate(changes):
            if notify and (i == 0 or i % 16 == 0):
                notify(f"Editing band notes  ·  {i + 1} of {len(changes)}")
            old = item["before"]
            if old:
                k, *event = old
                x, head, size = self.isolate(k, item["id"], event)
                yield k, round(RATE * event[0]) - head, -x
            for part, *ev in item["after"]:
                prefer = (item["id"], old[1:]) if old and part == old[0] else None
                start, x = self.synth(part, ev, prefer)
                yield part, start, x


def regions(entries, frames):
    """Combine overlapping note tails, then process bounded stereo blocks."""
    active = []
    point = None
    for start, part, x in sorted(entries, key=lambda r: r[0]):
        if not len(x) or start >= frames or start + len(x) <= 0:
            continue
        if start < 0:
            x = x[-start:]
            start = 0
        if start + len(x) > frames:
            x = x[: frames - start]
        if point is None:
            point = start
        if active and start > point:
            yield active
            active = []
        point = max(point, start + len(x))
        active.append((part, start, x))
    if active:
        yield active


class Layer:
    """Audio reader for a packed sparse update, independent of play order."""

    def __init__(self, path, intervals):
        self.items = intervals
        self.ends = [r[1] for r in intervals]
        self.file = sf.SoundFile(path)
        if self.file.channels != 2 or self.file.samplerate != RATE:
            self.close()
            raise ValueError("The note preview has a different audio format.")

    def apply(self, x, start, scale=1.0):
        stop = start + len(x)
        i = bisect.bisect_right(self.ends, start)
        while i < len(self.items):
            a, b, off = self.items[i]
            if a >= stop:
                break
            lo, hi = max(a, start), min(b, stop)
            self.file.seek(off + lo - a)
            clip = self.file.read(hi - lo, dtype="float32", always_2d=True)
            if len(clip) != hi - lo:
                raise ValueError("Reopen the band to rebuild its preview.")
            x[lo - start : hi - start] += clip * scale
            i += 1
        return x

    def close(self):
        self.file.close()


def prepare(source, base, score, folder, vocals=None, notify=None, assets=None):
    """Write only edits. No unedited backing or recording goes into the layers."""
    source = Path(source)
    raw = sb.source_data(source)
    if base["hash"] != sm.fingerprint(source):
        raise ValueError("The generated arrangement was replaced. Reopen the sheet.")
    changes = sb.project(base, score, raw)
    audio = Notes(source, raw, vocals, assets)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    intervals = defaultdict(list)
    entries = ((lo, part, data) for part, lo, data in audio.deltas(changes, notify))
    weakest = 1.0
    writers = {}
    with ExitStack() as stack:
        for active in regions(entries, audio.frames):
            lo = min(a for k, a, x in active)
            hi = max(a + len(x) for k, a, x in active)
            for first in range(lo, hi, 4 * RATE):
                end = min(hi, first + 4 * RATE)
                delta = {}
                for k, at, x in active:
                    l, r = max(first, at), min(end, at + len(x))
                    if r <= l:
                        continue
                    if k not in delta:
                        delta[k] = np.zeros((end - first, 2), "f")
                    delta[k][l - first : r - first] += x[l - at : r - at]
                if not delta:
                    continue
                old = {k: read(audio.files[k], first, end) for k in delta}
                master = read(audio.master, first, end)
                if any(not np.isfinite(x).all() for x in delta.values()):
                    raise ValueError("An edited instrument produced invalid samples.")
                weakest = min(weakest, guard(master, delta, old, audio.gain))
                for k, x in delta.items():
                    if k not in writers:
                        writers[k] = stack.enter_context(
                            sf.SoundFile(
                                folder / (k + ".wav"),
                                "w",
                                RATE,
                                2,
                                format="WAV",
                                subtype="FLOAT",
                            )
                        )
                    intervals[k].append([first, end, writers[k].tell()])
                    writers[k].write(x)
    data = dict(
        edits=len(changes),
        bars=sm.changed_bars(base, score),
        base=source.parent.name,
        vocals=vocals,
        frames=audio.frames,
        rate=RATE,
        master_gain=audio.gain,
        min_edit_gain=round(weakest, 5),
        parts={k: sb.NAMES[k] for k in intervals},
        intervals=dict(intervals),
        changes=changes,
        notes=audio.moves,
    )
    return audio, data, raw


def render_clip(audio, data, folder, start=0, stop=None):
    """Yield the edited mix and affected parts only, on their original clock."""
    stop = audio.frames if stop is None else stop
    if not 0 <= start < stop <= audio.frames:
        raise ValueError("Choose a clip inside the arrangement.")
    with ExitStack() as stack:
        readers = {}
        for k, ranges in data["intervals"].items():
            layer = Layer(Path(folder) / (k + ".wav"), ranges)
            readers[k] = layer
            stack.callback(layer.close)
        for pos in range(start, stop, 65536):
            end = min(stop, pos + 65536)
            mix = read(audio.master, pos, end)
            parts = {}
            for k, layer in readers.items():
                delta = layer.apply(np.zeros_like(mix), pos)
                mix += delta * audio.gain
                parts[k] = read(audio.files[k], pos, end) + delta
            if any(
                not np.isfinite(y).all() or abs(y).max() > 1.000001
                for y in [mix, *parts.values()]
            ):
                raise ValueError(
                    "Reduce the accent on this note to leave some headroom."
                )
            yield mix, parts


def render(source, base, score, destination, vocals=None):
    """Explicit score exports can include a longer edited band and its events."""
    import tempfile

    dest = Path(destination)
    with tempfile.TemporaryDirectory(dir=dest, prefix=".notes-") as temp:
        audio, info, raw = prepare(source, base, score, temp, vocals)
        arrangement = sb.apply_events(raw, info["changes"])
        sm.atomic(dest / "Edited arrangement.json", arrangement)
        band_render.write_midi(arrangement, dest / "Edited arrangement.mid")
        if info["edits"]:
            stems = dest / "Edited instruments"
            stems.mkdir()
            with ExitStack() as stack:

                def output(file):
                    return stack.enter_context(
                        sf.SoundFile(
                            file, "x", RATE, 2, format="FLAC", subtype="PCM_24"
                        )
                    )

                master = output(dest / MIX)
                targets = {
                    k: output(stems / (name + ".flac"))
                    for k, name in info["parts"].items()
                }
                for mix, parts in render_clip(audio, info, temp):
                    master.write(mix)
                    for k, x in parts.items():
                        targets[k].write(x)
        sm.atomic(dest / "Band changes.json", info)
    return {k: info[k] for k in ("edits", "bars", "parts", "vocals")} | dict(band=True)
