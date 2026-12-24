"""Refine a full-mix lead sheet. Never require network access or a reference score."""

import json, re, shutil, sys
import mido
import numpy as np
import songpulse as pulse
import lyrics
import platform_support as host


def render(folder, abc, times, bin, call):
    (folder / "score.abc").write_text(abc)
    # Keep lyrics in ABC and LRC. abc2midi otherwise interprets melismas as text events.
    (folder / "play.abc").write_text(re.sub(r"^w:.*\n", "", abc, flags=re.M))
    answer = call([bin / host.executable("abc2midi"), "play.abc", "-o", "score.mid"], folder)
    if "Error in" in answer:
        raise RuntimeError(answer[-500:])
    mid = mido.MidiFile(folder / "score.mid")
    if times is not None:
        pulse.retime(mid, times)
        mid.save(folder / "score.mid")
    render_pdf(folder, bin, call)
    return sum(m.type == "note_on" and m.velocity > 0 for tr in mid.tracks for m in tr)


def render_pdf(folder, bin, call):
    """Retry dense systems at progressively smaller staff scales."""
    if host.WINDOWS:
        # Use the same ABC reader, chord/lyric handling and vector engraver
        # as the editable score. No PostScript interpreter is needed.
        import engine
        import sheet_export
        import sheet_read

        try:
            data = sheet_read.read(folder / "score.abc", folder)
            xml = folder / "score.musicxml"
            sheet_export.musicxml(data, xml)
            engine.pdf(xml, folder / "score.pdf")
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        return
    for scale in (".70", ".65", ".60"):
        try:
            call(
                [
                    bin / "abcm2ps",
                    "-S",
                    "-c",
                    "-N",
                    "4",
                    "--scale",
                    scale,
                    "--pagewidth",
                    "21cm",
                    "--pageheight",
                    "29.7cm",
                    "--leftmargin",
                    "1.4cm",
                    "--rightmargin",
                    "1.4cm",
                    "--topmargin",
                    "1.5cm",
                    "--botmargin",
                    "1.6cm",
                    "-O",
                    "score.ps",
                    "score.abc",
                ],
                folder,
            )
            break
        except RuntimeError:
            if scale == ".60":
                raise
    call(["ps2pdf", "-sPAPERSIZE=a4", "score.ps", "score.pdf"], folder)



def enhance(out, folder, title, opts, info, warnings, app, bin, call, tell):
    path = out / "Lead sheet.abc"
    abc = path.read_text()
    raw = mido.MidiFile(out / "Lead sheet.mid")
    match = re.search(r"^Q:1/4=(\d+)", abc, re.M)
    if not match or len(raw.tracks) < 4:
        raise ValueError("Unrecognized lead sheet layout")
    initial = int(match[1])
    bpm = initial
    votes = []

    def files(*names):
        return [folder / (k + ".flac") for k in names]

    if opts.get("song_timing", True):
        tell(57, "Measuring the drum pulse")
        bpm, votes = pulse.tempo(files("drums"), initial)
    tell(60, "Aligning the score with vocals, bass and instruments")
    features = [
        pulse.spectrum(paths)
        for paths in (files("vocals"), files("bass"), files("guitar", "piano", "other"))
    ]
    times = pulse.align(raw, features, bpm)
    edits = []
    if opts.get("song_lead", True):
        try:
            if opts.get("song_timing", True) and votes:
                candidate, corrections = pulse.repeated_meter(abc, times, bpm)
                if corrections:
                    (folder / "phrase.abc").write_text(candidate)
                    status = call([bin / host.executable("abc2midi"), "phrase.abc", "-o", "phrase.mid"], folder)
                    if "Error in" in status:
                        raise ValueError("Cannot align repeated phrase")
                    revised = mido.MidiFile(folder / "phrase.mid")
                    original_notes = pulse.midi_events(raw, 1)
                    revised_notes = pulse.midi_events(revised, 1)
                    if [(p, d) for _, p, d in original_notes] != [
                        (p, d) for _, p, d in revised_notes
                    ]:
                        raise ValueError("Vocal notes changed during instrumental review")
                    times = pulse.align(revised, features, bpm)
                    abc, raw = candidate, revised
                    edits.extend(corrections)
            abc, changes = pulse.complete_figures(abc, times, features[2])
            edits.extend(changes)
        except Exception as e:
            warnings.append("Instrument review: " + str(e))
    words = []
    count = 0
    recognized = 0
    match_stats = None
    if opts.get("lyrics", True):
        sys.path.insert(0, str(app / "song-libs"))
        try:
            import lyric_fusion

            tell(63, "Loading local English recognition")
            words = lyric_fusion.transcribe(
                folder / "vocals.flac",
                opts.get("source", ""),
                app,
                opts.get("double_check", True),
                lambda part, text: tell(64 + int(24 * part), text),
                warnings,
                opts.get("backend", "auto"),
                clean_vocals=opts.get("clean_vocals", True),
            )
            recognized = len(words)
            if words and opts.get("lyric_reference"):
                tell(88, "Matching supplied lyrics to the recording")
                original_words = words
                words, match_stats = lyrics.match_words(words, opts["lyric_reference"], warnings)
                if match_stats and match_stats["applied"]:
                    (out / "Original").mkdir(exist_ok=True)
                    lyrics.sidecars(out / "Original", original_words)
            if words:
                lyrics.sidecars(out, words)
                info["words"] = len(words)
                abc, count = lyrics.underlay(abc, words, pulse.midi_events(raw, 1), times)
                if not count:
                    warnings.append("Lyrics saved separately. No matching vocal notes.")
            else:
                if opts.get("full_stereo"):
                    # Mark the completed empty pass so the renderer does not
                    # repeat recognition over the entire instrumental.
                    (out / "Words.json").write_text("[]")
                warnings.append("No clear English singing detected.")
        except Exception as e:
            warnings.append("Automatic lyrics: " + str(e))
    report = dict(
        initial_bpm=initial,
        bpm=bpm,
        local_estimates=votes,
        edits=edits,
        placed_words=count,
        recognized_words=recognized,
        beat_seconds=np.round(times[::2], 4).tolist(),
    )
    if match_stats:
        report["lyric_match"] = match_stats
    (out / "Song review.json").write_text(json.dumps(report, indent=2))
    abc = re.sub(r"^Q:1/4=\d+", f"Q:1/4={bpm}", abc, flags=re.M)
    abc = abc.replace('name="Vocal Melody" snm="Vocal"', 'name="Voice" snm="V."').replace(
        'name="Ins Melody" snm="Inst."', 'name="Lead" snm="L."'
    )
    abc = abc.replace(
        "\nM:",
        "\n%%vocalfont Helvetica 10\n%%gchordfont Helvetica-Bold 11\n%%titlefont Times-Bold 21\n%%staffsep 45\n%%sysstaffsep 45\n%%maxsysstaffsep 63\nM:",
        1,
    )
    tell(90, "Engraving lead sheet and preparing playback")
    notes = render(folder, abc, times if opts.get("song_timing", True) else None, bin, call)
    original = out / "Original"
    original.mkdir(exist_ok=True)
    for ext in (".mid", ".abc", ".pdf"):
        dest = path.with_suffix(ext)
        if dest.exists():
            shutil.copyfile(dest, original / dest.name)
    for ext in (".mid", ".abc", ".pdf"):
        (folder / ("score" + ext)).replace(path.with_suffix(ext))
    info.update(bpm=bpm, notes=notes)
