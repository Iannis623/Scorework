"""Lyric fusion with synthetic letters. No speech models, network or song lyrics."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys
import tempfile
import numpy as np

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / ("app" if (base / "app").exists() else "Scorework")))
import align_words, lyric_fusion as fusion, lyrics, word_listen


def acoustic(cues, seconds):
    """One clear frame per letter, starting at the time of each word."""
    p = np.full((seconds * 50, len(align_words.LABELS)), -14.0)
    p[:, 0] = -0.01
    for word, start in cues:
        for i, c in enumerate(word.upper()):
            t = round(start * 50) + 3 * i
            p[t] = -14.0
            p[t, align_words.LABELS.index(c)] = -0.01
    return p


CUES = [("silver", 1.0), ("rivers", 1.6), ("carry", 2.4), ("lanterns", 4.0), ("home", 5.2)]
TEXT = "Silver rivers carry lanterns home."


def heard(cues, confidence=0.8):
    return [dict(word=w, start=t, end=t + 0.4, confidence=confidence) for w, t in cues]


def placement():
    probs = acoustic(CUES, 8)
    for reference in ([], heard(CUES)):
        out = fusion.place(TEXT.split(), reference, probs, 0.0, 8.0)
        assert [w["word"] for w in out] == TEXT.split()
        assert all(abs(w["start"] - t) < 0.08 for w, (_, t) in zip(out, CUES))
        assert all(a["end"] <= b["start"] + 0.001 for a, b in zip(out, out[1:]))
    assert out[0]["confidence"] == 0.9
    # A repeated line has to land on the repeat Whisper heard, not the first.
    twice = acoustic(CUES[:2] + [("silver", 9.0), ("rivers", 9.6)], 12)
    out = fusion.place(
        ["silver", "rivers"], heard([("silver", 9.0), ("rivers", 9.6)]), twice, 0.0, 12.0
    )
    assert abs(out[0]["start"] - 9) < 0.08 and abs(out[1]["start"] - 9.6) < 0.08
    assert fusion.place(["word"] * 200, [], probs, 0.0, 8.0) is None


def choice():
    probs = acoustic(CUES, 8)
    section = [dict(start=0.0, end=8.0, text=TEXT)]
    # Whisper missed most of the passage.
    out, used = fusion.combine(heard(CUES[:1]), section, probs)
    assert used == 5 and [w["word"] for w in out] == TEXT.split()
    # The reader lost its place, looped or returned nothing.
    for text in ("Something else entirely without any relation to it", "oh " * 40, ""):
        out, used = fusion.combine(heard(CUES), [dict(section[0], text=text)], probs)
        assert not used and out == heard(CUES)
    # A close disagreement keeps the reader's wording.
    near = heard([("silver", 1.0), ("river", 1.6), *CUES[2:]])
    assert fusion.combine(near, section, probs)[0][1]["word"] == "rivers"
    # Words outside every section survive.
    late = heard([("later", 11.0)])
    assert fusion.combine(heard(CUES) + late, section, acoustic(CUES, 13))[0][-1] == late[0]


def responses():
    answer = [("lanterns", 6.0), ("home", 6.7)]
    probs = acoustic(CUES + answer, 10)
    section = [dict(start=0.0, end=10.0, text=TEXT)]
    out, _ = fusion.combine(heard(CUES + answer), section, probs)
    assert [w["word"] for w in out[-2:]] == ["lanterns", "home"]
    assert all(w.get("backing") for w in out[-2:]) and not out[0].get("backing")
    # Nothing in the audio supports this one.
    out, _ = fusion.combine(heard(CUES + answer), section, acoustic(CUES, 10))
    assert len(out) == 5


def overlap():
    # A short breath between sections can occur in both decoding windows.
    # When one section uses Qwen, keep a fallback word in that gap only once.
    cues = CUES + [("soft", 10.13), ("rain", 10.7)]
    sections = [
        dict(start=0.0, end=8.0, text=TEXT),
        dict(start=8.0, end=10.3, text=""),
        dict(start=10.12, end=15.0, text=""),
    ]
    words = heard(cues)
    words[-2]["end"] = 10.25
    out, used = fusion.combine(words, sections, acoustic(cues, 15))
    assert used == len(CUES)
    assert [w["word"] for w in out] == TEXT.split() + ["soft", "rain"]


def rapid():
    """Whisper's copy of a quick line must not fill slivers between its words."""
    line = "quick little words run over every single line".split()
    cues = [(w, 1 + 0.45 * i) for i, w in enumerate(line)]
    probs = acoustic(cues, 8)
    copy = [
        dict(word=w, start=t + 0.33, end=t + 0.43, confidence=0.95)
        for w, t in cues
    ]
    section = [dict(start=0.0, end=8.0, text=" ".join(line))]
    out, _ = fusion.combine(copy, section, probs)
    assert [w["word"] for w in out] == line


def captions():
    phantom = heard([("Thanks", 20.0), ("for", 24.0), ("watching!", 31.0)])
    song = heard(CUES)
    assert fusion.drop_captions(song + phantom) == song
    assert fusion.drop_captions(song + phantom, acoustic(CUES, 40)) == song
    sung = [("thanks", 10.0), ("for", 10.5), ("watching", 10.9)]
    assert fusion.drop_captions(heard(sung), acoustic(sung, 14)) == heard(sung)
    assert fusion.drop_captions(heard([("thanks", 1.0), ("for", 1.5)])) != []


