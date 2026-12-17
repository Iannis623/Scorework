"""One isolated offline job. All model paths are local. Only completed runs are published."""

from pathlib import Path
import tempfile, json, os, sys, shutil, subprocess as sp, traceback, re
import xml.etree.ElementTree as ET


def offline_worker():
    """Block IPv4 and IPv6 sockets in this Linux worker and its children only."""
    import ctypes as c
    import errno
    import socket

    class Compare(c.Structure):
        _fields_ = [('arg', c.c_uint), ('op', c.c_int),
                    ('datum_a', c.c_uint64), ('datum_b', c.c_uint64)]

    lib = c.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [c.c_uint32]
    lib.seccomp_init.restype = c.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [c.c_char_p]
    lib.seccomp_rule_add_array.argtypes = [
        c.c_void_p, c.c_uint32, c.c_int, c.c_uint, c.POINTER(Compare)]
    lib.seccomp_load.argtypes = [c.c_void_p]
    lib.seccomp_release.argtypes = [c.c_void_p]
    lib.seccomp_release.restype = None
    ctx = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError("Cannot create the offline processing filter.")
    try:
        syscall = lib.seccomp_syscall_resolve_name(b"socket")
        for family in (socket.AF_INET, socket.AF_INET6):
            eq = Compare(0, 4, family, 0)  # SCMP_CMP_EQ
            if lib.seccomp_rule_add_array(ctx, 0x50000 | errno.EPERM, syscall, 1, c.byref(eq)):
                raise RuntimeError("Cannot configure the offline processing filter.")
        if lib.seccomp_load(ctx):
            raise RuntimeError("Cannot activate the offline processing filter.")
    finally:
        lib.seccomp_release(ctx)


offline_worker()
APP = Path.home() / ".local/share/scorework"
SAGE = Path.home() / ".local/share/sheetsage2"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "scorework"
os.environ.update(
    HF_HUB_OFFLINE="1",
    HF_HUB_DISABLE_TELEMETRY="1",
    TORCH_HOME=str(CACHE / "torch"),
    OMP_NUM_THREADS="6",
    OPENBLAS_NUM_THREADS="1",
    MPLCONFIGDIR=str(CACHE / "mpl"),
    NUMBA_CACHE_DIR=str(CACHE / "numba"),
    MUSIC21_NO_USER_CONFIG="1",
)
import numpy as np
import soundfile as sf
import mido


def tell(pct, label, **extra):
    print("@" + json.dumps(dict(progress=pct, label=label, **extra)), flush=True)


def call(args, cwd=None):
    r = sp.run(
        args,
        cwd=cwd,
        stdin=sp.DEVNULL,
        stdout=sp.PIPE,
        stderr=sp.STDOUT,
        text=True,
        errors="replace",
    )
    if r.returncode:
        raise RuntimeError(r.stdout.strip()[-900:] or f"{args[0]} returned {r.returncode}")
    return r.stdout.strip()


def ff(src, path, sr=44100):
    call(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-i",
            src,
            "-map",
            "0:a:0",
            "-vn",
            "-ar",
            str(sr),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            path,
        ]
    )


def split(wav, target, out, shifts=0):
    import torch
    from demucs.pretrained import get_model
    from demucs.apply import apply_model

    m = get_model("5c90dfd2", repo=APP / "models/stems")
    a, sr = sf.read(wav, dtype="float32", always_2d=True)
    t = torch.from_numpy(a.T.copy())
    avg = t.mean(0)
    std = avg.std().clamp(min=1e-6)
    if len(avg) < 1000:
        raise ValueError("The recording is too short to separate.")
    with torch.inference_mode():
        tracks = apply_model(
            m,
            ((t - avg.mean()) / std)[None],
            device="cpu",
            shifts=shifts,
            overlap=0.25,
            progress=False,
        )[0]
    for name, b in zip(m.sources, tracks):
        if target in ("all", name):
            data = (b * std + avg.mean()).numpy().T
            sf.write(
                out / (name + ".flac"),
                data / max(1.0, abs(data).max() * 1.01),
                sr,
                subtype="PCM_24",
            )
    return out / (target + ".flac")


