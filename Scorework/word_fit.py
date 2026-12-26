"""Estimate how replacement words fit the available sung rhythm.

This is a timing guide, not speech recognition or a rating of the singer.
It deliberately works without audio libraries in the desktop process. The
review window substitutes measured cut times for the initial cue estimate.
"""

from collections import ChainMap
from functools import lru_cache
from pathlib import Path
import platform_support as host
import math
import re
import unicodedata

import word_diction
import word_edits as we
import word_phones

DEFAULT = host.app_dir() / "models/performance/cmudict.dict"
# Duration budget in ms. Stops need a short closure and a release.
# Fricatives (especially a pair of them) need more time than most liquids.
CONSONANTS = {
    "CH": 66,
    "JH": 62,
    "TH": 54,
    "SH": 64,
    "ZH": 53,
    "S": 58,
    "Z": 46,
    "F": 51,
    "V": 39,
    "DH": 34,
    "HH": 31,
    "P": 36,
    "T": 35,
    "K": 37,
    "B": 33,
    "D": 32,
    "G": 33,
    "M": 38,
    "NG": 43,
    "N": 37,
    "R": 30,
    "L": 30,
    "W": 30,
    "Y": 26,
}


def dictionary(path):
    # The model manager can install or replace the dictionary while the
    # editor stays open. Do not retain a missing or outdated word list.
    path = Path(path)
    try:
        info = path.stat()
    except OSError:
        return {}
    return _load_dictionary(path, (info.st_dev, info.st_ino, info.st_size,
                                   info.st_mtime_ns, info.st_ctime_ns))


@lru_cache(maxsize=2)
def _load_dictionary(path, identity):
    return _parse(path)


def _parse(path, starts=()):
    lex = {}
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as f:
            for row in f:
                if starts and not row.startswith(starts):
                    continue
                word, _, phones = row.partition(" ")
                if not phones:
                    continue
                seq = phones.partition("#")[0].strip().split()
                if seq and all(p in word_phones.VALID for p in seq):
                    lex.setdefault(word.casefold(), seq)
    except OSError:
        pass
    return lex


def example_lexicon(path, cut):
    """Avoid building a whole lexicon in a one-shot spoken preview."""
    hint = cut.get("pronounce", "")
    if word_phones.manual(hint):
        return {}  # The selected entry already carries the exact sounds.
    raw = hint or cut["new"]
    if we.diction(cut) == "en" and re.fullmatch(r"[a-zA-Z]+[.!?,]*", raw):
        word = raw.rstrip(".!?,").lower()
        small = _parse(path, (word + " ", word + "("))
        if word in small:
            return small
    # Coinages, contractions, numbers and respellings can depend on
    # arbitrary other entries, including both halves of a compound.
    return dictionary(path)


def profile(text, language="en", lex=None):
    """Use the same per-cut pronunciation, including aliases, as the singer."""
    text = unicodedata.normalize("NFC", text).strip()
    if not text or len(text) > 1200:
        raise ValueError("Check a shorter lyric.")
    if lex is None:
        lex = dictionary(DEFAULT)
    local = ChainMap({}, lex)
    entry = dict(new=text, diction=language)
    if text.startswith("["):
        entry["pronounce"] = text
    words = word_diction.spelling(entry, local, {}) or text
    phones = []
    unsure = False
    for name in map(we.clean, we.TOKEN.findall(words)):
        seq = local.get(name) or local.get(name.replace("'", ""))
        if not seq:
            unsure = True
            seq = word_phones.aliases(name, local)
            if (
                seq == ["AH1"]
                and len(name) > 2
                and not lex
                and not word_phones.predict(name)
            ):
                # Fallback if both optional dictionaries are absent.
                count = max(1, len(re.findall("[aeiouy]+", name.rstrip("e"))))
                seq = ["K", "AH1"] + ["N", "AH0"] * (count - 1)
        phones.extend(seq)
    nuclei = [i for i, p in enumerate(phones) if p.rstrip("012") in word_phones.VOWELS]
    if not nuclei:
        raise ValueError("Try writing the sounds in Sing as.")
    stress = [int(phones[i][-1]) if phones[i][-1].isdigit() else 0 for i in nuclei]
    # Stress estimates from a single pronunciation dictionary are approximate.
    main = stress.index(1) if 1 in stress else stress.index(2) if 2 in stress else 0
    costs = [CONSONANTS.get(p, 0) for p in phones]
    onset = sum(costs[: nuclei[0]])
    release = sum(costs[nuclei[-1] + 1 :])
    n = len(nuclei)
    predicted = sum(costs) + sum([111, 148, 128][v] for v in stress)
    required = max(9, 7 * len(we.TOKEN.findall(words)), 5 * n)
    return dict(
        syllables=n,
        stress=stress,
        accent=main + 1,
        opening_ms=onset,
        coda_ms=release,
        consonant_ms=sum(costs),
        target_ms=max(round(predicted), n * 205),
        minimum_ms=math.ceil(required * 512000 / 44100),
        frames=required,
        approximate=unsure or language != "en",
    )


