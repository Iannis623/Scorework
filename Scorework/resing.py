"""Re-sing a lead or reconstruct a full take from synchronized source stems."""

import json, shutil, tempfile
from pathlib import Path
import numpy as np
import soundfile as sf
import band_render, stem_audio


def publish(root, out):
    latest = stem_audio.generated(root)
    n = (
        int(latest.name.split("(")[1].rstrip(")"))
        if latest and "(" in latest.name
        else 1
    )
    dest = latest or root / "Generated"
    while dest.exists() or dest.is_symlink():
        n += 1
        dest = root / f"Generated ({n})"
    out.rename(dest)
    return dest


def render(opts, engine):
    import diction

    folder = Path(opts["session"]).resolve()
    src = stem_audio.generated(folder)
    if not src or not (src / "Arrangement.json").is_file():
        raise ValueError("Generate a performance with vocals first.")
    engine.tell(3, "Reading the last performance")
    report = json.loads((src / "Performance.json").read_text())
    score = json.loads((src / "Arrangement.json").read_text())
    phrases = score.get("phrases")
    if not phrases:
        raise ValueError("No lead line. Generate a performance with lyrics first.")
    frames = score["frames"]
    voice = folder / "vocals.flac"
    mode = opts.get("singer", "clear")
    # A pronunciation chosen for one singer was never checked on another.
    reset_takes = report.get("lead_mode") != mode and any("vocal_take" in q for q in phrases)
    if reset_takes:
        for phrase in phrases:
            phrase.pop("vocal_take", None)
    rebuild = mode == "rvc_ref"
    if rebuild:
        if not stem_audio.complete(folder):
            raise ValueError("Restore the six separated stems first.")
        parts = [
            p
            for p in stem_audio.generated_files(src)
            if p.stem not in ("Singing", "Backing")
        ]
        if stem_audio.format_of(stem_audio.files(folder) + parts) != band_render.RATE:
            raise ValueError("Reconstruction needs synchronized 44.1 kHz stems.")
    if mode != "studio":
        if not voice.is_file() or sf.info(voice).frames != frames:
            raise ValueError("Restore the separated vocal track for source matching.")
    assets = engine.APP / "models/performance"
    engine.tell(
        6,
        "Preparing local voice profile"
        if mode.startswith("rvc_")
        else "Preparing the lead singer",
    )
    model = diction.build(
        mode, assets, voice, folder, phrases, report.get("reference_phrase")
    )
    diction.prepare_profile(model, engine.tell, 7)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".sing-") as tmp:
        out = Path(tmp) / "result"
        out.mkdir()
        for name in [
            "Lyrics.lrc",
            "Lyrics.txt",
            "Words.json",
            "Vocal lead sheet.abc",
            "Vocal lead sheet.pdf",
            "Arrangement.json",
            "Arrangement.mid",
        ]:
            if (src / name).is_file():
                shutil.copyfile(src / name, out / name)
        if reset_takes:
            (out / "Arrangement.json").write_text(json.dumps(score, ensure_ascii=False))
        y = band_render.singing(
            phrases,
            frames,
            assets,
            lambda j, n: engine.tell(
                8 + int((36 if rebuild else 78) * j / n), f"Singing  ·  {j + 1} of {n}"
            ),
            model,
        )
        lead = band_render.finish(y, "vocals", score["levels"]["vocals"])
        if not np.all(np.isfinite(lead)) or abs(lead).max() < 0.001:
            raise ValueError("The singer produced no usable sound.")
        sf.write(out / "Singing.flac", lead, band_render.RATE, subtype="PCM_24")
        del y, lead
        if rebuild:
            import reconstruct

            reconstruct.band(
                folder, src, out, score, assets, model.backing, engine.tell
            )
            report.update(
                backing_voice="CHiAKi (DiffSinger) v1.8.1",
                terms="https://chiaki.ch/en/character/chiaki",
                instruments="Stereo magnitude resynthesis seeded by " + src.name,
                guitar="Multi-resolution spectral reconstruction",
                source_audio_in_mix=False,
                source_spectra=True,
                reference_detail="Original stem magnitudes, voice latents and pitch. Re-estimated phase. Unchanged score.",
            )
        engine.tell(94, "Balancing the new performance")
        mix = np.zeros((frames, 2), "f")
        for path in stem_audio.generated_files(out if rebuild else src):
            target = out / path.name
            if not rebuild and path.name != "Singing.flac":
                shutil.copyfile(path, target)
            mix += sf.read(target, dtype="float32")[0]
        peak = float(abs(mix).max())
        if not np.isfinite(peak) or peak <= 0.001:
            raise ValueError("Check the saved parts.")
        gain = min(1.6, 0.94 / peak)
        sf.write(
            out / stem_audio.GENERATED_MIX,
            mix * gain,
            band_render.RATE,
            subtype="PCM_24",
        )
        stem_audio.format_of(
            [*stem_audio.generated_files(out), out / stem_audio.GENERATED_MIX]
        )
        # A new lead and mix invalidate master measurements from the old take.
        for key in (
            "vocal_takes",
            "hybrid_sections",
            "reconstruction",
            "true_peak_dbtp",
            "integrated_lufs",
            "mp3_gain_db",
            "mp3_lufs",
            "mp3_peak_dbtp",
            "mp3_padding_frames",
            "guided_phrases",
            "guided_backing_phrases",
            "mix_comparison",
            "balance_reference",
            "stem_gains",
        ):
            report.pop(key, None)
        if not rebuild and report.get("source_spectra"):
            report["reference_detail"] = (
                "Reused reconstructed instruments and backing. New lead from the score."
            )
        report.setdefault(
            "backing_voice", "Nishiren Gard AI DiffSinger v2.1 by Gardanana"
        )
        report.update(
            master_gain=gain,
            lead_from=src.name,
            warnings=[],
            **diction.describe(mode, model),
        )
        (out / "Performance.json").write_text(json.dumps(report, indent=2))
        dest = publish(folder, out)
    engine.tell(100, "Ready", result=str(folder), generated=str(dest), warnings=[])
