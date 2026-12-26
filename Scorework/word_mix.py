"""Non-destructive word edits on the generated stereo performance."""

from contextlib import ExitStack
from pathlib import Path
import json
import math
import os
import tempfile

import numpy as np
from scipy import ndimage, signal
import soundfile as sf

import model_store
import singing
from singing import RATE
import stem_audio
import word_edits
import word_fit
import word_phones
import word_studio
import word_timing
import word_voice
import word_flow
import word_cache
import word_review
import word_reuse
import word_register
import word_pitch
import word_rhythm
import word_texture
import word_harsh
import word_echo
import word_context
import word_prosody
import word_line
import word_overtones
import word_samples


def adjust_cuts(changes, overrides, duration, *, validate=True):
    for p in changes:
        for fix in overrides:
            if (p["phrase"], p["first"], p["last"]) != (
                fix.get("phrase"),
                fix.get("first"),
                fix.get("last"),
            ):
                continue
            if fix.get("reviewed", True):
                p.update(
                    start=float(fix["start"]),
                    end=float(fix["end"]),
                    reviewed=True,
                    timing="reviewed",
                )
                if fix.get("context"):
                    p["context"] = list(map(float, fix["context"]))
            if fix.get("pronounce"):
                p["pronounce"] = str(fix["pronounce"]).strip()
            if "diction" in fix:
                p["diction"] = word_edits.diction(fix)
            if "take" in fix:
                p["take"] = word_edits.take_number(fix)
            if "voicing" in fix:
                p["voicing"] = word_edits.voicing(fix)
            if "mix_balance" in fix:
                p["mix_balance"] = word_edits.balance(fix)
            if "vocal_controls" in fix:
                p["vocal_controls"] = word_edits.fine(fix)
            if "guide" in fix:
                p["guide"] = word_edits.guide(fix)
            if "sample" in fix and word_samples.key(fix) == word_samples.key(p):
                if word_samples.assignment(fix):
                    p["sample"] = word_samples.assignment(fix)
                else:
                    p.pop("sample", None)
            if "rhythm_ms" in fix:
                p["rhythm_ms"] = word_edits.rhythm(fix)
                if (
                    p.get("pitch_only")
                    and not p.get("pitch_steps")
                    and not any(p["rhythm_ms"])
                ):
                    raise ValueError(
                        "Keep the timing change or remove this note from the sheet edit."
                    )
            selected = fix.get("reference", "auto")
            if selected in ("auto", "closest", "lead") or type(selected) is int:
                p["reference"] = selected
            break
    if not validate:
        return changes
    last = 0.0
    for p in changes:
        a, b = p["start"], p["end"]
        minimum = word_edits.minimum_ms(p.get("pronounce") or p.get("new", ""))
        if (
            not (last <= a < b <= duration + 0.015)
            or (min(b, duration) - a) * 1000 < minimum - 0.00001
        ):
            raise ValueError(
                f"Check the cut at {a:.3f} s. Allow at least {minimum} ms, avoid overlap and keep the cuts inside the recording."
            )
        p["end"] = min(duration, b)
        last = p["end"]
    return changes


def limit(band, voice, old, gain, active, ceiling=0.875):
    """Look ahead on both channels and protect peaks without moving the band."""

    # For each sample solve |band + gain * voice * level| <= ceiling.
    # Only reduce levels, and link both channels and all four oversample phases.
    def up(x):
        return signal.resample_poly(x, 4, 1, axis=0)

    v = up(voice)
    backing = up(band)
    headroom = ceiling - backing * np.sign(v)
    level = np.where(
        headroom < 0, 1.0, np.clip(headroom / np.maximum(np.abs(v) * gain, 1e-6), 0, 1)
    )
    level = np.minimum(level, 0.985 / np.maximum(abs(v), 0.985))
    level = level.reshape(len(voice), -1).min(1)
    if np.min(level) < 1.0:
        look = ndimage.minimum_filter1d(level, 441)
        level = ndimage.gaussian_filter1d(look, 64)
        # Keep the transition continuous with a hard guarantee at both ends.
        level = 1 - (1 - level) * np.clip(active * 4, 0.0, 1.0)
        voice = voice * level[:, None]
    peak = float(np.max(abs(up(voice * gain + band))))
    if peak > 0.998 and np.max(np.abs(up(old * gain + band))) < 0.998:
        # Rare case where canceling an instrumental peak required the prior
        # vocal. Attenuate only the overshooting instants of the *edit*.
        mix = up(voice * gain + band)
        correction = np.clip(mix, -0.96, 0.96) - mix
        voice = (
            voice
            + signal.resample_poly(correction, 1, 4, axis=0)
            / gain
            * np.clip(active * 10, 0, 1)[:, None]
        )
    if not np.all(np.isfinite(voice)):
        raise ValueError("Invalid synthesized audio. Try a different boundary.")
    return voice.astype("f")


def split(lead, backing, combined, alpha):
    # Preserve the surrounding lead/backing balance. Put the synthesized
    # centre on the lead and more of the room and harmonies on Backing.
    if backing is None:
        return [combined]
    old = lead + backing
    middle = combined.mean(1)[:, None]
    side = combined - middle
    share = np.clip(word_voice.rms(backing) / max(1e-5, word_voice.rms(old)), 0, 0.6)
    layer = middle * share * 0.52 + side * (share * 0.62 + 0.25)
    alpha = alpha[:, None]
    new_back = backing * (1 - alpha) + layer * alpha
    return [combined - new_back, new_back]