def available(cut):
    if cut.get("sung_span"):
        a, b = we.audible_span(cut)
        return round(1000 * (b - a))
    return round(1000 * (cut["end"] - cut["start"])) + we.rhythm(cut)[1]


def assess(cut, *, ms=None, lex=None):
    current = available(cut) if ms is None else int(ms)
    raw = round(1000 * (cut["end"] - cut["start"]))
    if cut.get("pitch_only"):
        return dict(
            label="Same words",
            ms=current,
            level=0,
            reason="Keep the words and use the sheet performance.",
            extra_ms=0,
        )
    try:
        new = profile(cut.get("pronounce") or cut["new"], we.diction(cut), lex)
        try:
            old = profile(cut["old"], "en", lex)
        except (ValueError, KeyError):
            old = None
    except (ValueError, IndexError) as err:
        return dict(
            label="Check spelling",
            ms=current,
            level=2,
            reason=str(err),
            extra_ms=0,
            blocked=True,
        )
    # A singer who already fits a dense line at this tempo is evidence
    # that another line with a similar sound count can also fit it.
    target = new["target_ms"]
    if old and not old["approximate"]:
        pace = max(0.74, min(1.0, raw / old["target_ms"]))
        target = round(target * pace)
    n = new["syllables"]
    prev = old["syllables"] if old else None
    diff = n - prev if prev else 0
    changed_stress = old is not None and prev == n and old["accent"] != new["accent"]
    # Allow a small rush, but flag more than 12% compression of the
    # estimated comfortable minimum. Never lengthen an adequate word.
    tight = current < 0.88 * target
    blocked = round(max(raw, current) * we.VOICE_RATE / 512000) < new["frames"]
    extra = 0
    level = 0
    if blocked:
        level = 2
        label = "Too short"
        reason = f"This needs about {new['minimum_ms']} ms of notes. Shorten it or replace a longer phrase."
        if raw * 1.5 >= new["minimum_ms"]:
            extra = max(0, target - current)
            reason = "Try Fit word to make room, or choose a shorter pronunciation."
    elif tight:
        level = 2
        extra = max(0, target - current)
        label = "Tight fit"
        reason = "The consonants may sound rushed. Listen for the stressed vowel."
        if target > raw * 1.6:
            reason += " Try a shorter pronunciation or re-sing the line."
    elif changed_stress:
        level = 1
        label = "Stress moves"
        reason = f"Strong syllable moves from {old['accent']} to {new['accent']}. Listen for the beat."
    elif diff > 0:
        label = "New rhythm"
        level = 1
        reason = (
            "The extra syllables have room. Check where the singer accents the word."
        )
    elif diff < 0:
        label = "Longer vowels"
        level = 1
        reason = "Fewer syllables leave more time to hold the vowels."
    elif old and max(abs(new[k] - old[k]) for k in ("opening_ms", "coda_ms")) > 68:
        label = "Different edges"
        level = 1
        reason = "Listen for the start and release against the adjacent words."
    elif not old or new["approximate"]:
        label = "Estimated"
        level = 1
        reason = "Check the pronunciation by ear. Use Sing as if needed."
    else:
        label = "Timing fits"
        reason = (
            "Similar syllable count and stress. Compare a clip to check pronunciation."
        )
    return dict(
        label=label,
        ms=current,
        level=level,
        reason=reason,
        extra_ms=extra,
        target_ms=target,
        blocked=blocked,
        original=old,
        replacement=new,
    )


def short(result):
    fields = [result["label"]]
    if result.get("replacement"):
        replacement = result["replacement"]
        n = replacement["syllables"]
        before = result.get("original")
        if before and before["syllables"] != n:
            fields.append(f"{before['syllables']} → {n} syllables")
        else:
            fields.append(f"{n} syllable" + ("s" if n != 1 else ""))
        if n > 1 and not result["extra_ms"]:
            fields.append(f"stress on {replacement['accent']}")
    if result.get("extra_ms"):
        fields.append(f"{result['ms']} ms of ~{result['target_ms']} ms")
    else:
        fields.append(f"{result['ms']} ms")
    return "  ·  ".join(fields)


