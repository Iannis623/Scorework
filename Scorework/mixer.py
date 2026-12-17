"""Offline part renderer and synchronized stereo player for Scorework."""

import ctypes as c
import json
import math
import os
from pathlib import Path
import re
import select
import sys

import engine  # Apply the same offline policy as the transcription worker.
import platform_support as host
import stem_audio
import word_edits
import mido
import numpy as np
import soundfile as sf

RATE = 32000
BLOCK = 512
FRAME = 8  # two float32 samples


def send(**fields):
    print(json.dumps(fields), flush=True)


def layout(path):
    """Use abc2midi's voice and accompaniment tracks, ignoring empty channels."""
    mid = mido.MidiFile(path)
    channels = {}
    for i, track in enumerate(mid.tracks):
        harmony = any(e.type == "text" and e.text.strip() == "gchord track" for e in track)
        for e in track:
            if e.type == "note_on" and e.velocity:
                channels.setdefault(e.channel, (i, harmony))
    if not channels:
        raise ValueError("This MIDI contains no playable notes.")
    names = {}
    for ch, (i, harmony) in sorted(channels.items()):
        if harmony:
            name = {1: "Bass", 2: "Chords"}.get(ch, "Accompaniment")
        elif ch == 9:
            name = "Drums"
        elif i == 1 and ch == 0:
            name = "Vocal melody"
        elif (i == 3 or i == 2) and ch in (1, 3):
            name = "Instrumental lead"
        else:
            name = f"Part {ch + 1}"
        if name in names.values():
            name += f" · {ch + 1}"
        names[ch] = name
    elapsed = 0
    markers = []
    seen = set()
    for e in mid:
        elapsed += e.time
        if e.type in ("text", "marker"):
            name = e.text.strip()
            if name and name not in ("note track", "gchord track"):
                markers.append([elapsed, name.capitalize()[:48]])
        elif e.type == "note_on" and e.velocity and e.channel not in seen:
            seen.add(e.channel)
            markers.append([elapsed, names[e.channel] + " enters"])
    return names, markers


def loudness(files):
    args = ["ffmpeg", "-nostdin", "-nostats", "-hide_banner"]
    for path in files:
        args += ["-protocol_whitelist", "file", "-i", path]
    chain = "".join(f"[{i}:a]" for i in range(len(files)))
    if len(files) > 1:
        chain += f"amix=inputs={len(files)}:normalize=0:duration=longest,"
    report = engine.call(
        args + ["-filter_complex", chain + "ebur128=peak=true:framelog=verbose", "-f", "null", "-"]
    )

    def read(pattern):
        found = re.findall(pattern, report)
        return float(found[-1]) if found else -math.inf

    return read(r"I:\s+(-?[\d.]+) LUFS"), read(r"Peak:\s+(-?[\d.]+) dBFS")


def gains(files):
    stats = [loudness(files[:1]), loudness(files[1:])]
    if any(
        not math.isfinite(level) or not math.isfinite(peak) or level <= -69.9
        for level, peak in stats
    ):
        return [1.0, 1.0], False
    goal = min(-16.0, *(level - peak - 2 for level, peak in stats))
    return [10 ** ((goal - level) / 20) for level, _ in stats], True


def waveform(path):
    peaks = []
    with sf.SoundFile(path) as src:
        stride = max(1, math.ceil(len(src) / 1600))
        for x in src.blocks(stride * 100, dtype="float32", always_2d=True):
            values = abs(x).max(axis=1)
            peaks.extend(np.maximum.reduceat(values, np.arange(0, len(values), stride)))
    if not peaks:
        raise ValueError("The original audio is empty.")
    return np.round((np.array(peaks) / max(0.0001, max(peaks))) ** 0.65, 3).tolist()


def decode(original, destination, rate):
    send(progress="Decoding original recording")
    engine.call(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-nostdin",
            "-protocol_whitelist",
            "file",
            "-i",
            original,
            "-map",
            "0:a:0",
            "-vn",
            "-ac",
            "2",
            "-ar",
            str(rate),
            "-sample_fmt",
            "s32" if rate != RATE else "s16",
            destination,
        ]
    )