def pdf(xml, dest, pedals=False):
    import verovio, cairosvg, pymupdf

    root = ET.parse(xml).getroot()
    # Do not depend on SMuFL text fonts in Cairo. Leave source MusicXML untouched.
    for measure in root.findall(".//measure"):
        for d in measure.findall("direction"):
            if not pedals and d.find(".//pedal") is not None:
                measure.remove(d)
                continue
            for typ in d.findall("direction-type"):
                met = typ.find("metronome")
                if met is None:
                    continue
                pace = met.findtext("per-minute", "")
                unit = met.findtext("beat-unit", "quarter")
                if met.find("beat-unit-dot") is not None:
                    unit = "dotted " + unit
                typ.remove(met)
                ET.SubElement(typ, "words", {"font-size": "10"}).text = f"{unit.title()} = {pace}"
    tk = verovio.toolkit()
    tk.setOptions(
        dict(
            pageWidth=2100,
            pageHeight=2970,
            scale=40,
            adjustPageHeight=False,
            breaks="auto",
            footer="none",
            header="auto",
            spacingStaff=9,
            spacingSystem=9,
            pageMarginLeft=110,
            pageMarginRight=110,
            pageMarginTop=105,
            pageMarginBottom=120,
        )
    )
    if not tk.loadData(ET.tostring(root, encoding="unicode")) or not tk.getPageCount():
        raise ValueError("No engraved pages were returned.")
    # Try a slightly smaller staff size when only a few measures spill over.
    pages = tk.getPageCount()
    if pages > 1 and tk.renderToSVG(pages).count('class="measure"') <= 6:
        for width in (2140, 2180, 2100):
            tk.setOptions(dict(pageWidth=width, pageHeight=round(width * 2970 / 2100)))
            if tk.loadData(ET.tostring(root, encoding="unicode")) and 0 < tk.getPageCount() < pages:
                break
        if not tk.getPageCount():
            raise ValueError("No engraved pages were returned.")
    doc = pymupdf.open()
    for i in range(1, tk.getPageCount() + 1):
        svg = tk.renderToSVG(i)
        with pymupdf.open(stream=cairosvg.svg2pdf(bytestring=svg.encode()), filetype="pdf") as page:
            p = doc.new_page(width=595, height=842)
            p.show_pdf_page(p.rect, page, 0)
            p.insert_textbox(
                (42, 816, 553, 838),
                f"{i}  /  {tk.getPageCount()}",
                fontsize=9,
                align=1,
                color=(0.32,) * 3,
            )
    doc.set_metadata(
        {"title": root.findtext(".//work-title", "Score"), "creator": "Scorework · Verovio"}
    )
    doc.save(dest, garbage=4, deflate=True)
    doc.close()


def synth(mid, path, channel=None):
    from tinysoundfont import Synth

    rate = 32000
    synth = Synth(samplerate=rate, gain=-9)
    synth.sfload(str(APP / "models/TimGM6mb.sf2"))
    for i in range(16):
        synth.program_change(i, 0, is_drums=(i == 9))
    time = 0
    last = 0
    with sf.SoundFile(path, "w", rate, 2, subtype="PCM_16") as dst:

        def fill(count):
            while count > 0:
                n = min(count, rate * 2)
                dst.write(np.frombuffer(synth.generate(n), dtype="float32").reshape(-1, 2))
                count -= n

        for e in mido.MidiFile(mid):
            time += e.time
            if time > 14400:
                raise ValueError("Playback preview exceeds four hours.")
            if e.is_meta:
                continue
            at = round(time * rate)
            fill(at - last)
            last = at
            if channel is not None and getattr(e, "channel", None) != channel:
                continue
            if e.type == "note_on" and e.velocity:
                synth.noteon(e.channel, e.note, e.velocity)
            elif e.type in ("note_off", "note_on"):
                synth.noteoff(e.channel, e.note)
            elif e.type == "control_change":
                synth.control_change(e.channel, e.control, e.value)
            elif e.type == "pitchwheel":
                synth.pitchbend(e.channel, e.pitch + 8192)
            elif e.type == "program_change":
                synth.program_change(e.channel, e.program, is_drums=e.channel == 9)
        fill(rate * 2)