def read(cuts, frames, lex=None):
    """Report the time actually available after all nearby cuts are protected."""
    slots = we.phrasing_plan(cuts, frames)
    reports = []
    for i, c in enumerate(cuts):
        span = slots.get(i)
        ms = round(1000 * (span[5] - span[4]) / we.VOICE_RATE) if span else None
        reports.append(assess(c, ms=ms, lex=lex))
    return reports


def summary(cuts, frames, lex=None):
    results = read(cuts, frames, lex)
    count = len(results)
    if not count:
        return "", 0
    high = max(r["level"] for r in results)
    if high == 0:
        if all(c.get("pitch_only") for c in cuts):
            return "Sheet performance only. Use Timing and preview to compare a short clip.", 0
        prefix = (
            "Timing fits"
            if count == 1
            else f"{count} changes with similar syllables and stress"
        )
        return prefix + ". Use Timing and preview to check pronunciation in a clip.", 0
    indices = [i for i, r in enumerate(results) if r["level"] == high]
    i = max(
        indices,
        key=lambda j: (results[j].get("blocked", False), results[j]["extra_ms"]),
    )
    r = results[i]
    prefix = f"{len(indices)} to review   ·   " if len(indices) > 1 else ""
    word = cuts[i]["new"].strip()
    word = word if len(word) <= 23 else word[:22] + "…"
    text = f"{prefix}{r['label']} for “{word}”   ·   {r['ms']} ms"
    if r.get("extra_ms"):
        text += f" of ~{r['target_ms']} ms. Open Timing and preview to fit the word."
    else:
        text += ". " + r["reason"]
    return text, high


def fit(cuts, frames, indices=None, lex=None):
    """Suggest reversible changes. Never edit a boundary, text or existing timing.

    Keep the onset close to the beat and borrow first from the release.
    Adjacent requests must both fit in their share of the free space.
    """
    initial = read(cuts, frames, lex)
    proposed = [dict(c) for c in cuts]
    scope = set(range(len(cuts))) if indices is None else set(indices)
    touched = set()
    for i, (cut, report) in enumerate(zip(cuts, initial)):
        if (
            i not in scope
            or report["extra_ms"] < 10
            or any(we.rhythm(cut))
            or cut.get("sheet_rhythm")
            or cut.get("pitch_only")
        ):
            continue
        extra = min(report["extra_ms"] + 10, 190, round(0.50 * report["ms"]))
        if extra < 10:
            continue
        start = -round(extra / 3)
        p = proposed[i]
        p["rhythm_ms"] = [start, extra]
        # Check both neighbours before making a suggestion. The first
        # and last words in a song often have room on only one side.
        neighbors = [
            proposed[i - 1] if i else None,
            proposed[i + 1] if i + 1 < len(proposed) else None,
        ]
        # If one end hits a neighbour or the end of the track, see if
        # there is enough room on the other side. Prefer a small shift.
        added, offset = 0, 0
        for requested in (start, 0, -extra, -round(extra / 2)):
            p["rhythm_ms"] = [requested, extra]
            try:
                _, _, a, b, u, v = we.phrasing_plan([p], frames, neighbors)[0]
            except ValueError:
                continue
            length = round(1000 * (v - u - (b - a)) / we.VOICE_RATE)
            if length > added:
                offset, added = round(1000 * (u - a) / we.VOICE_RATE), length
            if added >= extra:
                break
        if added < 10 or (
            report.get("blocked")
            and report["ms"] + added < report["replacement"]["minimum_ms"]
        ):
            proposed[i] = dict(cut)
            continue
        p["rhythm_ms"] = [offset, added]
        touched.add(i)
    # Simultaneous fits must never make a manually adjusted neighbour shorter.
    old = we.phrasing_plan(cuts, frames)
    while touched:
        try:
            result = we.phrasing_plan(proposed, frames)
            remove = {
                j
                for i, slot in old.items()
                if slot[4:] != result[i][4:]
                for j in (i - 1, i + 1)
                if j in touched
            }
            remove.update(
                i
                for i in touched
                if result[i][5] - result[i][4] - (result[i][3] - result[i][2])
                < 0.009 * we.VOICE_RATE
                or (
                    initial[i].get("blocked")
                    and round((result[i][5] - result[i][4]) / 512)
                    < initial[i]["replacement"]["frames"]
                )
            )
        except ValueError:
            remove = set(touched)
        if not remove:
            break
        for i in remove:
            proposed[i] = dict(cuts[i])
            touched.discard(i)
    return proposed, touched