def prepare_stems(original, midi, folder, performance=False, edit=None):
    """Use one set of six parts, with optional MIDI navigation cues."""
    saved = midi.parent
    if edit:
        parts = word_edits.tracks(saved,edit)
        if not all(p.is_file() for p in parts):
            # A user can move the base take and still compare the saved edit.
            parts = [word_edits.by_name(saved,edit)]
    elif performance:
        saved = stem_audio.generated(midi.parent)
        if saved is None:
            raise ValueError("Generate the performance again to restore missing tracks.")
    elif not stem_audio.complete(saved):
        saved = folder / "separated"
        saved.mkdir(exist_ok=True)
        if not (saved / "complete").exists() or not stem_audio.complete(saved):
            send(progress="Separating six tracks locally…")
            wav = folder / "input.wav"
            wav.unlink(missing_ok=True)
            engine.ff(original, wav)
            engine.split(wav, "all", saved)
            wav.unlink(missing_ok=True)
            (saved / "complete").touch()
    if not edit:
        parts = stem_audio.generated_files(saved) if performance else stem_audio.files(saved)
    rate = stem_audio.format_of(parts)
    files = [folder / "reference.flac", *parts]
    meta = folder / "ready.json"
    if meta.is_file() and files[0].is_file():
        return files, json.loads(meta.read_text())
    decode(original, files[0], rate)
    duration = sf.info(files[0]).frames / rate
    if abs(sf.info(parts[0]).duration - duration) > 0.25:
        raise ValueError("These stems have a different duration from the original recording.")
    send(progress="Matching mix loudness")
    levels, matched = gains(files)
    markers = []
    checks=[]
    tips=[]
    edit_lengths=[]
    edit_ranges=[]
    before=[]
    if edit:
        data=json.loads(word_edits.by_name(saved,edit).with_suffix(".json").read_text())
        # Audition the original generated take with the same faders and gain.
        # Only the vocal pair needs two readers. The band is shared.
        if (not data.get("original_recording", True) and len(parts)>1
                and word_edits.BASE.fullmatch(data.get("base",""))):
            folder_before = saved / data["base"]
            pairs = [(idx, folder_before / p.name) for idx,p in enumerate(parts, 1)
                     if p.stem in ("Singing", "Backing")]
            if pairs and all(
                f.is_file() and sf.info(f).samplerate == rate and sf.info(f).channels == 2
                and sf.info(f).frames == sf.info(files[i]).frames for i,f in pairs
            ):
                before = [[i, str(f)] for i,f in pairs]
        for item in data.get("changes",[]):
            a,sung_end=word_edits.audible_span(item)
            found=item.get("recognized")
            status=""
            if found:
                checks.append(found)
                status="   ·   Heard in mix" if found["mix"] else "   ·   Check by ear"
            details=[]
            if found:
                for key,label in (("mix","Mix"),("vocal","Vocals"),("alone","Word alone")):
                    details.append(label+(" · detected" if found.get(key) else " · unconfirmed"))
            if item.get("voice_fit") is not None:
                details.append(f"WavLM fit on this cut · {item['voice_fit']:.3f}. Used for EQ, not an independent rating.")
            if item.get("direct_fit") is not None and item.get("delay_ms"):
                details.append(f"Direct vocal · {item['direct_fit']:.3f} before the {item['delay_ms']:.0f} ms echo.")
            if item.get("flow"):
                details.append(f"Mean absolute mix level change · {item['flow']['mean_absolute_db']:.2f} dB in 100 ms windows.")
            label=item["old"] if item.get("pitch_only") else f"{item['old']} → {item['new']}"
            if item.get("pitch_steps") or item.get("applied_ms"):
                notes=word_edits.pitch_label(item)
                details.append("Sung melody   ·   "+notes)
                label+="   ·   "+notes
            tips.append("\n".join(details))
            markers.append([max(0.,a-1.25),label+status])
            edit_lengths.append(min(duration,sung_end+1.18)-markers[-1][0])
            edit_ranges.append([a,sung_end])
        if not markers:
            markers=[[max(0.,float(a)/rate-1.25),"Changed line"] for a,b in data.get("changed_samples",[])]
            edit_lengths=[min(duration,float(b)/rate+1.18)-max(0.,float(a)/rate-1.25)
                          for a,b in data.get("changed_samples",[])]
            edit_ranges=[[float(a)/rate,float(b)/rate] for a,b in data.get("changed_samples",[])]
    elif midi.is_file():
        try:
            t = 0
            for event in mido.MidiFile(midi):
                t += event.time
                if event.type in ("text", "marker"):
                    name = event.text.strip()
                    if name and name not in ("note track", "gchord track"):
                        markers.append([t, name.capitalize()[:48]])
        except Exception:
            markers = []
    info = dict(
        parts=[p.stem for p in parts]
        if performance or edit
        else [name.capitalize() for name in stem_audio.NAMES],
        markers=markers,
        wave=waveform(files[0]),
        duration=duration,
        levels=levels,
        matched=matched,
    )
    if edit:
        info.update(word_checks=checks,review_notes=tips,edit_lengths=edit_lengths,
                    edit_ranges=edit_ranges,before_parts=before)
        info["note_changes"]=len(data.get("sheet_melody",[]))
    meta.write_text(json.dumps(info))
    return files, info