def scoregrid(raw, dest, title, opts):
    import pandas as pd
    from duet.score import Score
    from duet.midi import read_performance_midi
    from duet.engraving import write_readable_musicxml
    from duet.codec import Codec
    from duet.export import write_listening_midi

    with np.load(raw / "score.npz", allow_pickle=False) as z:
        score = Score(**{k: z[k] for k in Score.__annotations__})
    meter = opts.get("meter", "Auto")
    scale = float(opts.get("scale", 1))
    pickup = float(opts.get("pickup", 0))
    cfg = dict(hand_span=int(opts.get("span", 14)))
    data = read_performance_midi(raw / "performance.mid")
    manual = meter != "Auto" or scale != 1 or pickup != 0
    from autogrid import automatic_grid, held_inner_voices, held_final_chord
    inferred = None
    if not manual and opts.get("refine", True) and opts.get("auto_grid", True):
        inferred = automatic_grid(score, data)
        if inferred:
            inferred["original_meter"] = str(score.meters[0])
            meter, scale, pickup = inferred["meter"], inferred["scale"], inferred["pickup"]
    rebar = manual or bool(inferred)
    signature = meter if meter != "Auto" else str(score.meters[0])
    score.notes[:, 1:3] *= scale
    from refine import refine, mark_score, listening_notes, dynamics, DYNAMICS
    opening = opts.get("opening", "Auto")
    short, slurs = set(), []
    changes = None
    if (opts.get("refine", True) and signature in ("2/4", "3/4", "4/4")
            and (meter != "Auto" or len(set(score.meters)) == 1)):
        # Use the inferred downbeat in a uniform automatic meter.
        bar_length = int(signature.split("/")[0])
        origin = pickup if rebar else float(score.bar_starts[0])
        if not rebar and len(score.bar_starts)>1:
            origin = float(score.bar_starts[1]) % bar_length
        from expression import correct_boundary
        repairs = correct_boundary(score, data) if not rebar else []
        inner = []
        if opts.get("bass_voices", True):
            inner = held_inner_voices(score.notes, data, bar_length, origin, cfg["hand_span"])
        final = False
        if inferred and scale < 1:
            final = held_final_chord(score.notes, data, bar_length, origin)
        changes, short, slurs = refine(
            score.notes, data, rebar, signature, origin, bass=opts.get("bass_voices", True)
        )
        changes['boundary_repairs'] = repairs
        changes['inner_voices'] = inner
        changes['staff_moves'] += sum(e["staff_moves"] for e in inner)
        if inferred:
            changes['automatic_grid'] = inferred
            changes['sustained_final_chord'] = final
        cfg.update(extend_by_hold=False, rest_fill_max=0)
    if rebar:
        if meter == "Auto":
            meter = str(score.meters[0])
        num, den = map(int, meter.split("/"))
        bar = num * 4 / den
        if not 0 <= pickup < bar:
            raise ValueError("The pickup must be shorter than a full measure.")
        end = float(np.max(score.notes[:, 1] + score.notes[:, 2]))
        starts = np.arange(pickup, max(pickup + 0.01, end - 1e-6), bar)
        if pickup:
            starts = np.r_[0.0, starts]
        key_positions = starts.copy()
        if changes:
            for edit in sorted(changes["beat_changes"], key=lambda e: e["at"]):
                key_positions[key_positions >= edit["at"] + edit["change"]] -= edit["change"]
        score.keys = score.keys[
            np.maximum(0, np.searchsorted(score.bar_starts * scale, key_positions, side="right") - 1)
        ]
        score.bar_starts = starts
        score.bar_lengths = np.diff(np.r_[starts, starts[-1] + bar])
        score.meters = [meter] * len(starts)
        cfg.update(grid_count_fix=False, half_bar_shift=False, snap_bar_lines=False)
    frames = pd.read_csv(raw / "frames.csv")
    from phrasing import independent_voices
    with independent_voices(changes, score.notes):
        info = write_readable_musicxml(
            score, data, frames, dest / "Piano.musicxml", title=title, cfg=cfg
        )["summary"]
    engraved = None
    trill_map = {}
    if changes is not None or opening in DYNAMICS:
        performed = (score.notes, data) if opts.get("ornaments", True) else None
        engraved = mark_score(dest / "Piano.musicxml", opening, changes, short, slurs, performed, trill_map)
    if changes is not None:
        playback = listening_notes(engraved, trill_map)
        if len(playback):
            score.notes = playback
        (dest / "Refinements.json").write_text(json.dumps(changes, indent=2))
    write_listening_midi(Codec(), score, dest / "Score.mid")
    scoremid = mido.MidiFile(dest / "Score.mid")
    tempo = float(
        np.clip(
            60
            * max(0.5, score.notes[:, 1].max())
            / max(1, max(data["ref_onset"]) - min(data["ref_onset"])),
            20,
            420,
        )
    )
    for msg in scoremid.tracks[0]:
        if msg.type == "set_tempo":
            msg.tempo = mido.bpm2tempo(tempo)
    if engraved is not None:
        dynamics(scoremid, engraved)
    scoremid.save(dest / "Score.mid")
    return info


