"""Finish Scorework's virtual band and voice guides as a continuous stereo take."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import math
import os
import threading
import shutil
import numpy as np
import soundfile as sf
from band_render import LABELS, RATE
import stem_audio as st
import stereo_dsp as dsp

# The joint projection, EQ and limiter operate in bounded chunks. Offset each
# block by a common multiple of the STFT hops and envelope integration periods.
SECTION = 4 * 225792
HALO = 61440
FADE = 6144
STEM_BLOCK = 10 * RATE
MP3 = Path(st.GENERATED_MIX).with_suffix(".mp3").name


def read(f, a, b):
    f.seek(a)
    x = f.read(b - a, dtype="float32", always_2d=True)
    if x.shape != (b - a, 2) or not np.isfinite(x).all():
        raise ValueError(
            f"Invalid or truncated stereo track at {a / RATE:.2f} seconds."
        )
    return x


def reader(stack, path):
    return stack.enter_context(sf.SoundFile(path))


def floats(path, channels=2):
    return sf.SoundFile(path, "w", RATE, channels, format="RF64", subtype="FLOAT")


def decode(src, dest, call):
    call(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-protocol_whitelist",
            "file",
            "-i",
            src,
            "-map",
            "0:a:0",
            "-vn",
            "-ac",
            "2",
            "-ar",
            str(RATE),
            "-c:a",
            "pcm_f32le",
            "-rf64",
            "auto",
            dest,
        ]
    )


def calibration(inputs, reference, frames):
    """Undo relative peak normalization by fitting scalar levels, never samples."""
    gram = np.zeros((len(inputs) + 1, len(inputs) + 1), "d")
    for a in range(0, frames, 2 * RATE):
        b = min(a + 2 * RATE, frames)
        block = [read(f, a, b).ravel()[::7] for f in [*inputs, reference]]
        x = np.column_stack(block).astype("d")
        gram += x.T @ x
    if gram[-1, -1] < 1e-10:
        raise ValueError("The recording is silent.")
    of_mix = gram[:-1, -1]
    normal = gram[:-1, :-1]
    corr = of_mix.sum() / np.sqrt(max(normal.sum() * gram[-1, -1], 1e-18))
    if corr < 0.45:
        raise ValueError("The recording no longer matches the separated tracks.")
    ridge = 1.0e-7 * max(1.0, np.trace(normal))
    scales = np.linalg.solve(normal + ridge * np.eye(len(inputs)), of_mix + ridge)
    return dict(zip(st.NAMES, np.clip(scales, 0.45, 1.8).tolist()))


def reference_audio(stems, src, tmp, frames, engine, warnings):
    reference = tmp / "reference.wav"
    with ExitStack() as stack:
        inputs = [reader(stack, f) for f in st.files(stems)]
        try:
            if not src.is_file():
                raise ValueError("Original file unavailable.")
            decode(src, reference, engine.call)
            with sf.SoundFile(reference) as track:
                if len(track) != frames:
                    raise ValueError("Recording duration has changed.")
                return reference, calibration(inputs, track, frames), "recording"
        except (ValueError, RuntimeError, OSError) as exc:
            warnings.append(f"Using the six separated tracks for balance. {exc}")
        # A session remains usable when its original file was moved.
        with floats(reference) as track:
            for a in range(0, frames, 2 * RATE):
                track.write(sum(read(f, a, min(a + 2 * RATE, frames)) for f in inputs))
    return reference, dict.fromkeys(st.NAMES, 1.0), "separated tracks"


def label_file(out, kind):
    return out / (LABELS[kind] + ".flac")


def recover(kind, stems, seeds, tmp, frames, notify):
    """Join overlapping sections before writing and measuring the synthesized stem."""
    n, cycles = dsp.SETTINGS[kind]
    rng = np.random.default_rng(72422 + st.NAMES.index(kind))
    fade = 4 * n
    ref_energy = out_energy = 0.0
    with ExitStack() as stack:
        src = reader(stack, stems / (kind + ".flac"))
        guide = reader(stack, label_file(seeds, kind))
        back = label_file(seeds, "backing")
        choir = reader(stack, back) if kind == "vocals" and back.is_file() else None
        dst = stack.enter_context(floats(tmp / (kind + ".wav")))
        pending = None
        for a in range(0, frames, STEM_BLOCK):
            start = max(0, a - fade)
            stop = min(a + STEM_BLOCK + fade, frames)
            x = read(src, start, stop)
            y = read(guide, start, stop)
            if choir is not None:
                y += read(choir, start, stop)
            pair = dsp.project_stereo(x, y, n, cycles, rng)
            if pending is not None:
                count = len(pending)
                angle = np.linspace(0, np.pi / 2, count, dtype="f")[:, None]
                pair[:count] = pending * np.cos(angle) + pair[:count] * np.sin(angle)
            end = (
                a + STEM_BLOCK - fade - start if a + STEM_BLOCK < frames else len(pair)
            )
            pending = pair[end:].copy()
            current = pair[:end]
            if not np.isfinite(current).all():
                raise ValueError(f"Unstable reconstruction of {kind}.")
            ref_energy += np.sum(x[:end] ** 2, dtype="d")
            out_energy += np.sum(current**2, dtype="d")
            dst.write(current)
            notify(kind)
        if dst.tell() != frames:
            raise ValueError("Stem reconstruction length changed.")
    return float(np.clip(np.sqrt(ref_energy / max(out_energy, 1e-15)), 0, 3.0))


def render_stems(stems, seeds, tmp, frames, tell):
    total = math.ceil(frames / STEM_BLOCK) * len(st.NAMES)
    count = 0
    lock = threading.Lock()

    def notify(kind):
        nonlocal count
        with lock:
            count += 1
            tell(
                63 + int(19 * count / total),
                f"Reconstructing {LABELS[kind]}  ·  {count}/{total} sections",
            )

    # Start with the longest jobs. Seeds and RNGs are separate for each part.
    names = sorted(st.NAMES, key=lambda k: -dsp.SETTINGS[k][1])
    with ThreadPoolExecutor(max_workers=min(3, os.cpu_count() or 1)) as pool:
        jobs = {
            k: pool.submit(recover, k, stems, seeds, tmp, frames, notify) for k in names
        }
        return {k: job.result() for k, job in jobs.items()}


def join(stems, seeds, tmp, ref, scale, trim, level, frames, tell):
    """Link the six synthesized parts. Keep the sum exact when splitting harmonies."""
    names = list(st.NAMES)
    backing = label_file(seeds, "backing").is_file()
    if backing:
        names.append("backing")
    peak = 0.0
    with ExitStack() as stack:
        dst = stack.enter_context(floats(tmp / "linked.wav", len(names) * 2))
        source = reader(stack, ref)
        isolated = {k: reader(stack, stems / (k + ".flac")) for k in st.NAMES}
        synth = {k: reader(stack, tmp / (k + ".wav")) for k in st.NAMES}
        guides = (
            [reader(stack, label_file(seeds, k)) for k in ("backing", "vocals")]
            if backing
            else []
        )
        pending = None
        for a in range(0, frames, SECTION):
            tell(
                82 + int(13 * a / frames),
                f"Matching stereo and dynamics  ·  {1 + a // SECTION}/{math.ceil(frames / SECTION)}",
            )
            lo = max(0, a - HALO)
            hi = min(a + SECTION + HALO, frames)
            target = {k: read(f, lo, hi) * scale[k] for k, f in isolated.items()}
            parts = {
                k: read(f, lo, hi) * (scale[k] * trim[k]) for k, f in synth.items()
            }
            guide = [read(f, lo, hi) for f in guides] if guides else None
            linked = dsp.finish(parts, target, read(source, lo, hi), level, guide)
            start = max(0, a - FADE) - lo
            end = min(a + SECTION + FADE, frames) - lo
            block = np.column_stack([linked[k][start:end] for k in names])
            del parts, target, linked, guide
            if pending is not None:
                count = len(pending)
                alpha = np.linspace(0, 1, count, dtype="f")[:, None]
                block[:count] = pending * (1 - alpha) + block[:count] * alpha
            cut = (
                a + SECTION - FADE - lo - start if a + SECTION < frames else len(block)
            )
            pending = block[cut:].copy()
            dst.write(block[:cut])
            peak = max(peak, float(np.max(abs(block[:cut]))))
        if dst.tell() != frames:
            raise ValueError("Master duration changed.")
    return names, max(1.0, peak / 0.965)


def export_parts(tmp, out, names, scale, frames):
    # Quantize the faders before summing so playback and the saved master agree.
    count = 0
    with ExitStack() as stack:
        src = reader(stack, tmp / "linked.wav")
        paths = [label_file(out, k) for k in names]
        sinks = [
            stack.enter_context(sf.SoundFile(f, "w", RATE, 2, subtype="PCM_24"))
            for f in paths
        ]
        for x in src.blocks(65536, dtype="float32"):
            for j, f in enumerate(sinks):
                f.write(x[:, 2 * j : 2 * j + 2] / scale)
            count += len(x)
    if count != frames:
        raise ValueError("Check the lengths of the generated tracks.")
    return st.generated_files(out)


def mixdown(paths, path, gain):
    with ExitStack() as stack:
        inputs = [reader(stack, f) for f in paths]
        output = stack.enter_context(sf.SoundFile(path, "w", RATE, 2, subtype="PCM_24"))
        for x in inputs[0].blocks(65536, dtype="float32"):
            for f in inputs[1:]:
                x += f.read(len(x), dtype="float32")
            output.write(x * gain)


def mp3(engine, master, src, dest, guided, gain_db):
    info = "Scorework local stereo reconstruction. Source spectra with reconstructed phase."
    if guided:
        info += " Guide Vocal: CHiAKi (DiffSinger) v1.8.1 and RVC v2."
    # FFmpeg's libmp3lame wrapper may round a final group of 1–46 samples
    # to 47. The standalone encoder writes exact delay/padding for these tails.
    if 0 < sf.info(master).frames % 1152 < 47 and shutil.which("lame"):
        pcm = dest.with_name(dest.name + ".pcm.wav")
        with (
            sf.SoundFile(master) as audio,
            sf.SoundFile(pcm, "x", RATE, 2, subtype="PCM_24") as sink,
        ):
            for x in audio.blocks(65536, dtype="float32"):
                sink.write(x * 10 ** (gain_db / 20))
        engine.call(
            [
                "lame",
                "--quiet",
                "-b",
                "320",
                "--tt",
                src.stem + " (Reconstruction)",
                "--ta",
                "Scorework",
                "--tc",
                info,
                pcm,
                dest,
            ]
        )
        return
    engine.call(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-i",
            master,
            "-map",
            "0:a:0",
            "-map_metadata",
            "-1",
            "-af",
            f"volume={gain_db:.3f}dB",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "320k",
            "-id3v2_version",
            "3",
            "-metadata",
            "title=" + src.stem + " (Reconstruction)",
            "-metadata",
            "artist=Scorework",
            "-metadata",
            "comment=" + info,
            dest,
        ]
    )


def finish(stems, src, out, tmp, frames, tell, engine, report):
    import mixer

    warnings = report["warnings"]
    if (
        st.format_of(st.files(stems) + st.generated_files(out)) != RATE
        or sf.info(st.files(stems)[0]).frames != frames
    ):
        raise ValueError("Full stereo needs synchronized 44.1 kHz stems.")
    seeds = tmp / "guides"
    seeds.mkdir()
    for path in st.generated_files(out):
        path.rename(seeds / path.name)
    tell(62, "Matching original instrument levels")
    reference, scale, source = reference_audio(
        stems, src, tmp, frames, engine, warnings
    )
    loud, peak = mixer.loudness([reference])
    if not math.isfinite(peak):
        raise ValueError("No sound detected in the source.")
    # Aim near -11 LUFS without flattening quiet or highly dynamic music.
    boost = (
        min(12.0, -11.2 - loud, 1.0 - peak)
        if math.isfinite(loud) and loud > -69
        else min(0.0, -1.0 - peak)
    )
    trim = render_stems(stems, seeds, tmp, frames, tell)
    names, gain = join(
        stems, seeds, tmp, reference, scale, trim, 10 ** (boost / 20), frames, tell
    )
    tell(95, "Exporting stereo parts")
    paths = export_parts(tmp, out, names, gain, frames)
    master = out / st.GENERATED_MIX
    mixdown(paths, master, gain)
    actual, top = mixer.loudness([master])
    if not math.isfinite(top):
        raise ValueError("The reconstruction is silent.")
    if top > -1.0:
        gain *= 10 ** ((-1.4 - top) / 20)
        mixdown(paths, master, gain)
        actual, top = mixer.loudness([master])
    if not math.isfinite(top) or top > -0.95:
        raise ValueError("Insufficient headroom after mastering.")
    guide = report.get("conditioned_lead", False)
    report.update(
        master_gain=gain,
        source_audio_in_mix=False,
        source_spectra=True,
        reference_detail="Continuous stereo magnitude reconstruction including unscored sounds. Estimated phase.",
        reconstruction="Full stereo v1",
        balance_reference=source,
        stem_gains=scale,
        integrated_lufs=actual if math.isfinite(actual) else None,
        true_peak_dbtp=top,
        instruments="Virtual instruments and joint stereo magnitude reconstruction",
        guitar="Additive guitar and multi-resolution spectral reconstruction"
        if report.get("guitar") == "Additive synthesis"
        else "Stereo magnitude reconstruction",
        dynamics="Linked spectral balancing, envelope matching and true peak limiting",
        backing_voice="CHiAKi-guided backing estimate split from the reconstructed vocals"
        if "backing" in names
        else None,
    )
    tell(98, "Encoding 320 kbps MP3")
    try:
        db = 0.0
        for attempt in range(3):
            encoded = tmp / f"master-{attempt}.mp3"
            mp3(engine, master, src, encoded, guide, db)
            # Lossy encoding can add intersample peaks. Measure after decoding,
            # then re-encode from the lossless master if extra headroom is needed.
            mp3_level, mp3_top = mixer.loudness([encoded])
            if not math.isfinite(mp3_top):
                raise ValueError("The encoded performance is silent.")
            if mp3_top <= -0.5:
                break
            db -= mp3_top + 0.9
        else:
            raise ValueError("Unable to keep decoded MP3 peaks below full scale.")
        with sf.SoundFile(encoded) as check:
            count = sum(len(x) for x in check.blocks(65536, dtype="float32"))
            padding = count - frames
            expected = 47 - frames % 1152 if 0 < frames % 1152 < 47 else 0
            if (
                padding not in (0, expected)
                or check.samplerate != RATE
                or check.channels != 2
            ):
                raise ValueError("The encoded performance has inconsistent timing.")
            report["mp3_padding_frames"] = padding
        encoded.rename(out / MP3)
        report.update(
            mp3_peak_dbtp=mp3_top,
            mp3_gain_db=round(db, 3),
            mp3_lufs=mp3_level if math.isfinite(mp3_level) else None,
        )
    except (ValueError, RuntimeError, OSError) as exc:
        warnings.append("FLAC saved. Could not export MP3. " + str(exc))
    tell(99, "Comparing the reconstructed mix with its reference")
    try:
        import stereo_review

        stereo_review.review(reference, master, report, out)
    except (ValueError, OSError, RuntimeError) as exc:
        warnings.append("Could not compare the mix. " + str(exc))


class Guide:
    """A missing English guide cannot create holes or change the selected singer."""

    def __init__(self, model, warnings):
        self.model = model
        self.sung = 0
        self.warnings = warnings
        self.failed = 0

    def sing(self, q):
        if self.model is not None:
            try:
                x = self.model.sing(q)
                if x.ndim != 1 or not len(x) or not np.isfinite(x).all():
                    raise ValueError("Invalid phrase.")
                self.sung += 1
                return x
            except Exception as exc:
                if not self.failed:
                    self.warnings.append(
                        "Used spectral reconstruction for unavailable guide phrases. "
                        + str(exc)
                    )
                self.failed += 1
        return np.zeros(512 * (30 + sum(n for _, n in q["units"])), "f")


def guide(assets, voice, folder, score, tell, warnings):
    import diction

    phrases = score["phrases"]
    model = None
    if phrases:
        try:
            model = diction.build("rvc_ref", assets, voice, folder, phrases)
            diction.prepare_profile(model, tell, 49)
        except Exception as exc:
            warnings.append(
                "CHiAKi and RVC unavailable. Using spectral reconstruction. " + str(exc)
            )
            model = None
    lead = Guide(model, warnings)
    lead.backing = Guide(getattr(model, "backing", None), warnings)
    return lead
