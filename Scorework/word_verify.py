"""Cross-check uncertain automatic English lyrics using a second local reader.

The second transcript is free-running. Only propose short substitutions
between matching words. Keep the primary timing and ask the independent CTC
letter model to resolve conflicts. Reviewed lyrics never enter this pass.
"""

from collections import Counter
from itertools import groupby
import difflib
import re
import numpy as np
import align_words
import word_edits as we


def key(word):
    return we.clean(word).replace("'", "")


def likelihood(probs, words):
    """Best CTC path with a modest per-letter adjustment for the blank prior."""
    chars = "|".join(re.sub("[^A-Z]", "", word.upper()) for word in words)
    if not chars or len(chars) > min(90, len(probs)):
        return None
    symbols = np.zeros(2 * len(chars) + 1, dtype=int)
    symbols[1::2] = [align_words.LABELS.index(ch) for ch in chars]
    state = np.full(len(symbols), -1.0e5)
    state[0] = 0
    jump = (symbols[2:] != symbols[:-2]) & (symbols[2:] != 0)
    for frame in probs[:, symbols]:
        choices = state.copy()
        choices[1:] = np.maximum(state[1:], state[:-1])
        choices[2:] = np.maximum(choices[2:], np.where(jump, state[:-2], -1.0e5))
        state = choices + frame
    best = max(state[-2:])
    if not np.isfinite(best) or best < -1.0e4:
        return None
    return float(best + 2.1 * len(chars))


class TakeLetters:
    """Break close ties between missed takes using a different local model.

    Decode the edited syllable without a keyword, prompt or surrounding
    transcript. A spelling match can guide selection, never turn a failed
    check in the mix into a pass. Load lazily and only once per job.
    """

    def __init__(self, path):
        self.path = path
        self.net = None
        self.unavailable = False

    def read(self, cut, audio):
        import torch
        import word_review

        lo, _, tracks = audio
        a, b = [round(t * word_review.RATE) - lo for t in we.audible_span(cut)]
        if a < -1 or b > len(tracks[0]) + 1:
            return ""
        spot = slice(max(0, a), b)
        word = word_review.waveform(sum(track[spot] for track in tracks[1:]))
        strength = word.std()
        if strength < .0001 or not np.isfinite(strength):
            return ""
        wave = np.pad(word * (.12 / strength), (3200, 3200)).astype("f")
        if self.net is None:
            self.net = align_words.letter_model(self.path)
        with torch.inference_mode():
            ids = self.net(torch.from_numpy(wave)[None])[0][0].argmax(1).tolist()
        letters = "".join(align_words.LABELS[i] for i, _ in groupby(ids) if i)
        return letters.strip("|").lower()

    @staticmethod
    def close(previous, trial):
        # Protect words already heard, especially the vocal in context.
        heard = trial.get("recognized", {})
        if any(ok and not heard.get(k) for k, ok in previous["recognized"].items()):
            return False
        if (trial.get("voice_fit") or 0.) < max(.90, previous["voice_fit"] - .05):
            return False
        if trial.get("syllable_gap", {}).get("early_or_late"):
            return False
        flow = previous.get("flow", {}).get("mean_absolute_db", .5)
        if trial.get("flow", {}).get("mean_absolute_db", 1.) > min(.65, flow + .18):
            return False
        melody = previous.get("melody_check")
        if melody and (trial.get("melody_check") or {}).get("median", 99) > max(.85, melody["median"] + .18):
            return False
        before = previous.get("delivery")
        return not before or (trial.get("delivery") or {}).get("timing_ms", 999) <= before["timing_ms"] + 10

    def choose(self, ranked, best):
        score, leader, sound = best
        if self.unavailable or len(ranked) < 2:
            return best
        heard = leader.get("recognized", {})
        if (
            heard.get("mix") is not False or (heard.get("vocal") and heard.get("alone"))
            or not leader.get("voice_fit") or leader.get("delivery_used")
            or leader.get("sample_info") or leader.get("pronounce")
            or leader.get("pitch_steps") or leader.get("sung_span")
            or not .37 <= leader["end"] - leader["start"] <= 1.8
            or we.voicing(leader) != "auto" or we.guide(leader) != "auto"
            or we.take_number(leader) != 1
        ):
            return best
        words = we.TOKEN.findall(leader["new"])
        if len(words) != 1 or not re.fullmatch("[a-zA-Z]{3,15}", words[0]):
            return best
        target = words[0].lower()
        rivals = sorted(
            (row for row in ranked if row[1] is not leader and score - row[0] <= .085
             and self.close(leader, row[1])),
            key=lambda row: row[0], reverse=True,
        )
        if not rivals:
            return best
        try:
            if self.read(leader, sound) != target:
                for row in rivals[:3]:
                    if self.read(row[1], row[2]) == target:
                        row[1]["letter_choice"] = True
                        return row
        except (RuntimeError, ValueError, ImportError, OSError, MemoryError):
            # Insufficient memory or an unavailable optional reader must
            # never prevent rendering the already synthesized word.
            self.unavailable = True
        return best