def prepare(original, midi, folder, sheet=None):
    names, markers = layout(midi)
    if sheet is not None:
        import sheet_model as sm
        score=sheet['score']
        staff_by_channel={sm.channel(score,i):i for i in range(len(score["staffs"]))}
        names={ch:score["staffs"][staff_by_channel[ch]]["name"][:26] for ch in names}
        markers=[]
        for i in sheet["changes"]:
            bar=score["bars"][i]
            markers.append([max(0.,sm.seconds(score,bar["at"])-.33),f"Edited bar {bar['number']}"])
        for ch,name in names.items():
            start=min(n["at"] for n in score["notes"] if n["staff"]==staff_by_channel[ch])
            markers.append([sm.seconds(score,start),name+" enters"])
    files = [folder / "original.flac"] + [folder / f"ch{ch}.flac" for ch in names]
    meta = folder / "ready.json"
    if meta.is_file() and all(p.is_file() for p in files):
        return files, json.loads(meta.read_text())
    decode(original, files[0], RATE)
    for i, (ch, name) in enumerate(names.items(), 1):
        send(progress=f"Rendering {name.lower()}  ·  {i} of {len(names)}")
        engine.synth(midi, files[i], channel=ch)
    send(progress="Matching playback loudness")
    levels, matched = gains(files)
    info = dict(
        parts=list(names.values()),
        markers=markers,
        wave=waveform(files[0]),
        duration=sf.info(files[0]).frames / RATE,
        levels=levels,
        matched=matched,
    )
    meta.write_text(json.dumps(info))
    return files, info


def prepare_sheet(original,folder):
    import sheet_model as sm
    import sheet_export
    payload=json.loads((folder.parent/"current-sheet.json").read_text())
    score=sm.validate(payload['score'])
    midi=folder/"Listening copy.mid"
    sheet_export.midi(score,midi,preview=True)
    return prepare(original,midi,folder,sheet=payload)