def build_patch(
    paths,
    reference,
    patch,
    next_time,
    model,
    wave,
    phones,
    master_gain,
    *,
    double=None,
    style="balanced",
    checker=None,
    echo=None,
    melody_check=None,
    passes=None,
    rhythm=None,
    recording=None,
):
    a = round(RATE * patch["start"])
    b = round(RATE * patch["end"])
    if rhythm is not None:
        a, b = rhythm[4:]
        next_time = min(rhythm[1] / RATE, b / RATE + max(0.0, next_time - patch["end"]))
    start = max(0, a - round(1.38 * RATE))
    stop = min(sf.info(reference).frames, b + round(1.24 * RATE))

    def read(file):
        return sf.read(file, start=start, stop=stop, dtype="float32", always_2d=True)[0]

    source = read(reference)
    master = read(paths[0])
    lead = read(paths[1])
    backing = read(paths[2]) if len(paths) > 2 else None
    old = lead + backing if backing is not None else lead.copy()
    band = master - old * master_gain
    if rhythm is not None:
        # Fit to the newly timed local reference. Preserve the unmodified
        # stereo bed, and suppress speaker scores on very short originals.
        fixed, initial = master, old
        word_rhythm.placed(
            [lead] if backing is None else [lead, backing], start, rhythm
        )
        word_rhythm.placed([source], start, rhythm)
        old = lead + backing if backing is not None else lead.copy()
        master = band + old * master_gain
        if not 0.37 * RATE <= rhythm[3] - rhythm[2] <= 4 * RATE:
            model = None
    left = a - start
    right = b - start
    if word_voice.rms(old[left:right]) < 0.0002:
        raise ValueError("There is no generated vocal here. Check the word timing.")
    extra = round(
        min(
            0.304,
            max(
                0.0, next_time - (patch["end"] if rhythm is None else b / RATE) - 0.065
            ),
        )
        * RATE
    )
    if style == "balanced":
        style = word_texture.styles(old[left:right])[0]
    if double is not None:
        patch["octave"] = True
    contextual = patch.get("guide_used") in (*word_context.CONTEXT_GUIDES, "recording")
    insert = patch.get("sample_info", {})
    song_voice = (
        insert.get("mode") == "voice"
        and insert.get("origin") in ("isolated", "generated")
        and style == "plain"
    )
    harsh = style in word_edits.TECHNIQUES and insert.get("mode") != "voice"
    if harsh:
        voice, mask = word_harsh.render(
            old, wave, phones, left, right, style,
            reference=source[left:right], band=band[left:right] / master_gain,
        )
        patch["delivery_used"] = style
        extra = 0
    elif style == "clear":
        n = right - left
        if not contextual:
            rehearsal = patch.get("rehearsal_frames", 0)
            wave = (word_voice.fit_fast_word(wave, rehearsal * 512, n, phones) if rehearsal
                    else word_voice.word_crop(wave, n, phones, attack=.86))
        lead_guide = word_texture.clear_lead(
            old[left:right], wave, band[left:right] / master_gain, phones
        )
        voice, mask = word_context.arrange(
            old, lead_guide, phones, left, right, extra, "plain"
        )
    elif contextual and not echo:
        if style == "shout" and word_context.has_grit(old[left:right], wave):
            patch["projected"] = True
        if song_voice:
            # Keep the singer and room already present in the chosen take.
            # A different vowel at this position is a poor tone target.
            level = word_voice.rms(old[left:right]) / max(1e-6, word_voice.rms(wave))
            u = np.arange(right - left)
            fade = min(round(0.008 * RATE), len(u) // 5)
            mask = np.zeros(len(old), dtype="f")
            mask[left:right] = word_voice.smoothstep(
                np.minimum(u, u[::-1]), 0, max(1, fade - 1)
            )
            voice = old.copy()
            voice[left:right] += (wave * level - old[left:right]) * mask[
                left:right, None
            ]
            insert["kept_tone"] = True
            extra = 0
        else:
            voice, mask = word_context.arrange(
                old, wave, phones, left, right, extra, style
            )
    elif echo:
        delay, frames = echo
        patch["delay_ms"] = round(1000 * delay / RATE, 2)
        patch["direct_seconds"] = delay / RATE
        voice, mask = word_echo.render(
            old,
            wave,
            phones,
            left,
            right,
            extra,
            delay,
            frames,
            "plain" if style == "echo" else "front",
            reference=source,
            fitted=insert.get("mode") == "voice",
        )
    else:
        voice, mask = word_texture.render(
            old,
            wave,
            double,
            phones,
            left,
            right,
            extra,
            style,
            rehearsal=patch.get("rehearsal_frames", 0),
            full_release=patch.get("full_release", False),
        )
    if recording is not None and recording.mode == "guide":
        segment = voice[left:right]
        fitted = recording.guide(segment, patch)
        voice[left:right] = segment + (fitted - segment) * mask[left:right, None]
    strength = (
        0.83
        if style in ("plain", "close", "clear")
        else 0.89
        if style in ("rasp", "shout") and not patch.get("projected")
        else 0.86
    )
    if not harsh:
        voice = word_flow.fill(
            old, voice, mask, band / master_gain, 0.20 if song_voice else strength
        )
    patch["style"] = style
    if model is not None and not song_voice:
        import word_tone

        steps, db = (
            (46, 7.4)
            if style in ("rasp", "shout")
            else (43, 7.2)
            if style in ("plain", "close", "clear")
            else (42, 6.9)
        )
        if echo:
            steps, db = (46 if style == "echo" else 58), 7.5
        if contextual:
            steps, db = 40, 5.85
        if style == "clear":
            steps, db = 30, 5.8
        settings = dict(
            steps=steps,
            limit=db,
            direct=int(echo[0]) if echo else None,
            aim=0.947 if style == "clear" else 0.928 if contextual else None,
        )

        def equalize():
            return word_tone.match(model, source, voice, left, right, **settings)

        if passes is None:
            wet, fit = equalize()
        else:
            (wet, fit), hit = passes.equalize(
                source, voice, left, right, settings, equalize
            )
            if hit:
                patch["reused_tone"] = True
        if fit:
            # The EQ already protects the attack, release and local power.
            voice[left:right] = wet
            patch["tone"] = fit
            voice = word_flow.fill(old, voice, mask, band / master_gain, 0.19)
    if style == "clear" and recording is None:
        voice[left:right] = word_texture.articulation(
            voice[left:right], band[left:right] / master_gain, phones, mask[left:right]
        )
    voice = limit(band, voice, old, master_gain, mask)
    changed = np.flatnonzero(mask > 0)
    lo, hi = int(changed[0]), int(changed[-1] + 1)
    trial = master + (voice - old) * master_gain
    levels = word_review.error_db(master, trial, left, hi)
    # Try the stereo room first if there is space after the word, then
    # support a quiet ending even when the next word follows immediately.
    for action in ("room_rebalanced", "vocal_supported"):
        if action == "room_rebalanced":
            if extra < round(0.11 * RATE) or levels.get("low_db", 0.0) >= -1.0:
                continue
            corrected = word_flow.balance_release(
                old, voice, mask, band / master_gain, right
            )
        else:
            if levels.get("low_db", 0.0) >= -1.60:
                continue
            corrected = word_flow.support(old, voice, mask, band / master_gain)
        corrected = limit(band, corrected, old, master_gain, mask)
        adjusted = word_review.error_db(
            master, master + (corrected - old) * master_gain, left, hi
        )
        if (
            adjusted
            and adjusted["mean_absolute_db"] < levels["mean_absolute_db"]
            and adjusted["low_db"] > levels["low_db"]
            and adjusted["high_db"] <= max(1.0, levels["high_db"] + 0.35)
        ):
            voice, levels = corrected, adjusted
            patch[action] = True
    if word_flow.needs_ride(levels, echo=bool(echo)):
        smooth = word_flow.ride(old, voice, mask, band / master_gain)
        smooth = limit(band, smooth, old, master_gain, mask)
        adjusted = word_review.error_db(
            master, master + (smooth - old) * master_gain, left, hi
        )
        if word_flow.smoother(levels, adjusted):
            voice = smooth
            patch["level_before"] = levels
    selected = slice(lo, hi)
    parts = split(
        lead[selected],
        None if backing is None else backing[selected],
        voice[selected],
        mask[selected],
    )
    mix = master[selected] + (voice[selected] - old[selected]) * master_gain
    all_tracks = [mix, *parts]
    if rhythm is not None:
        for track, part in zip((lead, backing), parts):
            track[selected] = part
        master = fixed
        lo, hi = rhythm[0] - start, rhythm[1] - start
        selected = slice(lo, hi)
        selected_parts = [lead[selected]]
        if backing is not None:
            selected_parts.append(backing[selected])
        all_tracks = word_rhythm.finish(
            master[selected],
            selected_parts,
            initial[selected],
            master_gain,
            patch,
            limit,
            rhythm,
        )
        patch["sung_to_length"] = True
        mix = all_tracks[0]
        voice = initial.copy()
        voice[selected] = sum(all_tracks[1:])
    if any(not np.isfinite(x).all() or abs(x).max() >= 1.0 for x in all_tracks):
        raise ValueError(
            "Too little headroom on this cut. Adjust its boundaries or level."
        )
    patch["voice_fit"] = word_review.speaker(
        model, source[left:right], voice[left:right]
    )
    delivery = word_prosody.measure(source[left:right], voice[left:right])
    if delivery:
        patch["delivery"] = delivery
    if echo:
        first = slice(left, left + echo[0])
        patch["direct_fit"] = word_review.speaker(model, source[first], voice[first])
    final = master.copy()
    final[selected] = mix
    patch["flow"] = word_review.error_db(
        master, final, left if rhythm is None else lo, hi
    )
    if checker is not None:
        if passes is None:
            patch["recognized"] = checker.audit(voice, final, left, right, patch["new"])
        else:
            patch["recognized"], hit = passes.listen(
                checker, voice, final, left, right, patch["new"]
            )
            if hit:
                patch["reused_words"] = True
    if melody_check is not None:
        measured = melody_check(voice[left:right])
        if measured:
            patch["melody_check"] = measured
    return start + lo, start + hi, all_tracks


def refine_delivery(
    paths, patch, audio, placed, gain, model, checker, passes, melody_check
):
    """Rehearse just the winning word, keeping consonants and the band intact."""
    lo, hi, tracks = audio
    a, b = [round(t * RATE) for t in word_edits.audible_span(patch)]
    # A click-free splice leaves at least its end samples untouched.
    # Read those samples for measurement, never expand the write interval.
    if (
        not lo - 1 <= a < b <= hi + 1
        or b - a != len(placed)
        or patch.get("pitch_steps")
    ):
        return audio
    prior = patch.get("delivery")
    if not prior or prior["timing_ms"] < 10:
        return audio
    spot = slice(max(a, lo) - lo, min(b, hi) - lo)
    span = slice(max(a, lo) - a, min(b, hi) - a)
    first = max(0, a - round(1.38 * RATE))
    last = min(sf.info(paths[0]).frames, b + round(1.24 * RATE))
    if not first <= lo < hi <= last:
        return audio

    def read(path):
        return sf.read(path, start=first, stop=last, dtype="float32", always_2d=True)[0]

    base = read(paths[0])
    left, right = a - first, b - first
    active = slice(lo - first, hi - first)
    voice = sum(read(path) for path in paths[1:])
    voice[active] = sum(tracks[1:])
    full = base.copy()
    full[active] = tracks[0]
    word = voice[left:right]
    fresh, info = word_prosody.consider(
        placed, word, full[left:right], base[left:right], gain, limiter=limit
    )
    if not info or info["before_ms"] - info["after_ms"] < 1.6:
        return audio
    # Distribute the same linked change to lead and backing, preserving
    # their sharing of the synthesized voice even at a zero crossing.
    changed = [x.copy() for x in tracks]
    norm = np.sum(word * word, axis=1)
    factor = np.divide(
        np.sum(fresh * word, axis=1), norm, out=np.ones_like(norm), where=norm > 1.0e-10
    )
    for part in changed[2:]:
        part[spot] *= factor[span, None]
    changed[1][spot] = fresh[span] - sum(p[spot] for p in changed[2:])
    changed[0][spot] += gain * (fresh[span] - word[span])
    if any(not np.isfinite(x).all() or abs(x).max() >= 1 for x in changed):
        return audio
    voice[active] = sum(changed[1:])
    trial = voice[left:right]
    full[active] = changed[0]
    adjusted = dict(patch)
    adjusted["flow"] = word_review.error_db(base, full, lo - first, hi - first)
    adjusted["delivery"] = word_prosody.measure(placed, trial)
    if patch.get("voice_fit") is not None:
        adjusted["voice_fit"] = word_review.speaker(model, placed, trial)
    if patch.get("direct_fit") is not None and patch.get("direct_seconds"):
        stop = round(patch["direct_seconds"] * RATE)
        adjusted["direct_fit"] = word_review.speaker(model, placed[:stop], trial[:stop])
    if melody_check and patch.get("melody_check"):
        adjusted["melody_check"] = melody_check(trial)
    if not word_prosody.keep(patch, adjusted):
        return audio
    if checker:
        if passes is not None:
            heard, hit = passes.listen(checker, voice, full, left, right, patch["new"])
            adjusted["reused_words"] = hit
        else:
            heard = checker.audit(voice, full, left, right, patch["new"])
        adjusted["recognized"] = heard
        if not word_prosody.keep(patch, adjusted):
            return audio
    adjusted["accent_fit"] = info
    patch.update(adjusted)
    return lo, hi, changed


def write_outputs(paths, dests, patches):
    """Block copy. Do not reclock or normalize any unedited frames."""
    with ExitStack() as stack:
        inputs = [stack.enter_context(sf.SoundFile(p)) for p in paths]
        outputs = [
            stack.enter_context(
                sf.SoundFile(p, "x", RATE, 2, subtype="PCM_24", format="FLAC")
            )
            for p in dests
        ]
        for offset in range(0, len(inputs[0]), 65536):
            blocks = [f.read(65536, dtype="float32") for f in inputs]
            end = offset + len(blocks[0])
            for a, b, signals in patches:
                l, r = max(a, offset), min(b, end)
                if r > l:
                    for part, out in zip(signals, blocks):
                        out[l - offset : r - offset] = part[l - a : r - a]
            for f, block in zip(outputs, blocks):
                f.write(block)


def publish(root, temp, info, text):
    # A directory is reserved atomically. The mix is made visible last.
    i = 1
    while True:
        folder = root / f"Lyric edit {i:03d}"
        i += 1
        if any(root.glob(folder.name + ".*")):
            continue
        try:
            folder.mkdir()
            break
        except FileExistsError:
            continue
    (temp / "take.json").write_text(
        json.dumps(info, indent=2, ensure_ascii=False) + "\n"
    )
    (temp / "take.lrc").write_text(text, encoding="utf-8")
    created = []
    try:
        for f in (temp / "parts").iterdir():
            dst = folder / f.name
            os.link(f, dst)
            created.append(dst)
        for ext in (".lrc", ".json", ".flac"):
            dst = folder.with_suffix(ext)
            os.link(temp / ("take" + ext), dst)
            created.append(dst)
    except OSError:
        for p in reversed(created):
            p.unlink(missing_ok=True)
        if not any(folder.iterdir()):
            folder.rmdir()
        raise
    return folder.with_suffix(".flac")


def perform(opts, engine, root, latest, assets, phrases, patches, *, until=None):
    """Make stereo patches for both the short audition and a complete edit."""
    source = root / "vocals.flac"
    paths = [latest / stem_audio.GENERATED_MIX, latest / "Singing.flac"]
    if (latest / "Backing.flac").is_file():
        paths.append(latest / "Backing.flac")
    if (
        stem_audio.format_of([source, *paths, *stem_audio.generated_files(latest)])
        != RATE
    ):
        raise ValueError("This edit needs synchronized 44.1 kHz stereo tracks.")
    duration = sf.info(source).duration
    metadata = json.loads((latest / "Performance.json").read_text())
    gain = float(metadata.get("master_gain", 1.0))
    if not math.isfinite(gain) or gain <= 0:
        raise ValueError("Unknown gain on this performance.")
    engine.tell(4, "Checking the isolated vocal against the word boundaries")
    reviewed = opts.get("cuts", [])
    adjust_cuts(patches, reviewed, duration, validate=False)
    mapped = word_timing.timings(source, phrases, patches)
    # Do not let neighboring edits steal a syllable from a reviewed word.
    for i, (l, r) in enumerate(zip(mapped, mapped[1:])):
        if l["end"] <= r["start"]:
            continue
        if not l.get("reviewed") and not r.get("reviewed") and r.get("detected_delivery"):
            # Late recognition can make the preceding lyric borrow most of
            # the scream. Keep the audible attack on the new word.
            l["end"] = r["start"]
        elif not l.get("reviewed") and not r.get("reviewed") and l.get("detected_delivery"):
            r["start"] = l["end"]
        elif not l.get("reviewed") and not r.get("reviewed"):
            boundary = (patches[i]["end"] + patches[i + 1]["start"]) * 0.5
            l["end"] = min(l["end"], boundary)
            r["start"] = max(r["start"], boundary)
        elif not l.get("reviewed"):
            l["end"] = r["start"]
        elif not r.get("reviewed"):
            r["start"] = l["end"]
    patches = adjust_cuts(mapped, [], duration)
    phrasing = word_edits.phrasing_plan(
        patches, sf.info(source).frames, opts.get("_preview_neighbors")
    )
    # Adjacent replacements can change which reading of a word is sung.
    # Record only revised context so unchanged confirmed takes remain reusable.
    others = opts.get("_preview_neighbors") or []
    for i, patch in enumerate(patches):
        patch.pop("reading_context", None)
        if patch.get("pitch_only") or patch.get("pronounce") or patch.get("sample"):
            continue
        units = phrases[patch["phrase"]]["units"]
        context = word_phones.edited_neighbors(
            units, patch, [*others, *patches[max(0, i - 1):i + 2]]
        )
        if context != word_phones.neighbors(units, patch["first"], patch["last"]):
            patch["reading_context"] = list(context)
    kept = word_reuse.retained(root, paths, opts, patches, gain, phrasing)
    prompt = None
    reader = None
    letters = None
    model = None
    guides = None
    last_sung = max(
        (i for i, p in enumerate(patches) if i not in kept and not p.get("pitch_only")),
        default=-1,
    )
    if last_sung >= 0:
        from local_rvc import Pitch
        import torch

        torch.set_num_threads(5)
        tracker = Pitch(assets / "RVC")
        ranks = word_studio.prompt_indices(source, phrases)
        if not ranks:
            raise ValueError("A vocal take with at least one lead phrase is required.")
        prompt = ranks[min(1, len(ranks) - 1)]
        references = word_register.References(source, phrases, ranks)
        singer = word_studio.WordSinger(
            assets, source, phrases[prompt], root / ".generated-phrases"
        )
        dictionary = singing.dictionary(assets / "cmudict.dict")
        import word_diction

        # Spelling belongs to the project. Per-cut phonemes belong only to
        # the two local singers. Keep them out of captions and word checks.
        import word_recording

        recordings = {}
        pronunciations = {}
        for i, patch in enumerate(patches):
            if i in kept or patch.get("pitch_only"):
                continue
            alias = None
            if word_samples.assignment(patch):
                item = recordings[i] = word_recording.Recording(root, patch)
                if item.mode == "guide":
                    alias = word_recording.pronounce(
                        patch, item.entry, singer.dictionary, dictionary
                    )
                else:
                    # The word itself comes from this recording. Keep rare
                    # spellings out of the text-only singer's pronunciation checks.
                    alias = "ah"
            if not alias:
                context = patch.get("reading_context") or word_phones.neighbors(
                    phrases[patch["phrase"]]["units"], patch["first"], patch["last"]
                )
                alias = word_diction.spelling(patch, singer.dictionary, dictionary, neighbors=context)
            pronunciations[i] = dict(patch, pronounce=alias) if alias else patch
        word_studio.register_pronunciations(singer, dictionary, pronunciations.values())
        if word_edits.has_phrase_voice(assets):
            guides = word_context.Guides(
                assets, source, root / ".generated-phrases", dictionary
            )
        singers = {prompt: singer}

        def using(index):
            if index not in singers:
                singers[index] = word_studio.WordSinger(
                    assets,
                    source,
                    phrases[index],
                    root / ".generated-phrases",
                    shared=singer.shared,
                )
            return singers[index]

        if (
            opts.get("match_tone", True)
            and model_store.ready(engine.APP, "tone")
        ):
            import vocal_review

            model = vocal_review.model(assets)
    if (
        opts.get("check_words", False)
        and any(
            word_edits.check_english(p)
            and (i not in kept or p.get("pitch_steps") or i in phrasing)
            for i, p in enumerate(patches)
        )
        and model_store.ready(engine.APP, "turbo")
    ):
        engine.tell(7, "Loading local pronunciation check")
        reader = word_review.Reader(engine.APP)
        import word_verify

        letters = word_verify.TakeLetters(assets / "align.pth")
    passes = (
        word_cache.Passes(root, assets, engine.APP)
        if until is None or opts.get("_final_preview")
        else None
    )
    rendered = []
    repeats = {}
    for i, p in enumerate(patches):
        count = len(patches)
        message = f"{i + 1} of {count}  ·  {p['old']} → {p['new']}"
        if i in kept:
            engine.tell(8 + int(82 * i / count), "Keeping previous take  ·  " + message)
            meta, audio = kept[i]
            p.update(meta)
            rendered.append(audio)
            continue
        if p.get("pitch_only"):
            engine.tell(
                8 + int(82 * i / count),
                "Changing melody  ·  " + p["old"] + "   " + word_edits.pitch_label(p),
            )
            rendered.append(None)
            continue
        engine.tell(8 + int(82 * i / count), "Singing  ·  " + message)
        phrase = phrases[p["phrase"]]
        checker = reader if word_edits.check_english(p) else None
        recording = recordings.get(i)
        direct_voice = recording is not None and recording.mode == "voice"
        space = phrasing.get(i)
        target = space[5] - space[4] if space else None
        p["lyric_fit"] = word_fit.assess(
            p, lex=singer.dictionary, ms=round(target * 1000 / RATE) if target else None
        )
        q = word_studio.make_phrase(
            tracker, source, phrase, pronunciations[i], dictionary, target_frames=target
        )
        reference = word_timing.extract(source, p["start"], p["end"])
        placed = (
            word_voice.compress(reference, target)
            if space and target != len(reference)
            else reference
        )
        melody_check = (
            word_context.measure_melody(tracker, reference) if checker else None
        )
        blend = word_edits.voicing(p)
        delivery = word_edits.delivery(p)
        if (
            recording is not None
            and not direct_voice
            and recording.style == "scream"
            and blend == "auto"
        ):
            blend = "shout"
        layered = (
            not delivery and blend not in ("plain", "shout", "clear")
            and opts.get("harmonies", True)
            and word_studio.octave_layer(reference, q)
        )
        # A nearby chorus can contain two singers. Start with a clear lead,
        # then try a closer register when the words did not come through.
        chosen_reference = references.choose(q, p, False)
        lead = using(chosen_reference)
        phones = singing.phones(" ".join(w for w, n in q["units"]), dictionary)
        guide_phrase = word_studio.rehearse(q, phones)
        if guide_phrase is not q:
            p["rehearsal_frames"] = sum(d for _, d in guide_phrase["units"])
        take = word_edits.take_number(p)
        if take != 1:
            guide_phrase = dict(guide_phrase, take_seed=word_edits.TAKES[take - 1])
        method = word_edits.guide(p)
        note_guide = "hold" if method == "hold" else "notes"
        if method == "hold":
            guide_phrase = dict(guide_phrase, hold_final=True)
        if not guides and method in word_context.CONTEXT_GUIDES and not direct_voice:
            raise ValueError(
                "The phrase voice is unavailable. Try Auto guide or Note guide."
            )
        wave = None
        double = None
        engine.tell(
            8 + int(82 * (i + 0.33) / count), "Matching stereo tone  ·  " + message
        )
        next_time = next(
            (v["start"] for v in phrases[p["phrase"] + 1 :] if v["start"] > p["end"]),
            duration,
        )
        if p["last"] < len(phrase["units"]):
            next_time = p["end"]
        if i + 1 < count:
            next_time = min(next_time, patches[i + 1]["start"])
        if p.get("context") and p["last"] < len(phrase["units"]):
            # Reviewed cuts can lie earlier than the cue containing them.
            next_time = max(
                next_time,
                phrase["start"]
                + sum(d for w, d in phrase["units"][: p["last"]]) / singing.FPS,
            )
            if i + 1 < count:
                next_time = min(next_time, patches[i + 1]["start"])
        # An audible chorus syllable can guide another performance on the
        # same melody. Preserve each occurrence's own timing and ensemble.
        if until is not None:
            next_time = min(next_time, until)
        if "next_call" in p:
            next_time = min(next_time, max(p["end"], p["next_call"]))
        if delivery and method in ("auto", *word_edits.NOTE_GUIDES):
            # A rough call has no reliable note to retune. Use a short
            # pronunciation, then fit its vowels to this occurrence only.
            label = word_edits.TECHNIQUES[delivery]
            engine.tell(8 + int(82 * (i + .43) / count), label + "  ·  " + message)
            p.pop("rehearsal_frames", None)
            p.update(guide_used=note_guide, guide_phrase=chosen_reference)
            sung = word_harsh.guide(lead, guide_phrase, phones)
            rendered.append(build_patch(
                paths, source, p, next_time, model, sung, phones, gain,
                style=delivery, checker=checker, passes=passes,
                rhythm=space, recording=recording,
            ))
            continue
        result = []
        prior_key = (
            word_edits.clean(p["old"]),
            tuple(phones),
            layered,
            p.get("reference", "auto"),
            p.get("rehearsal_frames", 0),
            take,
            blend,
            method,
            tuple((word_samples.assignment(p) or {}).items()),
        )
        prior = repeats.get(prior_key)
        share = prior is not None and word_studio.same_melody(prior[0], q)
        styles = word_texture.styles(reference)
        if share and "front" in styles:
            styles = ["front"] + [s for s in styles if s != "front"]
        repeat = (
            word_echo.plan(source, q, p["start"], p["end"], next_time - p["end"])
            if blend == "auto"
            else None
        )
        if repeat and not layered and not share:
            rapid, lag = repeat
            if method == "hold":
                rapid = dict(rapid, hold_final=True)
            if take != 1:
                rapid = dict(rapid, take_seed=word_edits.TAKES[take - 1])
            span = rapid["units"][0][1]
            if span >= 7 * max(1, sum(phone in singing.VOWELS for phone in phones)):
                styles = ["echo front", "echo", *styles[:2]]
        # A contextual line preserves the ensemble. A short guide often
        # places a new consonant more accurately. Only the time of this cut
        # goes into the saved song. The note singer remains a fallback.
        contextual = word_context.choices(p, phones) if guides else []
        rough = styles[0] == "shout" and not layered
        if rough and method == "auto" and "word" in contextual:
            # Audition a single shout first. A whole phrase may soften it
            # to match the melodic lines before and after the scream.
            contextual = ["word"] + [x for x in contextual if x != "word"]
            if checker and blend == "auto":
                contextual.insert(1, "direct")
        if method == "auto" and (
            blend == "clear" or styles[0].startswith("echo") or (share and blend == "auto")
        ):
            contextual = []
        if (
            contextual
            and method == "auto"
            and checker
            and blend == "auto"
            and not layered
            and 0.37 <= p["end"] - p["start"] <= 2.0
            and word_voice.roughness(reference.mean(1)) < 0.60
        ):
            contextual.append("contour")
        low_curve = None
        if (
            method == "auto"
            and contextual
            and layered
            and blend in ("auto", "harmony")
            and 0.58 <= p["end"] - p["start"] <= 2.4
            and not space
        ):
            contextual.insert(0, "ensemble")
        if not direct_voice and (
            method == "octaves"
            or (layered and ("ensemble" in contextual or method == "contour"))
        ):
            try:
                low_curve = word_context.lower_melody(
                    word_context.pitch_curve(tracker, source, p["start"], p["end"])
                )
            except ValueError:
                pass
            if low_curve is None and method == "octaves":
                raise ValueError(
                    "No clear switch between two registers here. Try Ensemble or Pitch guide."
                )
            if low_curve is not None and method == "auto":
                contextual[:0] = ["octaves", "contour"]
                if checker and not space and word_context.repeat_key(p) is not None:
                    contextual.insert(1, "repeat")
        if low_curve is not None and layered and not space:
            melody_check = word_context.measure_duet(tracker, reference)
        repeat_contour = False
        related = opts.get("_related") or patches
        current = opts.get("_index", 0) + i
        fit_gap = False
        gap_take = None
        if direct_voice:
            engine.tell(
                8 + int(82 * (i + 0.48) / count), "Fitting recording  ·  " + message
            )
            cut = dict(p, guide_used="recording")
            cut.pop("rehearsal_frames", None)
            # A delay is part of the arrangement, not a held syllable.
            # Fit imported speech to the direct note and regenerate only
            # the repeat. A word taken from this song may already echo.
            direct_echo = None
            if (
                repeat
                and not layered
                and not share
                and styles[0].startswith("echo")
                and not space
                and recording.entry["origin"] in ("file", "tts", "mic")
                and recording.style == "auto"
                and 0.32 * len(recording.audio)
                <= span * 512
                <= 8.5 * len(recording.audio)
            ):
                direct_echo = lag, span
            sung = recording.voice(
                placed[: span * 512] if direct_echo else placed, tracker, cut
            )
            # A direct voice assignment includes the user's own performance.
            target_style = "plain" if blend == "auto" or blend in word_edits.TECHNIQUES else blend
            check = (
                word_context.measure_melody(tracker, placed)
                if space and checker
                else melody_check
            )
            audio = build_patch(
                paths,
                source,
                cut,
                next_time,
                model,
                sung,
                phones,
                gain,
                style=target_style,
                echo=direct_echo,
                checker=checker,
                melody_check=check,
                passes=passes,
                rhythm=space,
            )
            result.append((word_review.rank(cut), cut, audio))
            contextual = []
            styles = []
        for attempt, kind in enumerate(contextual):
            direct = kind == "direct"
            if direct:
                # The singer may already have supplied the grit. Try its
                # original consonants if added distortion hid the word.
                if not any(c.get("style") == "shout" for _, c, _ in result):
                    continue
                kind = "word"
            alternative = None
            if kind == "repeat":
                try:
                    alternative = word_context.other_lower_part(
                        guides,
                        tracker,
                        phrases,
                        related,
                        current,
                        q,
                        phones,
                        dictionary,
                        fit_gap=fit_gap,
                    )
                    if alternative is None:
                        extra_refs = word_timing.matching_cuts(
                            source,
                            phrases,
                            p,
                            {(v["phrase"], v["first"]) for v in related},
                        )
                        if extra_refs:
                            related = [*related, *extra_refs]
                            alternative = word_context.other_lower_part(
                                guides,
                                tracker,
                                phrases,
                                related,
                                current,
                                q,
                                phones,
                                dictionary,
                                fit_gap=fit_gap,
                            )
                except (ValueError, ImportError, OSError, RuntimeError):
                    continue
                if alternative is None:
                    continue
                kind = "octaves"
            curve = low_curve if kind in ("octaves", "contour") else None
            if kind == "contour" and curve is None:
                try:
                    curve = word_context.pitch_curve(
                        tracker, source, p["start"], p["end"]
                    )
                except ValueError:
                    if method == "auto":
                        continue
                    raise
                # The strongest pitch often jumps between singers in a duet.
                if method == "auto" and np.ptp(np.percentile(curve, [10, 90])) > 8:
                    continue
            ref = (
                chosen_reference
                if p.get("reference", "auto") != "auto"
                else p["phrase"]
            )
            cut = dict(p, guide_used=kind, guide_phrase=ref)
            if curve is not None and low_curve is not None:
                cut["lower_register"] = True
            if alternative is not None:
                if alternative[0] < len(opts.get("_related") or patches):
                    cut["repeat_guide"] = alternative[0]
                cut["lower_reference_time"] = related[alternative[0]]["start"]
            previous = None
            level = 9
            if kind in ("ensemble", "octaves"):
                previous = sum(
                    word_timing.extract(t, p["start"], p["end"]) for t in paths[1:]
                )
                cut["ensemble_step"] = level
            if repeat_contour and kind == "contour":
                cut["guide_take"] = 2
            cut.pop("rehearsal_frames", None)
            voicing = blend if blend != "auto" else "texture" if layered else "front"
            engine.tell(
                8 + int(82 * (i + 0.33 + 0.062 * attempt) / count),
                (
                    "Doubling the chorus with a matching lower part"
                    if alternative is not None
                    else "Singing the lower part and harmonies"
                    if kind == "octaves"
                    else "Checking the unprocessed shout"
                    if direct
                    else "Matching the reconstructed ensemble"
                    if kind == "ensemble"
                    else "Fitting the word between the generated vocals"
                    if kind == "infill"
                    else "Singing with the line"
                    if kind == "phrase"
                    else "Following the isolated pitch"
                    if kind == "contour"
                    else "Singing just this word"
                )
                + "  ·  "
                + message,
            )
            try:
                request = cut
                if cut.get("guide_take"):
                    request = dict(request, take=cut["guide_take"])
                if pronunciations[i] is not p:
                    request = dict(request, pronounce=pronunciations[i]["pronounce"])
                sung = guides.render(
                    phrase,
                    request,
                    phones,
                    kind,
                    phrases[ref] if p.get("reference", "auto") != "auto" else None,
                    curve=curve,
                    target_frames=target,
                    previous=previous,
                    level=level,
                    other_lead=alternative[1] if alternative is not None else None,
                    tracker=tracker if kind in ("octaves", "infill") else None,
                    tracks=paths[1:] if kind == "infill" else None,
                    report=cut,
                    alternate=(
                        phrases[related[alternative[0]]["phrase"]],
                        related[alternative[0]],
                    )
                    if alternative
                    else None,
                )
                if (
                    cut.get("register_check", {}).get("method") == "sung guide"
                    and blend == "auto"
                ):
                    voicing = "front"
                if direct:
                    cut["direct_shout"] = True
                elif (
                    blend == "auto" and rough and word_context.has_grit(reference, sung)
                ):
                    voicing = "shout"
                if not layered and not delivery and voicing not in ("harmony", "shout"):
                    sung = word_context.match_register(tracker, placed, sung, cut)
                if curve is not None and not space:
                    gap = word_prosody.syllable_gap(
                        sung, placed, curve, cut["lyric_fit"]
                    )
                    if gap:
                        cut["syllable_gap"] = gap
                        fit_gap = gap["early_or_late"]
                gap_source = dict(cut) if cut.get("syllable_gap", {}).get("early_or_late") else None
                audio = build_patch(
                    paths,
                    source,
                    cut,
                    next_time,
                    model,
                    sung,
                    phones,
                    gain,
                    style=delivery or voicing,
                    checker=checker,
                    melody_check=word_context.measure_melody(tracker, placed)
                    if space and checker
                    else melody_check,
                    passes=passes,
                    rhythm=space,
                    recording=recording,
                )
            except (ValueError, ImportError, OSError, RuntimeError) as err:
                if method != "auto":
                    raise ValueError(f"{err} Try the note guide.") from err
                p["guide_error"] = "Could not use that phrase. Tried another guide."
                continue
            result.append((word_review.rank(cut), cut, audio))
            heard = cut.get("recognized", {})
            if (gap_source and gap_take is None and method == "auto" and blend == "auto"
                    and take == 1 and not space and not recording and not cut.get("pitch_steps")
                    and word_prosody.clear_take(cut)):
                # The word, singer and tune already work. Compare another
                # occurrence of this melody if available. A missing repeat
                # is no reason to render every other voice from scratch.
                gap_take = cut, gap_source, sung, curve, voicing
                styles = []
                if "repeat" in contextual[attempt + 1:]:
                    contextual[attempt + 1:] = ["repeat"]
                    continue
                break
            if (
                not checker
                or blend != "auto"
                or (
                    heard.get("mix")
                    and (cut.get("voice_fit") or 1.0) >= 0.90
                    and not (fit_gap and "repeat" in contextual[attempt + 1 :])
                    and (
                        low_curve is None
                        or (
                            heard.get("vocal")
                            and cut.get("melody_check", {}).get("median", 0) <= 1.2
                        )
                    )
                )
            ):
                styles = []
                break
            if (
                method == "auto"
                and kind == "contour"
                and take == 1
                and cut.get("syllable_checks")
                and not repeat_contour
            ):
                # If only one syllable went off key and the corrected
                # version still isn't clear, try one natural performance.
                repeat_contour = True
                contextual.append("contour")
        if method in word_context.CONTEXT_GUIDES:
            styles = []
        if styles:
            # Keep each singer warm across a series of edits. On the last
            # word, make room for the note model before opening its weights.
            # An optional final retry can still reopen the phrase voice.
            if i == last_sung and guides:
                guides.release()
            primary_style = styles[0]
            wave = lead.sing(guide_phrase)
            if layered:
                upper = dict(
                    guide_phrase, pitches=[z + 12 for z in guide_phrase["pitches"]]
                )
                double = using(ranks[0]).sing(upper)
            if blend != "auto":
                # Keep a manually auditioned voice even if the recognizer
                # prefers a different arrangement or an earlier repeated guide.
                share = False
                styles = [blend]
            elif not checker:
                styles = styles[:1]
            else:
                if (
                    not layered and not rough and not repeat and not share and not space
                    and not recording and not delivery and method in ("auto", *word_edits.NOTE_GUIDES)
                    and .21 <= p["end"] - p["start"] <= 2.4
                    and not any(c.get("recognized", {}).get("mix") for _, c, _ in result)
                ):
                    styles.insert(0, "clear")
                span_samples = round(RATE * p["end"]) - round(RATE * p["start"])
                if not repeat and word_voice.delayed_release(
                    wave, span_samples, phones
                ):
                    styles.append("release")
                if (
                    layered
                    and p.get("reference", "auto") == "auto"
                    and "front" in styles
                ):
                    styles.append("alternate")
        alternate_wave = None
        for index, style in enumerate(styles):
            cut = dict(p, guide_phrase=chosen_reference, guide_used=note_guide)
            guide, upper = wave, double
            if style == "release":
                if any(c.get("recognized", {}).get("mix") for _, c, _ in result):
                    continue
                cut["full_release"] = True
                style = (
                    "plain"
                    if primary_style == "close"
                    else ("rasp" if "rasp" in styles else "front")
                )
            if style == "alternate":
                if any(
                    c.get("recognized", {}).get("mix")
                    or c.get("recognized", {}).get("vocal")
                    for _, c, _ in result
                ):
                    break
                nearby = references.choose(q, p, True)
                if nearby == chosen_reference and result:
                    break
                cut["guide_phrase"] = nearby
                cut["alternate_reference"] = True
            if index or style == "clear":
                engine.tell(
                    8 + int(82 * (i + 0.49 + 0.11 * index) / count),
                    ("Checking consonants  ·  " if style == "clear" else "Checking another vocal take  ·  ") + message,
                )
            if share and style == "front" and not cut.get("full_release"):
                guide, upper = prior[1], prior[2]
                cut["repeat_guide"] = prior[3]
                cut["guide_phrase"] = prior[4]
            echo = None
            try:
                if style == "alternate":
                    alternate_wave = guide = using(nearby).sing(guide_phrase)
                    style = "front"
                if style in ("echo", "echo front"):
                    guide = lead.sing(rapid)
                    echo = (lag, span)
                out = build_patch(
                    paths,
                    source,
                    cut,
                    next_time,
                    model,
                    guide,
                    phones,
                    gain,
                    double=upper,
                    style=style,
                    checker=checker,
                    echo=echo,
                    melody_check=melody_check,
                    passes=passes,
                    recording=recording,
                )
            except ValueError:
                if index + 1 < len(styles) or result:
                    continue
                raise
            result.append((word_review.rank(cut), cut, out))
            hits = cut.get("recognized", {})
            if (
                hits.get("mix")
                and hits.get("vocal")
                and (cut.get("voice_fit") or 1.0) >= 0.9
                and (cut.get("direct_fit") or 1.0) >= 0.9
            ):
                break
        if not result:
            raise ValueError(
                "No usable vocal take for this edit. Check the word timing."
            )
        def finish(candidate, rendered):
            # A consonant-led take already has its attack shaped around
            # the new syllables. Reapplying the old word's accent here can
            # suppress the opening stop, especially across a syllable change.
            if candidate.get("delivery_used") or candidate.get("style") == "clear":
                return rendered
            if (checker or model is not None) and not candidate.get("sample_info", {}).get("kept_tone"):
                rendered = refine_delivery(
                    paths, candidate, rendered, placed, gain, model, checker, passes,
                    word_context.measure_melody(tracker, placed) if space and checker else melody_check,
                )
            return word_overtones.refine(
                paths, source, candidate, rendered, gain, model, checker, passes, tracker,
                melody_check, limit,
            )

        if i == last_sung:
            word_studio.release(singers.values())
        best = max(result, key=lambda item: item[0])
        if checker and letters is not None and not recording and not delivery and not share:
            best = letters.choose(result, best)
        _, chosen, audio = best
        audio = finish(chosen, audio)
        if (
            checker and guides and not layered and not recording and not space
            and not share and "word" in contextual and not gap_take
            and not chosen.get("letter_choice")
            and word_review.retry_word(chosen)
        ):
            # Keep a successful performance and every explicit voice choice.
            # For a missed short word, try a different delivery on exactly
            # the same beat, then judge the actual audio including the band.
            engine.tell(
                8 + int(82 * (i + 0.81) / count),
                "Checking a clearer delivery  ·  " + message,
            )
            trial = dict(p, guide_used="word", guide_phrase=p["phrase"], guide_take=3)
            try:
                sung = guides.render(
                    phrase, dict(pronunciations[i], take=trial["guide_take"]),
                    phones, "word", report=trial,
                )
                style = "shout" if rough and word_context.has_grit(reference, sung) else "front"
                if style != "shout":
                    sung = word_context.match_register(tracker, placed, sung, trial)
                candidate = build_patch(
                    paths, source, trial, next_time, model, sung, phones, gain,
                    style=style, checker=checker, melody_check=melody_check, passes=passes,
                )
                if sum(trial["recognized"].values()) >= 2:
                    candidate = finish(trial, candidate)
                result.append((word_review.rank(trial), trial, candidate))
                if word_review.clearer_word(chosen, trial):
                    chosen, audio = trial, candidate
            except (ValueError, ImportError, RuntimeError, OSError):
                # The optional retry must never invalidate a usable first take.
                pass
        if gap_take is not None and chosen is gap_take[0]:
            _, trial, guide, contour, style = gap_take
            try:
                fit = word_prosody.fit_syllable(
                    guide, placed, contour, trial["lyric_fit"], trial["syllable_gap"]
                )
                if fit is not None:
                    revised, trial["syllable_gap"] = fit
                    engine.tell(8 + int(82 * (i + 0.78) / count), "Checking syllable timing  ·  " + message)
                    candidate = build_patch(
                        paths, source, trial, next_time, model, revised, phones, gain,
                        style=style, checker=checker, melody_check=melody_check, passes=passes,
                    )
                    candidate = finish(trial, candidate)
                    result.append((word_review.rank(trial), trial, candidate))
                    if word_prosody.keep_syllable(chosen, trial):
                        chosen, audio = trial, candidate
            except (ValueError, RuntimeError, OSError):
                # A failed optional timing comparison keeps the checked take.
                pass
        p.update(chosen)
        p["variants"] = len(result)
        p["checks"] = [
            dict(
                style=c["style"],
                guide_used=c.get("guide_used", "notes"),
                register_check=c.get("register_check"),
                melody_check=c.get("melody_check"),
                delivery=c.get("delivery"),
                syllable_gap=c.get("syllable_gap"),
                guide_take=c.get("guide_take"),
                full_release=c.get("full_release", False),
                guide_phrase=c.get("guide_phrase"),
                voice_fit=c.get("voice_fit"),
                direct_fit=c.get("direct_fit"),
                recognized=c.get("recognized"),
                flow=c["flow"],
            )
            for _, c, _ in result
        ]
        heard = p.get("recognized", {})
        if (
            not share
            and p.get("guide_used") in word_edits.NOTE_GUIDES
            and (heard.get("mix") or heard.get("vocal"))
        ):
            saved_wave = alternate_wave if p.get("alternate_reference") else wave
            repeats[prior_key] = (q, saved_wave, double, i, p["guide_phrase"])
        rendered.append(audio)
    # Balancing and line checks need only the audio, tone and lyric readers.
    # This also handles a final scream or recorded word that skipped ranking.
    if last_sung >= 0:
        word_studio.release(singers.values())
        if guides:
            guides.release()
        letters = None
    for i, cut in enumerate(patches):
        checker = reader if word_edits.check_english(cut) else None
        if i in phrasing and not cut.get("sung_span"):
            rendered[i] = word_rhythm.apply(
                paths,
                gain,
                cut,
                limit,
                phrasing[i],
                rendered[i],
                None
                if cut.get("pitch_steps") and not cut.get("_kept_pitch")
                else checker,
            )
        if cut.get("pitch_steps") and not cut.pop("_kept_pitch", False):
            rendered[i] = word_pitch.apply(
                paths, gain, cut, limit, rendered[i], checker
            )
        if (
            (
                opts.get("_finish_balance")
                or opts.get("_final_preview")
                and (checker is not None or model is not None)
            )
            and i not in kept
            and not cut.get("pitch_only")
            and (word_edits.balance(cut) != "raw" or word_edits.fine(cut))
        ):
            import word_balance

            mode = word_edits.balance(cut)
            passage = word_balance.Passage(paths, gain, cut, rendered[i])
            if mode == "smooth":
                passage.protect_words(checker, model, passes=passes)
            if not opts.get("_finish_balance"):
                continue
            rendered[i], report = passage.make(mode)
            word_balance.finish(cut, mode, report)
            if word_edits.fine(cut):
                import word_fine
                rendered[i] = word_fine.apply(cut, gain, rendered[i])
            if report or cut.get("control_fit"):
                word_balance.verify(paths, cut, rendered[i], model, checker, passes=passes)
    word_line.audit(paths, patches, rendered, reader, engine.tell)
    return paths, gain, prompt, len(kept), patches, rendered


def render(opts, engine, root, latest, assets, phrases):
    base = (latest / "Lyrics.lrc").read_text(encoding="utf-8-sig")
    lyrics = opts["new_text"]
    melody = opts.get("sheet_melody", [])
    patches = word_edits.plans(
        base,
        lyrics,
        phrases,
        opts.get("words_only", True),
        melody,
        samples=opts.get("cuts"),
    )
    for cut in patches:
        if not cut.get("pitch_only"):
            cut["mix_balance"] = word_edits.balance(cut)
    paths, gain, prompt, retained, patches, rendered = perform(
        dict(opts, _finish_balance=True), engine, root, latest, assets, phrases, patches
    )
    info = dict(
        base=latest.name,
        # This field selects the generated *band* and separate faders.
        original_recording=False,
        vocal_inserts=sorted(
            {
                p["sample_info"]["origin"]
                for p in patches
                if p.get("sample_info", {}).get("mode") == "voice"
            }
        ),
        contains_isolated_vocal=any(
            p.get("sample_info", {}).get("mode") == "voice"
            and p["sample_info"]["origin"] == "isolated"
            for p in patches
        ),
        voice=" + ".join(
            (
                ["YingMusic-Singer-Plus"]
                if any(
                    p.get("guide_used") in word_context.CONTEXT_GUIDES for p in patches
                )
                else []
            )
            + (
                ["SoulX-Singer"]
                if any(
                    not p.get("pitch_only") and p.get("guide_used", "notes") in word_edits.NOTE_GUIDES
                    for p in patches
                )
                else []
            )
            + (
                ["assigned vocal recordings"]
                if any(p.get("guide_used") == "recording" for p in patches)
                else []
            )
            + ["reconstructed stereo harmonies"]
        ),
        lead_mode="word_studio",
        sample_rate=RATE,
        master_gain=gain,
        reference_phrase=prompt,
        retained=retained,
        words_only=bool(opts.get("words_only", True)),
        match_tone=bool(opts.get("match_tone", True)),
        check_words=bool(opts.get("check_words", False)),
        sheet_melody=melody,
        editor_text=lyrics,
        changes=patches,
        changed_samples=[[a, b] for a, b, _ in rendered],
        note="Local word synthesis with the generated band. WavLM was used to fit the EQ where indicated. Fit values are not independent voice or lyric scores.",
    )
    engine.tell(92, "Saving the edited performance and separate vocal tracks")
    captions = opts.get("caption_text") or word_edits.captions(
        root, latest.name, lyrics
    )
    info["reviewed_captions"] = captions.strip() != lyrics.strip()
    with tempfile.TemporaryDirectory(dir=root, prefix=".words-") as tmp:
        temp = Path(tmp)
        (temp / "parts").mkdir()
        files = [temp / "take.flac", *[temp / "parts" / p.name for p in paths[1:]]]
        write_outputs(paths, files, rendered)
        file = publish(root, temp, info, captions)
    engine.tell(
        100,
        "Ready",
        result=str(root),
        edit=str(file),
        start=max(0, word_edits.audible_span(patches[0])[0] - 1.25),
        generated_band=True,
    )