def candidates(words, sections, probs):
    if not words or probs is None or not len(probs):
        return
    mid = np.array([0.5 * (w["start"] + w["end"]) for w in words])
    if (np.diff(mid) < 0).any():
        return
    for part in sections:
        lo, hi = np.searchsorted(mid, [part["start"], part["end"]])
        chunk = words[lo:hi]
        heard = we.TOKEN.findall(part["text"])
        if len(chunk) < 6 or max(len(chunk), len(heard)) > 600:
            continue
        old = [key(q["word"]) for q in chunk]
        new = [key(w) for w in heard]
        alignment = difflib.SequenceMatcher(None, old, new, autojunk=False)
        ratio = alignment.ratio()
        # A long stretch with little agreement can belong to a different
        # repeat or a dense group vocal. Leave that to the comparison dialog.
        if ratio < 0.66:
            continue
        for op, i, j, a, b in alignment.get_opcodes():
            if op != "replace" or j - i > 4 or b - a > 4:
                continue
            group = chunk[i:j]
            if any(
                w.get("backing")
                or w.get("reviewed")
                or w.get("response")
                or "line" in w
                for w in group
            ):
                continue
            if any(
                q["word"].endswith((".", "?", "!")) or r["start"] - q["end"] > 0.72
                for q, r in zip(group, group[1:])
            ):
                continue
            start = group[0]["start"]
            end = group[-1]["end"]
            if not max(0.105 * (b - a), 0.12) <= end - start <= 5:
                continue
            if j - i > b - a and end - start > 1.65 * (b - a):
                continue
            if j - i != b - a and any(w.get("pitch") is not None for w in group):
                continue
            # Keep extremely short transitions and unrelated material intact.
            if not all(old[i:j]) or not all(new[a:b]):
                continue
            region = probs[max(0, round(start * 50) - 11) : round(end * 50) + 10]
            before = likelihood(region, old[i:j])
            after = likelihood(region, new[a:b])
            if before is None or after is None:
                continue
            confidence = float(np.mean([w.get("confidence", 0.82) for w in group]))
            if not np.isfinite(confidence):
                continue
            yield dict(
                first=int(lo + i),
                last=int(lo + j),
                start=start,
                end=end,
                tokens=heard[a:b],
                pattern=(tuple(old[i:j]), tuple(new[a:b])),
                confidence=confidence,
                advantage=after - before,
            )


def spelling(words, tokens):
    values = list(tokens)
    for i, word in enumerate(values):
        original = words[min(i, len(words) - 1)]["word"]
        if (len(words) == len(tokens) or i == 0) and original[:1].isupper():
            values[i] = word[:1].upper() + word[1:]
        if len(words) == len(tokens) or i == len(tokens) - 1:
            punctuation = re.search(
                r"[.,?!;:]+$", (words[-1] if i == len(tokens) - 1 else words[i])["word"]
            )
            if punctuation:
                values[i] += punctuation[0]
    return values


def repair(words, sections, probs, env):
    found = list(candidates(words, sections, probs))
    # Recurring disagreements matter most when at least one instance clearly
    # supports the replacement acoustically. Never infer a new verse here.
    count = Counter(x["pattern"] for x in found)
    strong = {x["pattern"] for x in found if x["advantage"] >= 4}
    result = []
    cursor = 0
    changes = 0
    for choice in found:
        i, j = choice["first"], choice["last"]
        if i < cursor:
            continue
        old = words[i:j]
        repeats = count[choice["pattern"]]
        stable = repeats >= 3 and choice["pattern"] in strong
        advantage = choice["advantage"] + min(4, 4 * (repeats - 1)) - 0.8 * (j - i - 1)
        need = max(1.0, 3.0 + 12 * (choice["confidence"] - 0.72))
        if not stable and advantage < need:
            continue
        a, b = choice["start"], choice["end"]
        tokens = spelling(old, choice["tokens"])
        if len(tokens) == j - i:
            replace = [dict(w, word=token) for w, token in zip(old, tokens)]
        else:
            sizes = np.array(
                [max(1, len(re.findall("[aeiouy]+", w.lower()))) for w in tokens]
            )
            edges = align_words.locate(tokens, sizes, probs, a, b, env)
            if np.min(np.diff(edges)) < 0.075:
                continue
            replace = [
                dict(word=w, start=round(float(l), 4), end=round(float(r), 4))
                for w, l, r in zip(tokens, edges, edges[1:])
            ]
        for updated in replace:
            updated["recovered"] = "second_reader"
            # Do not keep a primary decoder's likelihood for a different text.
            updated.pop("confidence", None)
        result.extend(words[cursor:i])
        result.extend(replace)
        changes += len(replace)
        cursor = j
    return result + words[cursor:], changes