def prepare_played(original, session, folder):
    """A is the recording. U and B use identical piano, gain and pedal data."""
    import sheet_model as sm
    import sheet_performance
    import sheet_read

    payload=json.loads((folder.parent/"current-sheet.json").read_text())
    score=sm.validate(payload["score"])
    source=session/"Piano.musicxml"
    if not sm.has_performance(session, source) or score["source"]!=source.name:
        raise ValueError("A piano score and its played performance are required.")
    base=sheet_read.read(source,session)
    if score["hash"]!=base["hash"]:
        raise ValueError("The sheet changed. Reopen it before comparing.")
    midi=session/"Performance.mid"
    files=[folder/"original.flac",folder/"Edited performance.flac"]
    before=folder/"Before.flac"
    meta=folder/"ready.json"
    if meta.is_file() and all(f.is_file() for f in [*files,before]):
        return files,json.loads(meta.read_text())
    send(progress="Matching the edited notes to the piano performance")
    report=sheet_performance.render(base,score,midi,folder)
    send(progress="Rendering the same performance with the original notes")
    engine.synth(midi,before)
    decode(original,files[0],RATE)
    levels,matched=gains(files)
    duration=sf.info(files[0]).duration
    marks,windows,lengths=[],[],[]
    for i in report["bars"]:
        bar=base["bars"][i]
        a=sm.seconds(base,bar["at"])
        b=min(duration,sm.seconds(base,bar["at"]+bar["dur"]))
        if b<=a:continue
        start=max(0.,a-.4)
        marks.append([start,f"Bar {bar['number']}"])
        windows.append([a,b])
        lengths.append(min(duration,b+.45)-start)
    info=dict(parts=["Piano"],markers=marks,edit_ranges=windows,edit_lengths=lengths,
              before_parts=[[1,str(before)]],wave=waveform(files[0]),duration=duration,
              levels=levels,matched=matched,performance=report)
    sm.atomic(meta,info)
    return files, info


def prepare_band(original,session,folder):
    """A is the recording. Only B gets the sparse edits to the generated stems."""
    import sheet_model as sm
    import sheet_read
    import sheet_band_audio

    doc=json.loads((folder.parent/"current-sheet.json").read_text())
    score=sm.validate(doc["score"])
    take=stem_audio.generated(session)
    if not take or not score.get("band") or score["source"]!="Arrangement.json":
        raise ValueError("Reopen the generated band arrangement.")
    source=take/"Arrangement.json"
    base=sheet_read.read(source,session)
    if score["hash"]!=base["hash"]:
        raise ValueError("The band changed. Reopen the sheet before comparing.")
    meta=folder/"ready.json"
    reference=folder/"reference.flac"
    rate=sheet_band_audio.RATE
    valid_reference=reference.is_file() and sf.info(reference).samplerate==rate
    if meta.is_file() and valid_reference:
        cached=json.loads(meta.read_text())
        files=[reference,*map(Path,cached["tracked_parts"])]
        if (all(f.is_file() for f in files) and
            all(Path(path).is_file() for i,path,regions in cached.get("band_layers",[]))):
            return files,cached
    send(progress="Matching the edited notes to the generated instrument parts")
    audio,data,_=sheet_band_audio.prepare(source,base,score,folder,doc.get("vocals"),
        notify=lambda message:send(progress=message))
    if not valid_reference:
        decode(original,reference,rate)
    files=[reference,*audio.tracks]
    duration=sf.info(reference).duration
    if abs(duration-audio.frames/rate)>1.0:
        raise ValueError("The band has a different duration from the original recording.")
    send(progress="Matching levels on the unchanged band")
    levels,matched=gains(files)
    # Use identical loudness settings for both versions, allowing for
    # the peak margin already applied in the generated performance.
    levels[1]=min(levels[1],audio.gain)
    marks,windows,lengths=[],[],[]
    for i in data["bars"]:
        bar=base["bars"][i]
        a=sm.seconds(base,bar["at"])
        b=min(duration,sm.seconds(base,bar["at"]+bar["dur"]))
        if b<=a:continue
        start=max(0.,a-.4)
        marks.append([start,f"Bar {bar['number']}"])
        windows.append([a,b])
        lengths.append(min(b+.65,duration)-start)
    layers=[]
    prior=[]
    for k,ranges in data["intervals"].items():
        index=files.index(audio.files[k])
        layers.append([index,str(folder/(k+".wav")),ranges])
        prior.append([index,str(files[index])])
    info=dict(parts=[p.stem for p in audio.tracks],markers=marks,edit_ranges=windows,edit_lengths=lengths,
              before_parts=prior,band_layers=layers,tracked_parts=list(map(str,audio.tracks)),
              wave=waveform(reference),duration=duration,levels=levels,matched=matched,
              band={k:data[k] for k in ("vocals","edits","parts","min_edit_gain")})
    sm.atomic(meta,info)
    return files,info


