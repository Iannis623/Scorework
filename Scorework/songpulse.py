"""Estimate a song pulse, align the scored attacks with audio and review gaps."""

from collections import Counter, defaultdict
import re
import mido
import numpy as np
import soundfile as sf
from scipy import signal, ndimage


def audio(files):
    for j, path in enumerate(files):
        x, sr = sf.read(path, dtype="float32", always_2d=True)
        a = signal.resample_poly(x.mean(axis=1), 1, 4)
        if j == 0:
            mix = a
        else:
            mix += a
    return mix, sr / 4


def tempo(files, estimate):
    """Vote on regular local beat intervals. Leave uncertain tempo alone."""
    x, sr = audio(files)
    hop = 55
    rate = sr / hop
    votes = []
    for start in range(0, len(x), int(sr * 30)):
        seg = x[start : start + int(sr * 30)]
        if len(seg) < sr * 8 or np.std(seg) < 0.0002:
            continue
        _, _, spec = signal.stft(seg, sr, nperseg=512, noverlap=512 - hop)
        flux = np.maximum(0, np.diff(np.log1p(1000 * abs(spec)), axis=1)).mean(axis=0)
        flux -= flux.mean()
        ac = signal.correlate(flux, flux, method="fft")[len(flux) - 1 :]
        ac /= max(float(ac[0]), 1e-10)
        rates = np.arange(max(45, estimate * 0.78), min(240, estimate * 1.25), 0.1)
        if not len(rates):
            continue
        periods = 60 * rate / rates
        scores = (
            sum(
                w * np.interp(k * periods, np.arange(len(ac)), ac)
                for k, w in [(1, 1), (2, 1), (3, 0.6), (4, 0.9)]
            )
            / 3.5
        )
        i = int(np.argmax(scores))
        if scores[i] > 0.14:
            votes.append(round(float(rates[i]), 1))
    if not votes:
        return estimate, votes
    center = np.median(votes)
    if len(votes) < 2 or np.mean(abs(np.array(votes) - center) < 1.6) < 0.7:
        return estimate, votes
    return round(float(center)), votes


FPS = 40