def held():
    env = np.zeros(1000)
    env[100:300] = 0.2
    out = fusion.sustain(heard([("silver", 1.0), ("home", 5.0)]), env)
    assert 2.9 < out[0]["end"] < 3.1 and out[1]["end"] == 5.4


class Decoder:
    """Loop on long clips, as Whisper does on a chorus."""

    def __init__(self):
        self.sizes = []

    def transcribe(self, clip, **opts):
        # A title or instruction in the prompt replaces the sung words.
        assert "initial_prompt" not in opts
        size = len(clip) / 16000
        self.sizes.append(size)
        word = dict(word=" lantern", start=1.0, end=1.5, probability=0.8)
        return dict(
            segments=[
                dict(avg_logprob=-0.2, compression_ratio=5.0 if size > 14 else 1.3, words=[word])
            ]
        )


def loops():
    audio = np.random.default_rng(2).normal(0, 0.1, 16000 * 30).astype("f")
    audio[round(11.5 * 16000) : round(11.9 * 16000)] = 0
    model = Decoder()
    out = lyrics.decode(model, audio, 0.0, 20.0)
    assert len(model.sizes) == 3 and len(out) == 2
    cut = lyrics.valley(audio, 20 / 3, 40 / 3)
    assert 11.5 < cut < 11.9
    # Continuous singing is cut at a breath. Every second stays covered.
    audio[round(21 * 16000) : round(21.4 * 16000)] = 0
    parts = list(lyrics.chunks([(0.0, 30.0)], audio))
    assert parts[0][0] == 0 and 21 < parts[0][1] < 21.4 and parts[0][1] == parts[1][0]
    assert parts[-1][1] == 30 and list(lyrics.chunks([(0.0, 30.0)]))[0] == (0.0, 24.0)


def flow():
    probs = acoustic(CUES, 8)
    first = heard([*CUES[:2], ("berry", 2.4)])
    section = [dict(start=0.0, end=8.0, text=TEXT)]
    fake = SimpleNamespace(load_audio=lambda path: np.ones(16000 * 8, "f") * 0.1)
    with tempfile.TemporaryDirectory() as name:
        app = Path(name)
        (app / "models").mkdir()
        (app / "models/large-v3-turbo.pt").touch()
        for installed, checked, broken in (
            (True, True, False),
            (True, True, True),
            (False, True, False),
            (True, False, False),
        ):
            used = []
            progress = []
            warnings = []

            def recognize(path, model, progress):
                used.append(model.name)
                return first, [(0.5, 6.0)]

            def second(words, *rest):
                used.append("second")
                rest[-1](0, 1)
                return words

            def read(*args):
                used.append("reader")
                args[2]("Reading a passage")
                if broken:
                    raise ValueError("No memory")
                return section

            with (
                patch.dict(sys.modules, whisper=fake, second_pass=SimpleNamespace(check=second)),
                patch.object(lyrics, "recognize", recognize),
                patch.object(align_words, "emissions", return_value=probs),
                patch.object(word_listen, "available", return_value=installed),
                patch.object(word_listen, "check", read),
            ):
                out = fusion.transcribe(
                    app / "vocals.flac", "", app, checked,
                    lambda part, text: progress.append(part), warnings,
                )
            assert progress == sorted(progress) and 0 <= progress[0] <= progress[-1] <= 1
            if not checked:
                assert used == ["medium.en.pt"] and len(out) == 3
            elif installed and not broken:
                assert used == ["large-v3-turbo.pt", "reader"] and len(out) == 5
                assert not warnings
            else:
                assert used[-1] == "second" and len(out) == 3
                assert bool(warnings) == broken


def fallback_and_caps():
    fake = SimpleNamespace(load_audio=lambda path: np.full(8 * 16000, 0.1, "f"))
    reference = heard(CUES)
    timed = [dict(w, reader="qwen3") for w in reference]
    caption = heard([("Thanks", 6.0), ("for", 6.5), ("watching", 7.0)])
    with tempfile.TemporaryDirectory() as name:
        app = Path(name)
        (app / "models").mkdir()
        (app / "models/large-v3-turbo.pt").touch()
        warnings = []
        with (
            patch.dict(sys.modules, whisper=fake),
            patch.object(lyrics, "recognize", side_effect=[
                RuntimeError("Turbo unavailable"), (reference, [(0, 8)])
            ]) as recognize,
            patch.object(align_words, "emissions", return_value=acoustic(CUES, 8)),
            patch.object(word_listen, "available", return_value=True),
            patch.object(word_listen, "check", return_value=[]),
            patch.object(fusion, "combine", return_value=(timed + caption, len(timed))),
        ):
            words = fusion.transcribe(app / "vocals.flac", "", app, True, lambda *_: None, warnings)
        assert [c.args[1].name for c in recognize.call_args_list] == [
            "large-v3-turbo.pt", "medium.en.pt"
        ]
        assert words == timed and len(warnings) == 1 and "Turbo unavailable" in warnings[0]


if __name__ == "__main__":
    placement()
    choice()
    responses()
    overlap()
    rapid()
    captions()
    held()
    loops()
    flow()
    fallback_and_caps()
    print("Word placement, reader choice, responses, captions, loops and fallbacks passed")
