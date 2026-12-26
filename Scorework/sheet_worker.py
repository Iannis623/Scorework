"""One local sheet operation, run by QProcess in Scorework's music environment."""

from pathlib import Path
import itertools
import json
import os
import sys
import tempfile
import traceback

import engine  # noqa: F401  Apply the same offline worker policy as transcription.
import sheet_model as sm
import sheet_read
import sheet_export


def handle(job):
    source = Path(job["source"])
    session = Path(job["session"])
    action = job["action"]
    if action == "read":
        base = sheet_read.read(source, session)
        return {"source": base}
    score = sm.validate(job["score"])
    if score["hash"] != sm.fingerprint(source):
        raise ValueError("The score changed on disk. Reopen it before exporting.")
    folder = sm.directory(session, source)
    folder.mkdir(exist_ok=True, parents=True)
    if action == "preview":
        with tempfile.TemporaryDirectory(dir=folder, prefix=".listen-") as name:
            sheet_export.render(score, name)
            result = folder / "Listen.flac"
            with sm.locked(folder):
                os.replace(Path(name) / "Listen.flac", result)
                stat = result.stat()
                sm.atomic(
                    folder / "Listen.json",
                    dict(
                        file=[stat.st_size, stat.st_mtime_ns], score=sm.revision(score)
                    ),
                )
        return {"preview": str(result)}
    if action not in ("export", "notation"):
        raise ValueError("Unknown sheet operation.")
    original = sheet_read.read(source, session)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".export-") as tmp:
        stage = Path(tmp) / "data"
        stage.mkdir()
        played = None
        if action == "notation":
            import band_reading

            # Restrict the notation copy only. A reduced arrangement sent to
            # the audio editor would be interpreted as a request for silence.
            printed = score
            condense = False
            if original.get("band") or score.get("band"):
                if not original.get("band") or not score.get("band") or original["staffs"] != score["staffs"]:
                    raise ValueError("Reopen the band arrangement to export its visible parts.")
                view = band_reading.Reading(original).view(
                    score, job.get("detail", job.get("simple", band_reading.ALL)), job.get("part"),
                    expanded=job.get("expanded"), split=job.get("split_keys", False),
                )
                printed = view.notation(score)
                condense = view.simplified
            if "bars" in job:
                printed = sheet_export.excerpt(printed, job["bars"])
            sheet_export.musicxml(printed, stage / "Score.musicxml")
            engine.pdf(
                stage / "Score.musicxml", stage / "Score.pdf",
                pedals=printed.get("show_pedal", False),
                band=bool(printed.get("band")), condense=condense,
            )
        else:
            sheet_export.render(score, stage, original)
        if action == "export" and sm.band_source(session, source):
            import sheet_band_audio

            output = Path(tmp) / "band"
            output.mkdir()
            try:
                played = sheet_band_audio.render(
                    source, original, score, output, job.get("vocals")
                )
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                EOFError,
                RuntimeError,
            ) as err:
                played = {"error": str(err) or type(err).__name__}
                sm.atomic(stage / "Band changes.json", played)
            else:
                for part in output.iterdir():
                    part.rename(stage / part.name)
        elif action == "export" and sm.has_performance(session, source):
            import sheet_performance

            # Keep partial audio and MIDI out of an otherwise valid export
            # when the optional performance cannot be matched or synthesized.
            piano = Path(tmp) / "piano"
            piano.mkdir()
            try:
                played = sheet_performance.render(
                    original, score, session / "Performance.mid", piano
                )
            except (OSError, ValueError, EOFError, RuntimeError) as err:
                played = {"error": str(err) or type(err).__name__}
                sm.atomic(stage / "Performance changes.json", played)
            else:
                for part in piano.iterdir():
                    part.rename(stage / part.name)
        with sm.locked(folder):
            for i in itertools.count(1):
                target = folder / f"Export {i:03d}"
                if target.exists():
                    continue
                stage.rename(target)
                return {"export": str(target), "performance": played}


if __name__ == "__main__":
    try:
        answer = handle(json.load(sys.stdin))
    except Exception as e:
        traceback.print_exc(file=sys.stderr)
        answer = {"error": str(e) or type(e).__name__}
    print(json.dumps(answer, ensure_ascii=False, allow_nan=False), flush=True)