def spectrum(files):
    """Semitone amplitudes in short, overlapping windows, at 40 frames/s."""
    x, sr = audio(files)
    n = 4096
    f = 440 * 2 ** ((np.arange(128) - 69) / 12)
    bins = np.clip(np.round(f / sr * n).astype(int), 1, n // 2 - 1)
    win = np.hanning(2048).astype("float32")
    pad = np.pad(x, 1024)
    starts = np.round(np.arange(0, len(x) - 1, sr / FPS)).astype(int)
    chunks = []
    for j in range(0, len(starts), 512):
        fr = pad[starts[j : j + 512, None] + np.arange(2048)] * win
        mag = abs(np.fft.rfft(fr, n=n))
        chunks.append(np.maximum.reduce([mag[:, bins + k] for k in (-1, 0, 1)]))
    return np.vstack(chunks).astype("float32")


def midi_events(mid, track):
    tick = 0
    active = {}
    notes = []
    for msg in mid.tracks[track]:
        tick += msg.time
        if msg.type not in ("note_on", "note_off"):
            continue
        if msg.type == "note_on" and msg.velocity:
            active[msg.note] = tick
        elif msg.note in active:
            start = active.pop(msg.note)
            notes.append(
                (
                    round(start / mid.ticks_per_beat * 32) / 32,
                    msg.note,
                    round((tick - start) / mid.ticks_per_beat * 32) / 32,
                )
            )
    return sorted(notes)


def align(mid, features, bpm):
    """Monotonic alignment of a half-beat grid to the isolated stems.

    Reward sustained pitch and attacks in the correct part. A transition
    penalty keeps tempo close to the estimated pulse between anchors.
    """
    size = min(map(len, features))
    end = max(sum(m.time for m in tr) for tr in mid.tracks) / mid.ticks_per_beat
    steps = round(end * 2)
    if steps < 4 or size < steps * 2 or steps > 50000:
        raise ValueError("Unsupported score length for alignment")
    normal = 30 * FPS / bpm
    width = min(int(FPS * 9), size // 3)
    offsets = np.arange(-width, width + 1)
    center = np.rint(np.linspace(0, size - 1, steps + 1)).astype(int)
    idx = center[:, None] + offsets
    cost = np.zeros(idx.shape, dtype="float32")
    for track, (spec, weight, low, high) in enumerate(
        zip(features, (1.9, 0.65, 1.3), (48, 30, 44), (87, 55, 90)), 1
    ):
        a = spec[:size].copy()
        a[:, :low] = 0
        a[:, high:] = 0
        volume = a.max(axis=1)
        floor = max(1e-4, np.percentile(volume, 88) * 0.17)
        level = np.clip(volume / floor, 0, 1)
        norm = a / (volume[:, None] + floor * 0.3)
        notes = midi_events(mid, track)
        active = np.zeros(steps + 1, dtype=bool)
        for t, p, d in notes:
            if track == 2 and p >= 55:
                continue
            for q in np.arange(0, d - 0.02, 0.5):
                j = round(t * 2) + round(q * 2)
                if j >= steps:
                    continue
                active[j] = True
                here = idx[j] + round((t + q - j / 2 + min(0.19, (d - q) * 0.55)) * 2 * normal)
                here = np.clip(here, 0, size - 1)
                keys = [n for n in (p, p + 12, p - 12) if low <= n < high]
                if not keys:
                    continue
                support = np.maximum.reduce([norm[here, k] * (1 if k == p else 0.78) for k in keys])
                cost[j] -= weight * support
        if track == 1:
            cost += (
                np.where(active[:, None], -0.55, 0.6)
                * level[np.clip(idx + round(0.45 * normal), 0, size - 1)]
            )
    cost += 0.065 * (offsets / width) ** 2
    cost[(idx < 0) | (idx >= size)] = 1e6
    prior = np.full(len(offsets), 1e7)
    prior[width] = 0
    pred = np.zeros_like(cost, dtype=np.int16)
    candidates = range(max(2, round(normal * 0.4)), round(normal * 1.65) + 1)
    for j in range(1, steps + 1):
        diff = center[j] - center[j - 1]
        trial = []
        for step in candidates:
            shift = step - diff
            a = np.roll(prior, shift)
            if shift > 0:
                a[:shift] = 1e7
            if shift < 0:
                a[shift:] = 1e7
            trial.append(a + 3.8 * ((step - normal) / normal) ** 2)
        mat = np.array(trial)
        pred[j] = np.argmin(mat, axis=0) + candidates.start - diff
        prior = cost[j] + mat.min(axis=0)
    k = width
    path = np.empty(steps + 1)
    for j in reversed(range(steps + 1)):
        path[j] = idx[j, k] / FPS
        k -= int(pred[j, k])
    # Suppress local jitter while retaining gradual changes and endpoints.
    trend = np.linspace(path[0], path[-1], steps + 1)
    times = trend + ndimage.gaussian_filter1d(path - trend, 1.8, mode="nearest")
    times[0], times[-1] = path[0], path[-1]
    if min(np.diff(times)) <= 0:
        times = path
    return times


def at(times, beats):
    return np.interp(np.asarray(beats) * 2, np.arange(len(times)), times)


def bars(lines):
    """Index the two monophonic voices, respecting multi-rests and meter changes."""
    offsets = defaultdict(float)
    meter = defaultdict(lambda: 4.0)
    voice = ""
    out = {}
    for i, line in enumerate(lines):
        if line.startswith("V:"):
            voice = line[2:].strip().split()[0]
        if line.startswith("M:"):
            n, d = map(int, line[2:].split("/"))
            if voice:
                meter[voice] = 4 * n / d
            else:
                meter["Vocal"] = meter["Ins"] = 4 * n / d
        if not line or line.startswith("%") or line[1:2] == ":" or not voice:
            continue
        for j, bar in enumerate(line.split("|")):
            if not bar:
                continue
            if re.fullmatch("Z[0-9]*", bar):
                offsets[voice] += meter[voice] * int(bar[1:] or 1)
            else:
                out[voice, offsets[voice]] = (i, j, bar, meter[voice])
                offsets[voice] += meter[voice]
    return out


def complete_figures(abc, times, spec):
    """Only revisit sustained openings in recurring, purely instrumental figures."""
    key = re.findall("^K:([A-G][#b]?m?) *$", abc, re.M)
    unit = re.findall("^L:1/(\\d+)$", abc, re.M)
    keys = (
        "Cb Gb Db Ab Eb Bb F C G D A E B F# C#".split(),
        "Abm Ebm Bbm Fm Cm Gm Dm Am Em Bm F#m C#m G#m D#m A#m".split(),
    )
    if len(key) != 1 or len(unit) != 1 or key[0] not in sum(keys, []):
        return abc, []
    fifths = next(seq.index(key[0]) - 7 for seq in keys if key[0] in seq)
    scale = dict(zip("CDEFGAB", (0, 2, 4, 5, 7, 9, 11)))
    offsets = scale.copy()
    for c in ("FCGDAEB" if fifths >= 0 else "BEADGCF")[: abs(fifths)]:
        offsets[c] += 1 if fifths > 0 else -1
    names = {
        60 + 12 * octave + v: (k if octave <= 0 else k.lower())
        + "," * max(0, -octave)
        + "'" * max(0, octave - 1)
        for k, v in offsets.items()
        for octave in range(-2, 4)
    }
    pitch = {v: k for k, v in names.items()}
    lines = abc.splitlines()
    index = bars(lines)
    groups = defaultdict(list)
    div = int(unit[0]) / 4
    endings = {}
    token = re.compile("([A-Ga-g][,']*|z)([0-9]+)")
    for (part, t), (i, j, line, length) in index.items():
        if part != "Ins":
            continue
        vocal = index.get(("Vocal", t))
        if not vocal or not re.fullmatch('(?:"[^"]+"z[0-9]+)+', vocal[2]):
            continue
        chord = re.match('"([A-G])([b#]?)(m?)(?:7)?(?:/[^"]+)?"', vocal[2])
        parts = token.findall(line)
        if not chord or "".join(a + b for a, b in parts) != line or len(parts) < 4:
            continue
        if any(a != "z" and a not in pitch for a, b in parts):
            continue
        if sum(int(b) for a, b in parts) != round(length * div):
            continue
        if parts[-1][0] != "z":
            endings[t + length] = (i, j, pitch[parts[-1][0]])
        n = 2 if parts[1][0] == "z" else 1
        tail = parts[n:]
        if len(tail) < 3 or any(a == "z" for a, b in tail) or int(tail[0][1]) / div > 0.5:
            continue
        gap = sum(int(b) for a, b in parts[:n]) / div
        if not 0.5 <= gap <= 2:
            continue
        root = (scale[chord[1]] + {"": 0, "#": 1, "b": -1}[chord[2]]) % 12
        groups[root, 3 if chord[3] else 4, gap, tuple(tail)].append((t, i, j, parts[0]))
    floor = 0.04 * np.percentile(spec[:, 48:86].max(axis=1), 95)
    updates = []

    def change(i, j, action):
        row = lines[i].split("|")
        row[j] = action(row[j])
        lines[i] = "|".join(row)

    for (root, third, gap, tail), items in groups.items():
        if len(items) < 3:
            continue
        peak = max(pitch[a] for a, b in tail)
        votes = Counter(pitch[a] for t, i, j, (a, b) in items if a != "z")
        samples = []
        for start, *_ in items:
            left, right = np.rint(at(times, [start + 0.08 * gap, start + 0.87 * gap]) * FPS).astype(
                int
            )
            if right - left >= 6:
                mean = spec[left:right].mean(axis=0)
                samples.append(mean / max(0.0001, mean[48:86].max()))
        if not samples:
            continue
        support = np.median(samples, axis=0)
        for t, i, j, (a, b) in items:
            lo, hi = np.rint(at(times, [t + 0.08 * gap, t + 0.87 * gap]) * FPS).astype(int)
            if hi - lo < 6:
                continue
            power = spec[lo:hi].mean(axis=0)
            threshold = max(floor, 0.26 * power[48:86].max(), 0.0001)
            if a != "z":
                p, count = votes.most_common(1)[0]
                if pitch[a] == p and count >= 3 and int(b) / div < gap:
                    # A short break in the score can mask a sustained tone.
                    tail_power = spec[round(at(times, t + int(b) / div) * FPS) : hi, p]
                    if len(tail_power) >= 3 and np.median(tail_power) >= threshold:
                        old = a + b + "z" + str(round(gap * div) - int(b))
                        change(i, j, lambda x: x.replace(old, a + str(round(gap * div)), 1))
                        updates.append(
                            dict(
                                beat=t,
                                action="sustain through release",
                                before=p,
                                after=p,
                                repeats=len(items),
                            )
                        )
                    continue
                if count < 3 or count <= len(items) / 2 or pitch[a] == p:
                    continue
                if power[p] < max(0.8 * power[pitch[a]], threshold) or (p - root) % 12 not in (
                    0,
                    third,
                    7,
                ):
                    continue
                action = "repeat consensus"
            else:
                if t not in endings:
                    if not votes:
                        continue
                    p, count = votes.most_common(1)[0]
                    if (
                        count >= 3
                        and count >= len(items) * 0.5
                        and power[p] >= threshold
                        and (p - root) % 12 in (0, third, 7)
                    ):
                        change(i, j, lambda x: names[p] + x[1:])
                        updates.append(
                            dict(
                                beat=t,
                                action="restore repeated attack",
                                before=None,
                                after=p,
                                repeats=len(items),
                            )
                        )
                    continue
                pi, pj, prev = endings[t]
                # Avoid doubling the chord root in the bass if a nearby third
                # or fifth is sustained below the run. Prefer common tones.
                choices = [
                    k
                    for k in range(peak - 12, peak - 2)
                    if k in names
                    and abs(k - prev) <= 6
                    and (k - root) % 12 in (0, third, 7)
                    and power[k] >= threshold * (0.8 if support[k] > 0.4 else 1)
                    and np.mean(spec[lo:hi, k] > 0.5 * threshold) >= 0.55
                ]
                if not choices:
                    continue

                def score(k):
                    return (
                        (power[k] / max(0.0001, power[48:86].max()) + 1.5 * support[k])
                        * (1.7 if k == prev and k % 12 != root else 1)
                        * (0.55 if k % 12 == root else 1)
                        / (1 + 0.055 * abs(k - prev))
                    )

                p = max(choices, key=score)
                action = "sustained chord tone"
                if p == prev:
                    change(pi, pj, lambda x: x + "-")
                    action = "extend tie"
            change(i, j, lambda x: names[p] + x[len(a) :])
            updates.append(
                dict(beat=t, action=action, before=pitch.get(a), after=p, repeats=len(items))
            )
    return "\n".join(lines) + "\n", sorted(updates, key=lambda e: e["beat"])


def retime(mid, times):
    """Use a tempo map so that changing the printed pulse doesn't stretch playback."""
    tick = 0
    events = []
    for msg in mid.tracks[0]:
        tick += msg.time
        if msg.type not in ("set_tempo", "end_of_track"):
            events.append((tick, msg))
    ticks = mid.ticks_per_beat
    for step in range(0, len(times) - 1, 4):
        end = min(step + 4, len(times) - 1)
        tempo = round(2e6 * (times[end] - times[step]) / (end - step))
        events.append((round(step * ticks / 2), mido.MetaMessage("set_tempo", tempo=tempo)))
    track = mido.MidiTrack()
    last = 0
    for tick, msg in sorted(events, key=lambda e: e[0]):
        track.append(msg.copy(time=tick - last))
        last = tick
    mid.tracks[0] = track


def repeated_meter(abc, times, bpm):
    """Repair an anomalous short measure when an earlier phrase gives strong evidence.

    Require agreement of instrument attacks, harmony, and elapsed audio time.
    Limit surgery to uninterrupted blocks with no lyrics, ties or accidentals.
    """
    lines = abc.splitlines()
    table = bars(lines)
    units = re.findall(r"^L:1/(\d+)$", abc, re.M)
    if len(units) != 1:
        return abc, []
    div = int(units[0]) / 4
    token = re.compile("([A-Ga-g][,']*|z)([0-9]+)")

    def read(t):
        ins = table.get(("Ins", t))
        vox = table.get(("Vocal", t))
        if (
            not ins
            or not vox
            or ins[3] != vox[3]
            or not re.fullmatch('(?:"[^"]+"z[0-9]+)+', vox[2])
        ):
            return
        parts = token.findall(ins[2])
        if (
            "".join(a + b for a, b in parts) != ins[2]
            or sum(int(b) for a, b in parts) != div * ins[3]
        ):
            return
        return (ins, vox, [(a, b) for a, b in parts if a != "z"])

    def summary(group):
        strikes = [note for _, _, events in group for note in events]
        chords = []
        for _, vox, _ in group:
            for chord in re.findall('"([^"]+)"', vox[2]):
                name = chord.split("/")[0]
                if not chords or chords[-1] != name:
                    chords.append(name)
        return strikes, chords

    pos = sorted(t for (part, t) in table if part == "Ins")
    for short in pos:
        item = read(short)
        if (
            not item
            or item[0][3] >= 4
            or not read(short + item[0][3])
            or read(short + item[0][3])[0][3] != 4
        ):
            continue
        end = short + item[0][3]
        for n in range(10, 3, -1):
            start = short - 4 * n
            if start < 4 * n:
                continue
            block = [read(start + 4 * i) for i in range(n)] + [item]
            if not all(block) or any(row[0][3] != 4 for row in block[:-1]):
                continue
            heard = float(at(times, end) - at(times, start)) * bpm / 60
            if abs(heard - 4 * n) > 0.9 or abs(heard - 4 * n) + 0.55 >= abs(heard - end + start):
                continue
            acts, chords = summary(block)
            if not block[0][2] or len(acts) < 16 or len(chords) < 3:
                continue
            for earlier in pos:
                if earlier + 4 * n > start:
                    break
                before = [read(earlier + 4 * i) for i in range(n)]
                if not all(before) or any(r[0][3] != 4 for r in before):
                    continue
                rhythm, harmony = summary(before)
                if not (
                    chords == harmony
                    or (
                        len(harmony) == len(chords) + 1
                        and any(
                            harmony[:i] + harmony[i + 1 :] == chords
                            for i in range(1, len(harmony) - 1)
                        )
                    )
                ):
                    continue
                # Some copies include a small release after the opening attack.
                if (
                    rhythm
                    and acts
                    and acts[0][0] == rhythm[0][0]
                    and before[0][0][2].startswith(rhythm[0][0] + rhythm[0][1] + "z")
                    and 0 < int(acts[0][1]) - int(rhythm[0][1]) <= div * 0.5
                ):
                    rhythm[0] = acts[0]
                if acts != rhythm and not any(
                    acts[k] == acts[k - 1] and acts[:k] + acts[k + 1 :] == rhythm
                    for k in range(1, len(acts))
                ):
                    continue
                if (
                    abs(float(at(times, earlier + 4 * n) - at(times, earlier)) * bpm / 60 - 4 * n)
                    > 0.9
                ):
                    continue
                # Replace only complete measures. Keep labels from the earlier matching harmony.
                for row, prior in zip(block[:-1], before):
                    for voice in range(2):
                        i, j, _, _ = row[voice]
                        pieces = lines[i].split("|")
                        replacement = prior[voice][2]
                        if voice == 1:
                            # Do not import a passing chord absent from this performance.
                            labels = re.findall('"([^"]+)"', replacement)
                            if any(label.split("/")[0] not in chords for label in labels):
                                replacement = '"' + labels[0] + '"z' + str(round(div * 4))
                        if (
                            row == block[0]
                            and voice == 0
                            and row[0][2].startswith(acts[0][0] + acts[0][1])
                        ):
                            replacement = (
                                row[0][2]
                                if row[0][2].endswith(
                                    prior[0][2].split("z")[-1].lstrip("0123456789")
                                )
                                else replacement
                            )
                        pieces[j] = replacement
                        lines[i] = "|".join(pieces)
                for i, j, _, _ in item[:2]:
                    pieces = lines[i].split("|")
                    pieces.pop(j)
                    lines[i] = "|".join(pieces)
                    if not lines[i] and lines[i - 1].startswith("M:"):
                        lines[i - 1] = ""
                        if lines[i - 2].startswith("V:"):
                            lines[i - 2] = ""
                result = "\n".join(line for line in lines if line) + "\n"
                return result, [
                    dict(
                        beat=start,
                        action="regularize repeated phrase",
                        prior=earlier,
                        measured_beats=round(heard, 2),
                        old_beats=end - start,
                        new_beats=4 * n,
                    )
                ]
    return abc, []