class Device:
    """One local SDL queue shared by every part, including the original."""

    class Spec(c.Structure):
        _fields_ = [
            ("freq", c.c_int),
            ("format", c.c_uint16),
            ("channels", c.c_uint8),
            ("silence", c.c_uint8),
            ("samples", c.c_uint16),
            ("padding", c.c_uint16),
            ("size", c.c_uint32),
            ("callback", c.c_void_p),
            ("userdata", c.c_void_p),
        ]

    def __init__(self, rate=RATE):
        s = self.s = c.CDLL(str(engine.APP / "env/SDL2.dll") if host.WINDOWS else "libSDL2-2.0.so.0")
        s.SDL_GetError.restype = c.c_char_p
        s.SDL_OpenAudioDevice.argtypes = [
            c.c_char_p,
            c.c_int,
            c.POINTER(self.Spec),
            c.c_void_p,
            c.c_int,
        ]
        s.SDL_OpenAudioDevice.restype = c.c_uint32
        s.SDL_QueueAudio.argtypes = [c.c_uint32, c.c_void_p, c.c_uint32]
        if s.SDL_InitSubSystem(0x10):
            self.fail()
        wanted = self.Spec(rate, 0x8120, 2, 0, BLOCK)
        self.id = s.SDL_OpenAudioDevice(None, 0, c.byref(wanted), None, 0)
        if not self.id:
            self.fail()
        s.SDL_PauseAudioDevice(self.id, 0)

    def fail(self):
        raise RuntimeError("Audio device: " + self.s.SDL_GetError().decode(errors="replace"))

    def write(self, block):
        if self.s.SDL_QueueAudio(self.id, block.ctypes.data, block.nbytes):
            self.fail()

    def queued(self):
        return self.s.SDL_GetQueuedAudioSize(self.id) // FRAME

    def clear(self):
        self.s.SDL_ClearQueuedAudio(self.id)

    def close(self):
        self.s.SDL_CloseAudioDevice(self.id)
        self.s.SDL_QuitSubSystem(0x10)