def piano(audio, out, title, opts, is_midi):
    import torch

    torch.set_num_threads(6)
    raw = out / ".piano"
    previous = opts.get("reuse")
    if previous:
        tell(38, "Reusing the saved piano performance")
        raw.mkdir()
        for f in ("performance.mid", "score.npz", "frames.csv"):
            shutil.copyfile(Path(previous) / ".piano" / f, raw / f)
    else:
        if is_midi:
            shutil.copyfile(audio, out / "Performance.mid")
        else:
            tell(25, "Transkun  ·  Listening for notes and pedal")
            from duet.audio import audio_to_midi

            audio_to_midi(audio, out / "Performance.mid")
        tell(52, "DuET  ·  Estimating meter and hand assignments")
        from duet import DuET

        model = DuET.from_pretrained(str(APP / "models/duet"), device="cpu", local_files_only=True)
        model.transcribe(
            out / "Performance.mid",
            raw,
            title=title,
            progress=lambda d: tell(
                58 + min(12, d["index"]), "DuET  ·  Scoring section " + str(d["index"] + 1)
            ),
        )
        shutil.copyfile(out / "Performance.mid", raw / "performance.mid")
        for f in raw.iterdir():
            if f.name not in ("performance.mid", "score.npz", "frames.csv"):
                f.unlink()
    if previous:
        shutil.copyfile(raw / "performance.mid", out / "Performance.mid")
        stem = opts.get("stem")
        if (
            stem in ["piano", "guitar", "bass", "other", "vocals"]
            and (Path(previous) / (stem + ".flac")).exists()
        ):
            shutil.copyfile(Path(previous) / (stem + ".flac"), out / (stem + ".flac"))
    tell(72, "Setting the piano staves")
    info = scoregrid(raw, out, title, opts)
    return dict(notes=int(info["input_notes"]), meter=info["meter"], bars=int(info["bars"]))


def instrument(wav, out, title, opts):
    import logging

    logging.disable(logging.WARNING)
    import onnxruntime
    onnxruntime.disable_telemetry_events()
    from basic_pitch.inference import predict
    import librosa
    from music21 import stream, meter, note, chord, tempo, metadata, clef, key

    tell(32, "Basic Pitch  ·  Finding pitches")
    bpm = opts.get("bpm", 0)
    if not bpm:
        y, sr = librosa.load(wav, sr=22050, duration=120)
        bpm = float(np.atleast_1d(librosa.beat.beat_track(y=y, sr=sr)[0])[0]) or 120
    th = opts.get("threshold", 50) / 100
    _, midi, events = predict(
        str(wav),
        onset_threshold=th,
        frame_threshold=max(0.1, th * 0.6),
        minimum_note_length=opts.get("min_ms", 110),
        midi_tempo=bpm,
    )
    if not events:
        raise ValueError("No notes found. Try a lower threshold or choose the full mix.")
    midi.write(str(out / "Performance.mid"))
    tell(65, "Grouping notes into measures")
    sig = opts.get("inst_meter", "4/4")
    grid = opts.get("grid", 4)
    st = stream.Score()
    st.metadata = metadata.Metadata()
    st.metadata.title = title
    p = stream.Part()
    p.insert(0, meter.TimeSignature(sig))
    p.insert(0, tempo.MetronomeMark(number=int(round(bpm))))
    groups = {}
    for s, e, n, *_ in events:
        pos = round(s * bpm / 60 * grid)
        groups.setdefault(pos, []).append((int(n), max(1, round((e - s) * bpm / 60 * grid))))
    positions = sorted(groups)
    for i, pos in enumerate(positions):
        vals = groups[pos]
        dur = max(1, round(np.median([d for _, d in vals])))
        if i + 1 < len(positions):
            dur = min(dur, positions[i + 1] - pos)
        pitches = sorted(set(n for n, d in vals))
        obj = chord.Chord(pitches) if len(pitches) > 1 else note.Note(pitches[0])
        obj.duration.quarterLength = dur / grid
        p.insert(pos / grid, obj)
    p.insert(0, clef.bestClef(p))
    p.insert(0, key.KeySignature(p.analyze("key").sharps))
    p.makeRests(fillGaps=True, inPlace=True)
    st.insert(0, p)
    st.write("musicxml", fp=str(out / "Instrument.musicxml"))
    st.write("midi", fp=str(out / "Score.mid"))
    return dict(notes=len(events), meter=sig, bpm=round(bpm))


