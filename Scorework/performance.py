"""Generate a fresh performance in an existing Song or Stems session."""

import sys
import json
import tempfile
from pathlib import Path
import stem_audio


def generate(opts, engine, announce=None, prior_warnings=()):
    import band_analysis
    import band_render

    notify = announce or engine.tell
    stereo = bool(opts.get("full_stereo"))

    def tell(p, label, **details):
        notify(round(p * 0.61) if stereo else p, label, **details)

    assets = engine.APP / "models/performance"
    folder = Path(opts["session"]).resolve()
    session = json.loads((folder / "Session.json").read_text())
    src = Path(session["options"]["source"])
    warnings = list(prior_warnings)
    recovery = {}

    with tempfile.TemporaryDirectory(prefix=".perform-", dir=folder) as temp:
        tmp = Path(temp)
        out = tmp / "result"
        out.mkdir()
        stems = folder
        if not stem_audio.complete(folder):
            if not src.is_file():
                raise FileNotFoundError(
                    "Restore the missing source or six stems first."
                )
            tell(2, "Demucs  ·  Separating the band locally")
            stems = tmp / "parts"
            stems.mkdir()
            engine.ff(src, tmp / "song.wav")
            engine.split(tmp / "song.wav", "all", stems)
        stem_audio.format_of(stem_audio.files(stems))
        words = []
        import vocal_cues, align_words, singing

        reviewed = folder / "Vocal cues.lrc"
        match_stats = None
        source = "Instrumental"
        cues = []
        previous = stem_audio.generated(folder)
        if opts.get("lyrics", True):
            source = "Automatic"
            if opts.get("latest_words") and previous and not opts.get("fresh_lyrics"):
                cached = json.loads((previous / "Lyric review.json").read_text())
                words = cached.pop("words")
                recovery = cached
            elif (
                reviewed.is_file()
                and not opts.get("fresh_lyrics")
                and not opts.get("automatic_words")
            ):
                cues = vocal_cues.lines(reviewed.read_text())
                source = "Reviewed"
                if not any(t for _, t, _ in cues):
                    raise ValueError("No lyric lines in Vocal cues.lrc.")
            elif (folder / "Words.json").is_file() and not opts.get("fresh_lyrics"):
                # The combined Song workflow has already corrected the sheet.
                # Recover gaps on the raw pass, then match the final take once.
                raw = folder / "Original" / "Words.json"
                use_raw = opts.get("lyric_reference") and not opts.get("automatic_words") and raw.is_file()
                words = json.loads((raw if use_raw else folder / "Words.json").read_text())
            else:
                tell(6, "Whisper  ·  Recognizing English lyrics")
                sys.path.insert(0, str(engine.APP / "song-libs"))
                try:
                    import lyric_fusion

                    words = lyric_fusion.transcribe(
                        stems / "vocals.flac",
                        src,
                        engine.APP,
                        opts.get("double_check", True),
                        lambda part, text: tell(6 + int(11 * part), text),
                        warnings,
                        opts.get("backend", "auto"),
                        clean_vocals=opts.get("clean_vocals", True),
                    )
                except Exception as exc:
                    if not stereo:
                        raise
                    warnings.append(
                        "Continuing with spectral vocal reconstruction. " + str(exc)
                    )
                finally:
                    sys.path.pop(0)
        voice = stems / "vocals.flac"

        def emissions():
            try:
                return align_words.emissions(voice, assets / "align.pth")
            except Exception as exc:
                if not stereo:
                    raise
                import numpy as np

                warnings.append("Using estimated syllable timing. " + str(exc))
                return np.empty((0, len(align_words.LABELS)))

        probs = None
        if words:
            tell(17, "Listening for syllables in the isolated voice")
            probs = emissions()
        elif cues:
            probs = emissions
        if stereo and source == "Automatic" and not recovery:
            import cue_recovery

            words, recovery = cue_recovery.recover(
                words,
                stems / "vocals.flac",
                engine.APP,
                tell,
                warnings,
                opts.get("double_check", True),
                probs,
                opts.get("backend", "auto"),
            )
        if stereo and source == "Instrumental":
            source = "Audio only"
        if opts.get("lyric_reference") and source == "Automatic":
            import lyrics

            tell(18, "Matching supplied lyrics to the timed words")
            words, match_stats = lyrics.match_words(words, opts["lyric_reference"], warnings)
            if match_stats and match_stats["applied"]:
                source = "Matched"
        if stereo and recovery:
            (out / "Lyric review.json").write_text(
                json.dumps(dict(**recovery, words=words), indent=2, ensure_ascii=False)
            )
        if words or cues:
            tell(18, "Aligning words to the isolated voice")
            if not cues:
                cues = vocal_cues.from_words(words)
            env = band_analysis.envelope(band_analysis.read(voice))
            if probs is None:
                # A prompt-free retry may be the first pass that found words.
                import numpy as np

                probs = np.empty((0, len(align_words.LABELS)))
            # Reviewed lines may only change one word. Keep the existing
            # attacks so the rest of the sheet and performance stay together.
            words = vocal_cues.prepare(
                cues, env, probs, singing.dictionary(assets / "cmudict.dict"), words,
                saved=vocal_cues.saved_timing(previous) if source == "Reviewed" else None,
            )
            (out / "Lyrics.lrc").write_text(vocal_cues.to_lrc(cues), encoding="utf-8")
            (out / "Lyrics.txt").write_text(
                "\n".join(s for _, s, _ in cues if s) + "\n", encoding="utf-8"
            )
            (out / "Words.json").write_text(json.dumps(words, indent=2))
        placed = 0
        if words:
            try:
                import vocal_sheet

                placed = vocal_sheet.engrave(folder, out, words, engine)
            except Exception as exc:
                warnings.append("Could not update the lead sheet. " + str(exc))
        tell(19, "Loading local pitch detector")
        score = band_analysis.analyse(
            stems,
            words,
            assets,
            lambda i, name: tell(
                20 + 5 * i, "Transcribing  ·  " + band_render.LABELS[name]
            ),
        )
        score["bpm"] = session.get("summary", {}).get("bpm") or 120
        score["sample_rate"] = band_render.RATE
        lead = folder / "Lead sheet.mid"
        guided = 0
        if lead.is_file():
            try:
                score["notes"]["other"], guided = band_analysis.reinforce_lead(
                    score["notes"]["other"], lead
                )
            except Exception as exc:
                warnings.append("Using independent keyboard detection. " + str(exc))
        if opts.get("lyrics", True) and not score["phrases"]:
            if stereo:
                tell(47, "No clear lead melody. Following the full vocal spectrum.")
            else:
                warnings.append(
                    "No usable English words and vocal pitch detected. Rendered instruments only."
                )
        if opts.get("guitar", "partials") == "partials":
            import partials

            tell(48, "Guitar  ·  Fitting bends and partials")
            score["partials"] = partials.fit(band_analysis.read(stems / "guitar.flac"))
        import diction
        import vocal_takes

        mode = opts.get("singer", "studio") if score["phrases"] else "studio"
        if stereo:
            mode = "rvc_ref"
        anchor = None
        if (
            mode in ("reference", "matched", "hybrid")
            and source == "Reviewed"
            and previous
        ):
            anchor = json.loads((previous / "Performance.json").read_text()).get(
                "reference_phrase"
            )
        takes = None
        if stereo:
            import full_stereo

            singer = full_stereo.guide(
                assets, stems / "vocals.flac", folder, score, tell, warnings
            )
        else:
            singer = diction.build(
                mode, assets, stems / "vocals.flac", folder, score["phrases"], anchor
            )
            diction.prepare_profile(singer, tell, 49)
            if score["phrases"] and vocal_takes.enabled(opts):
                if singer is None:
                    singer = diction.Cached(assets, folder)
                takes = vocal_takes.compare(
                    score["phrases"], singer, engine.APP, opts.get("backend", "auto"),
                    lambda message: tell(50, message), warnings, previous=previous,
                )
        arrangement = out / "Arrangement.json"
        arrangement.write_text(json.dumps(score, ensure_ascii=False, allow_nan=False))

        def progress(i, j, n):
            if i == 7:
                tell(97, f"DiffSinger  ·  Ensemble {j + 1} of {n}")
                return
            if i == 6 and not score["backing"]:
                return
            name = list(band_render.LABELS.values())[i]
            if i == 5 and not score["phrases"]:
                tell(
                    95,
                    "Preparing full-length vocal reconstruction"
                    if stereo
                    else "Finishing instrumental performance",
                )
            elif i >= 5:
                total = len(score["phrases"] if i == 5 else score["backing"])
                offset = 0 if i == 5 else len(score["phrases"])
                tell(
                    66
                    + int(
                        30
                        * (j + offset)
                        / (len(score["phrases"]) + len(score["backing"]))
                    ),
                    (
                        "CHiAKi + RVC"
                        if i == 5 and mode.startswith("rvc_")
                        else "Hybrid vocals"
                        if i == 5 and mode == "hybrid"
                        else "SoulX-Singer"
                        if i == 5 and mode in ("reference", "matched")
                        else "DiffSinger"
                    )
                    + f"  ·  {name} {j + 1} of {total}",
                )
            else:
                tell((61 + i if takes else 50 + i * 3), "Synthesizing  ·  " + name)

        # No stem samples enter the mixer. Optional voice conditioning is
        # confined to the singer, which returns only generated target audio.
        del score
        score = json.loads(arrangement.read_text())
        gain = band_render.render(
            score, assets, out, progress, singer, guides_only=stereo
        )
        report = dict(
            **diction.describe(mode, singer),
            backing_voice="CHiAKi (DiffSinger) v1.8.1"
            if hasattr(singer, "backing")
            else "Nishiren Gard AI DiffSinger v2.1 by Gardanana",
            guitar="Additive synthesis" if score.get("partials") else "GM guitar",
            terms="https://chiaki.ch/en/character/chiaki"
            if mode
            in ("rvc_ref", "rvc_time", "rvc_lite", "rvc_rich", "rvc_full", "chiaki")
            else "https://github.com/Gardanana/Nishiren-AI-Diffsinger/blob/main/terms-of-service.md",
            instruments="FluidR3 GM + additive guitar"
            if score.get("partials")
            else "FluidR3 GM",
            sample_rate=score["sample_rate"],
            frames=score["frames"],
            patches=band_render.PATCH,
            keys_layer=81,
            master_gain=gain,
            dynamics="Quarter-second dynamic markings from the separated parts",
            source_audio_in_mix=False,
            notes={k: len(v) for k, v in score["notes"].items()},
            guided_keys=guided,
            phrases=len(score["phrases"]),
            sung_words=sum(
                len(q["units"])
                for q in score["phrases"] + score["backing"]
                if q.get("role") != "harmony"
            ),
            printed_lead_words=placed,
            lyrics_source=source,
            harmonies=sum(q["role"] == "harmony" for q in score["backing"])
            + len(score["choir"]),
            choir_phrases=len(score["choir"]),
            responses=sum(q["role"] == "response" for q in score["backing"]),
            bends=sum(bool(a["bend"]) for a in score["articulations"]),
            muted=sum(a["kind"] == "muted" for a in score["articulations"]),
            warnings=warnings,
        )
        if match_stats:
            report["lyric_match"] = match_stats
        if takes is not None:
            report["vocal_takes"] = takes
        if stereo:
            report.update(
                lead_mode="rvc_stereo",
                cue_recovery=recovery,
                guided_phrases=singer.sung,
                conditioned_lead=bool(singer.sung),
            )
            if not singer.sung:
                report.update(
                    voice="Continuous spectral reconstruction without a lead guide",
                    source_eq=False,
                    guide_terms=None,
                    terms=None,
                )
            report["guided_backing_phrases"] = singer.backing.sung
            phrases = score["phrases"]
            del singer, score
            full_stereo.finish(
                stems, src, out, tmp, report["frames"], notify, engine, report
            )
            # A missing optional evaluation model must never discard good audio.
            if phrases:
                try:
                    import vocal_review

                    ranges = vocal_review.phrase_ranges(phrases, report["frames"])
                    comparison = vocal_review.measure(stems, out, assets, ranges, notify)
                    vocal_review.save(out, comparison)
                except Exception as exc:
                    warnings.append("Skipped the optional vocal comparison. " + str(exc))
        notify(99, "Checking generated tracks")
        stem_audio.format_of(
            [*stem_audio.generated_files(out), out / stem_audio.GENERATED_MIX]
        )
        (out / "Performance.json").write_text(json.dumps(report, indent=2))
        from resing import publish

        if opts.get("keep_for_vocals") and stems != folder:
            stem_audio.keep_for_editing(folder, stems, out / stem_audio.GENERATED_MIX)
        dest = publish(folder, out)
    notify(100, "Ready", result=str(folder), generated=str(dest), warnings=warnings)