class Mix:
    def __init__(self, files, info):
        self.before = [index for index,_ in info.get("before_parts",[])]
        self.files = [sf.SoundFile(f) for f in list(files)+[p for _,p in info.get("before_parts",[])]]
        self.layers={}
        if info.get("band_layers"):
            from sheet_band_audio import Layer
            self.layers={i:Layer(path,ranges) for i,path,ranges in info["band_layers"]}
        self.rate = self.files[0].samplerate
        self.end = len(self.files[0])
        self.frame = 0
        self.levels = info["levels"]
        self.loop = None
        self.playing = False
        self.device = None
        self.target = np.zeros(len(self.files), dtype="float32")
        self.target[0] = self.levels[0]
        self.last = self.target.copy()
        self.clip = info.get("clip", False)
        self.ramp_start = None
        self.ramp_position = 0
        self.ramp_length = max(1, round(0.074 * self.rate))

    def levels_for(self, blend, faders, before=False):
        levels = [(1 - blend) * self.levels[0]] + [blend * self.levels[1] * v for v in faders]
        for idx in self.before:
            levels.append(levels[idx] if before else 0.)
            if before:
                levels[idx] = 0.
        return np.asarray(levels, dtype="float32")

    def position(self):
        pos = self.frame - (self.device.queued() if self.device else 0)
        if self.loop and pos < self.loop[0]:
            pos += self.loop[1] - self.loop[0]
        return max(0, pos)

    def locate(self, frame):
        self.frame = max(0, min(self.end, frame))
        if self.device:
            self.device.clear()
        for f in self.files:
            f.seek(min(len(f), self.frame))

    def command(self, msg):
        if "blend" in msg or ("controls" in msg and hasattr(self, "tuner")):
            if "controls" in msg and hasattr(self, "tuner"):
                levels, amount = self.tuner.trims(msg["controls"], msg.get("solo"), msg.get("bypass"))
                target = np.asarray(levels, dtype="float32") * float(np.clip(msg.get("trim", 1.0), 0.0, 1.0))
                send(amount=amount)
            else:
                target = self.levels_for(msg["blend"], msg["faders"], msg.get("before",False))
            if self.clip and self.playing and not np.array_equal(target, self.target):
                self.ramp_start = self.last.copy()
                self.ramp_position = 0
            self.target = target
        if "seek" in msg or "loop" in msg or "play" in msg:
            frame = round(msg["seek"] * self.rate) if "seek" in msg else self.position()
            if "loop" in msg:
                self.loop = None
                if msg["loop"] is not None:
                    size = max(round(.1 * self.rate), round(msg.get("loop_seconds",8) * self.rate))
                    start = max(0, min(self.end - size, round(msg["loop"] * self.rate)))
                    self.loop = start, min(self.end, start + size)
            if "play" in msg:
                self.playing = msg["play"]
            if self.playing and frame >= self.end:
                frame = 0
            if self.loop and not self.loop[0] <= frame < self.loop[1]:
                frame = self.loop[0]
            self.locate(frame)
            if self.playing and self.device is None:
                self.device = Device(self.rate)
        if not self.playing:
            self.last = self.target.copy()
            self.ramp_start = None

    def block(self, count):
        """One playback clock. Crossfade synchronized clips with constant total gain."""
        output = np.zeros((count, 2), dtype="float32")
        ramp = self.ramp_start
        if ramp is not None and count:
            pos = np.arange(1, count + 1, dtype="float32") + self.ramp_position
            fade = .5 - .5 * np.cos(np.pi * np.minimum(1., pos / self.ramp_length))
            self.ramp_position += count
            self.last = ramp + (self.target - ramp) * fade[-1]
            if self.ramp_position >= self.ramp_length:
                self.last = self.target.copy()
                self.ramp_start = None
        for i,(f, a, b) in enumerate(zip(self.files, self.last if ramp is None else ramp, self.target)):
            x = f.read(count, dtype="float32", always_2d=True)
            if not len(x) or (a == 0 and b == 0):
                continue
            if i in self.layers:
                self.layers[i].apply(x,self.frame)
            if a == b:
                gain = b
            elif ramp is not None:
                gain = (a + (b - a) * fade[:len(x)])[:, None]
            else:
                gain = np.linspace(a, b, len(x), dtype="float32")[:, None]
            output[: len(x)] += x * gain
        if self.loop or (self.clip and self.playing):
            # The edit window can end anywhere in a held note. Soften the
            # wrap in the monitor only, without skipping any clock frames.
            left, right = self.loop or (0, self.end)
            if self.clip:
                span = min(round((.036 if self.loop else .067) * self.rate), (right-left)//12)
            else:
                span = min(round(.004 * self.rate), (right-left)//2)
            if span > 0 and (self.frame < left+span or self.frame+count > right-span):
                position = self.frame + np.arange(count)
                distance = np.minimum(position-left, right-position-1)
                edge = np.sin(np.clip(distance/span, 0., 1.) * np.pi/2)**2
                output *= edge[:, None]
        if ramp is None:
            self.last = self.target.copy()
        self.frame += count
        return np.clip(output, -1, 1, out=output)

    def pump(self):
        if not self.playing:
            return
        while self.device.queued() < 3 * BLOCK:
            left = (self.loop[1] if self.loop else self.end) - self.frame
            if left <= 0:
                if self.loop:
                    self.frame = self.loop[0]
                    for f in self.files:
                        f.seek(min(self.frame, len(f)))
                    continue
                if not self.device.queued():
                    self.playing = False
                break
            self.device.write(self.block(min(left, BLOCK)))

    def close(self):
        if self.device:
            self.device.close()
        for layer in self.layers.values():
            layer.close()
        for f in self.files:
            f.close()


def clip_sources(sizes, source):
    """Unpublished stereo previews arrive over a private pipe, never a temp song."""
    import io

    if not isinstance(sizes, list) or not 2 <= len(sizes) <= 16:
        raise ValueError("Choose synchronized comparison tracks.")
    if any(type(size) is not int or not 44 <= size <= 8 * 1024**2 for size in sizes) or sum(sizes) > 64 * 1024**2:
        raise ValueError("Invalid preview size.")
    files = []
    length = None
    for size in sizes:
        data = source.read(size)
        if len(data) != size:
            raise ValueError("The clip was interrupted.")
        stream = io.BytesIO(data)
        desc = sf.info(stream)
        if (desc.format, desc.subtype, desc.samplerate, desc.channels) != ("WAV","PCM_16",44100,2):
            raise ValueError("The preview needs 44.1 kHz stereo WAV audio.")
        if desc.frames < 1 or (length is not None and length != desc.frames):
            raise ValueError("The clip tracks have different lengths.")
        length = desc.frames
        stream.seek(0)
        files.append(stream)
    return files, dict(levels=[1.,1.], frames=length, clip=True)


def main():
    if sys.argv[1:2] == ["--voice-controls"]:
        from word_fine import Monitor
        opts = json.loads(sys.argv[2])
        clips, info = clip_sources(opts["sizes"], sys.stdin.buffer)
        tuner = Monitor(clips, opts["limits"], opts["gain"])
        return serve(tuner.files, info, tuner=tuner)

    if sys.argv[1:2] == ["--clip"]:
        files, info = clip_sources(json.loads(sys.argv[2]), sys.stdin.buffer)
        return serve(files, info)

    original, midi, folder = map(Path, sys.argv[1:4])
    mode = sys.argv[4] if len(sys.argv) > 4 else "midi"
    if mode not in ("stems","performance","midi","sheet","played","band") and not word_edits.EDIT.fullmatch(mode):
        raise ValueError("Unknown mix source")
    folder = folder / mode
    folder.mkdir(exist_ok=True)
    if mode in ("stems", "performance"):
        files, info = prepare_stems(original, midi, folder, performance=mode == "performance")
    elif mode == "midi":
        files, info = prepare(original, midi, folder)
    elif mode == "sheet":
        files, info = prepare_sheet(original,folder)
    elif mode == "played":
        files, info = prepare_played(original,midi.parent,folder)
    elif mode == "band":
        files, info = prepare_band(original,midi.parent,folder)
    elif word_edits.EDIT.fullmatch(mode):
        files, info = prepare_stems(original,midi,folder,edit=mode)
    else:
        raise ValueError("Unknown mix source")
    serve(files, info)


def serve(files, info, *, tuner=None):
    import time
    if host.WINDOWS:
        from windows_worker import pipe_ready
    else:
        def pipe_ready(playing):
            return select.select([0], [], [], 0.006 if playing else None)[0]

    mix = Mix(files, info)
    if tuner is not None:
        mix.tuner = tuner
    send(ready=info)
    pending = b""
    next_tick = 0
    try:
        while True:
            if pipe_ready(mix.playing):
                data = os.read(0, 65536)
                if not data:
                    break
                lines = (pending + data).split(b"\n")
                pending = lines.pop()
                for line in lines:
                    msg = json.loads(line)
                    if msg.get("close"):
                        return
                    mix.command(msg)
                next_tick = 0
            active = mix.playing
            mix.pump()
            if time.monotonic() >= next_tick or active != mix.playing:
                send(position=mix.position() / mix.rate, playing=mix.playing)
                next_tick = time.monotonic() + 0.055
    finally:
        mix.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        send(error=str(e) or type(e).__name__)
        sys.exit(1)