def lead(audio, out, opts):
    answer = call(
        [SAGE / "sheetsage2", "--backend", opts.get("backend", "auto"), "-o", out / ".lead", audio]
    )
    result = Path(answer.splitlines()[-1])
    for f in result.iterdir():
        if f.suffix in (".abc", ".pdf", ".mid"):
            shutil.move(f, out / ("Lead sheet" + f.suffix))
    shutil.rmtree(out / ".lead")
    if not (out / "Lead sheet.mid").is_file():
        raise ValueError("SheetSage2 did not produce MIDI.")
    text = (out / "Lead sheet.abc").read_text()
    sig = re.search(r"^M:(.*)", text, re.M)
    return dict(
        meter=sig[1] if sig else "",
        notes=sum(
            m.type == "note_on" and m.velocity > 0 for m in mido.MidiFile(out / "Lead sheet.mid")
        ),
    )


def process(opts):
    if opts["mode"] == "Resing":
        import resing
        return resing.render(opts,sys.modules[__name__])
    if opts["mode"] == "LyricEdit":
        import lyric_edit
        return lyric_edit.render(opts,sys.modules[__name__])
    if opts["mode"] == "Generate":
        import performance
        return performance.generate(opts, sys.modules[__name__])
    if opts["mode"]=="Song" and opts.get("stem","mix")=="mix" and opts.get("full_stereo"):
        # Publish transcription before synthesis so a cancelled reconstruction
        # can be resumed from the session without repeating separation or ASR.
        def first(p,label,**extra):
            tell(round(.3*p),label,**extra)
        def second(p,label,**extra):
            tell(30+round(.7*p),label,**extra)
        folder,warnings=transcribe(dict(opts,keep_parts=True),first)
        try:
            import performance
            request=dict(opts,mode="Generate",session=str(folder),fresh_lyrics=False,
                         guitar="partials",singer="rvc_ref")
            return performance.generate(request,sys.modules[__name__],second,warnings)
        except Exception as exc:
            traceback.print_exc()
            tell(100,"Transcription saved",result=str(folder),
                 warnings=[*warnings, "Full stereo reconstruction stopped. "+str(exc)])
            return
    folder,warnings=transcribe(opts,tell)
    tell(100,"Ready",result=str(folder),warnings=warnings)


def transcribe(opts,tell):
    src = Path(opts["source"]).resolve()
    mode = opts["mode"]
    title = src.stem
    stem = opts.get("stem", "mix")
    is_midi = src.suffix.lower() in (".mid", ".midi")
    if not src.is_file() and not opts.get("reuse"):
        raise ValueError("Source file is missing.")
    if is_midi and mode != "Piano":
        raise ValueError("Choose Piano mode for performance MIDI files.")
    parent = Path(opts["output"]).expanduser().resolve()
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".scorework-", dir=parent) as tmp:
        tmp = Path(tmp)
        out = tmp / "result"
        out.mkdir()
        warnings = []
        info = {}
        audio = src
        if mode == "Stems":
            stem = "all"
        if not is_midi and not opts.get("reuse") and (stem != "mix" or mode != "Song"):
            tell(4, "Decoding with FFmpeg")
            audio = tmp / "input.wav"
            ff(src, audio)
            if stem != "mix":
                tell(11, "Demucs  ·  Separating six parts")
                audio = split(audio, stem, out, opts.get("quality", 0))
        if mode == "Song":
            if stem == "mix":
                opts.setdefault("keep_parts", True)
            tell(19, "SheetSage2  ·  Listening for melody and chords")
            try:
                info = lead(audio, out, opts)
            except Exception as exc:
                if not opts.get("full_stereo") or stem!="mix":
                    raise
                warnings.append("Continuing with isolated tracks. Lead sheet unavailable. "+str(exc))
            if stem == "mix" and (
                any(opts.get(k, True) for k in ("song_lead", "lyrics", "song_timing"))
                or opts.get("keep_parts")
            ):
                try:
                    import song

                    tell(32, "Demucs  ·  Separating the band and voice")
                    parts = tmp / "parts"
                    parts.mkdir()
                    wav = tmp / "song.wav"
                    ff(src, wav)
                    split(wav, "all", parts)
                    if opts["keep_parts"]:
                        import stem_audio

                        for path in stem_audio.files(parts):
                            shutil.copyfile(path, out / path.name)
                    if (out/"Lead sheet.abc").is_file() and any(opts.get(k, True) for k in ("song_lead", "lyrics", "song_timing")):
                        song.enhance(
                            out,
                            parts,
                            title,
                            opts,
                            info,
                            warnings,
                            APP,
                            SAGE / "runtime",
                            call,
                            tell,
                        )
                except Exception as e:
                    warnings.append(
                        "Song enhancement failed. Original lead sheet retained. " + str(e)
                    )
        if mode in ("Instrument", "Piano"):
            try:
                if mode == "Piano":
                    info = piano(audio, out, title, opts, is_midi)
                if mode == "Instrument":
                    info = instrument(audio, out, title, opts)
            except Exception as e:
                if not (out / "Performance.mid").is_file():
                    raise
                if is_midi and not (out / ".piano/score.npz").exists():
                    raise
                warnings.append("Saved performance MIDI. Score generation failed: " + str(e))
            if (out / (mode + ".musicxml")).exists():
                tell(78, "Verovio  ·  Engraving the score")
                try:
                    pdf(
                        out / (mode + ".musicxml"), out / (mode + ".pdf"), opts.get("pedals", False)
                    )
                except Exception as e:
                    warnings.append("PDF export: " + str(e))
            if opts.get("companion") and not is_midi:
                tell(84, "SheetSage2  ·  Making a companion lead sheet")
                try:
                    lead(src, out, opts)
                except Exception as e:
                    warnings.append("Companion: " + str(e))
        if mode in ("Song", "Stems"):
            import stem_audio

            if stem_audio.complete(out):
                tell(92, "Mixing the six separated tracks")
                try:
                    combined = tmp / stem_audio.MIX_FILE
                    stem_audio.render(out, combined)
                    combined.replace(out / stem_audio.MIX_FILE)
                except Exception as e:
                    warnings.append("Stem mix export: " + str(e))
        if mode != "Stems":
            tell(94, "Synthesizing playback")
            for mid in sorted(out.glob("*.mid")):
                try:
                    synth(mid, mid.with_suffix(".flac"))
                except Exception as e:
                    warnings.append("Preview: " + str(e))
        data = dict(
            options={k: v for k, v in opts.items() if k != "reuse"}, summary=info, warnings=warnings
        )
        (out / "Session.json").write_text(json.dumps(data, indent=2, ensure_ascii=False))
        base = (
            (title.strip(" .") or "Recording").encode()[:176].decode(errors="ignore") + " · " + mode
        )
        dest = parent / base
        i = 1
        while dest.exists() or dest.is_symlink():
            i += 1
            dest = parent / (base + f" ({i})")
        out.rename(dest)
        return dest, warnings


if __name__ == "__main__":
    import signal

    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        process(json.loads(sys.argv[1]))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as e:
        traceback.print_exc()
        tell(-1, "Unable to finish", error=str(e) or type(e).__name__)
        sys.exit(1)
