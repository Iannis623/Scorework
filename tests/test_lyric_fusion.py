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
    bits = heard([(s, i * .4) for i, s in enumerate(
        ("T", "-T", "-t!", "O", "-O", "D", "-A", "-Y", "Sun", "-set", "A", "-B")
    )] + [("T", 5.0), ("-T", 6.2)])
    fixed = lyrics.clean(bits, [(0, 7)])
    assert [w["word"] for w in fixed] == [w["word"] for w in bits[:1] + bits[3:]]
    assert bits[1]["word"] == "-T"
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


def stalled_reader():
    check = lyrics._LoopCheck(2, 1000)
    stuck = [1004, 99] + [10, 11] * 19 + [1, 2]
    moving = [1004, 99] + list(range(40))
    # One alternative is still advancing. Real repetitions on new beats
    # also stay, even when the words themselves are identical.
    check.apply(None, np.array([stuck, moving]))
    check.apply(None, np.array([[1004, 99] + [10, 11, 12, 1005] * 10]))
    check.apply(None, np.array([stuck[:30]]))
    try:
        check.apply(None, np.array([stuck, stuck[:-2] + [6, 8]]))
    except lyrics._DecodeLoop:
        pass
    else:
        raise AssertionError("All active beams are stuck")

    class Stalling(Decoder):
        def transcribe(self, clip, **opts):
            if len(clip) > 16000 * 6:
                self.sizes.append(len(clip) / 16000)
                raise lyrics._DecodeLoop
            return super().transcribe(clip, **opts)

    clip = np.zeros(16000 * 8, "f")
    reader = Stalling()
    words = lyrics.decode(reader, clip, 0, 7.8)
    assert len(reader.sizes) == 3 and len(words) == 2
    assert words[0]["end"] < words[1]["start"]
    assert lyrics.decode(reader, clip, 0, 7.8, depth=2) == []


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
                patch.object(fusion.model_store, "ready", return_value=True),
                patch.object(lyrics, "recognize", recognize),
                patch.object(align_words, "emissions", return_value=probs),
                patch.object(word_listen, "available", return_value=installed),
                patch.object(word_listen, "check", read),
                patch.object(fusion, "retry_sections", side_effect=ValueError("Busy")) as retry,
            ):
                out = fusion.transcribe(
                    app / "vocals.flac", "", app, checked,
                    lambda part, text: progress.append(part), warnings,
                )
                retry.assert_not_called()
                if installed and checked and not broken:
                    prior = list(used)
                    issues = []
                    keep = fusion.read(app / "vocals.flac", "", app, True, lambda *_: None,
                                       issues, "auto", retry_source=app / "mix.wav")
                    assert keep == out and len(issues) == 1 and "Busy" in issues[0]
                    assert retry.call_count == 1 and retry.call_args.args[3] == "vulkan"
                    assert used == prior * 2
                    used[:] = prior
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
            patch.object(fusion.model_store, "ready", return_value=True),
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
        # File presence alone must not overrule an incomplete pack on new jobs.
        warnings.clear()
        with (
            patch.dict(sys.modules, whisper=fake),
            patch.object(lyrics, "recognize", return_value=([], [])) as recognize,
            patch.object(word_listen, "available", return_value=False),
        ):
            assert not fusion.read(None, "", app, True, lambda *_: None, warnings, "cpu")
            assert recognize.call_args.args[1].name == "medium.en.pt"
            assert len(warnings) == 1 and "Whisper Turbo" in warnings[0]


def short_and_fast():
    hit = dict(word="Go!", start=0.16, end=0.43, confidence=0.91)
    span = [(0.15, 0.5)]
    assert lyrics.clean([hit], span)[0]["word"] == "Go!"
    assert not lyrics.clean([dict(hit, confidence=0.4)], span)
    assert not lyrics.clean([dict(hit, start=0.47, end=1.2)], span)
    assert not lyrics.clean([hit], [(0.15, 0.34)])
    probs = acoustic([("a", 0.50), ("i", 0.54), ("four", 0.80)], 2)
    out = fusion.place(["A", "I", "4"], [], probs, 0.0, 2.0)
    assert out[-1]["word"] == "4"
    assert all(0 <= a["start"] < a["end"] <= b["start"] for a, b in zip(out, out[1:]))
    with patch.object(fusion, "steer", side_effect=AssertionError):
        assert fusion.place(["runaway"] * 300, [], probs, 0, 2) is None


def recheck():
    import soundfile as sf

    reference = heard(CUES)
    original = [dict(start=0.5, end=6.5, text="Silver lights carry lanterns home.")]
    clean = acoustic(CUES, 8)
    # Do not retry a well-supported line or one on which readers agree.
    assert not list(fusion.uncertain(reference, [dict(original[0], text=TEXT)], clean))
    assert not list(fusion.uncertain(reference, original, clean))
    weak = np.full_like(clean, -3.4)
    evidence, = fusion.uncertain(reference, original, weak)
    assert not fusion.prefer_retry(dict(text="An unrelated sentence entirely"), evidence, weak)
    assert not fusion.prefer_retry(dict(text="rain " * 45), evidence, weak)
    # A retry can recover a strong word and lose another one. Keep the
    # corrected middle and the original ending, timing and punctuation.
    old = dict(start=0, end=8, text="Silver lights carry lanterns home tonight.")
    timed = "silver rivers carry lanterns home tonight".split()
    before = [fusion.key(w) for w in fusion.tokens_in(old)]
    retry = dict(text="Silver rivers carry lanterns home alone")
    evidence = (0, fusion.agreement(before, timed), timed, before, fusion.support(clean, before))
    revised = fusion.local_corrections(old, retry, evidence, clean)
    assert revised == dict(old, text="Silver rivers carry lanterns home tonight.")
    assert "lights" in old["text"]
    for bad in ("Silver lights now carry lanterns home tonight.",
                "Silver lights carry home tonight.", "rivers " * 100,
                "Silver lights carry lanterns home forever."):
        assert fusion.local_corrections(old, dict(text=bad), evidence, clean) is old
    # If two readers already support the word, a conflicting proposed
    # replacement cannot win simply by earning more letter frames.
    agreed = (0, 1, before, before, fusion.support(clean, before))
    assert fusion.local_corrections(old, retry, agreed, clean) is old
    missing = dict(original[0], text="Silver carry lanterns home tonight.")
    short = [fusion.key(w) for w in fusion.tokens_in(missing)]
    ev = (0, fusion.agreement(short, timed), timed, short, fusion.support(clean, short))
    restored = fusion.local_corrections(missing, retry, ev, clean)
    assert restored == dict(missing, text="Silver rivers carry lanterns home tonight.")
    boundary = dict(missing, text="Silver. Carry lanterns home tonight.")
    fixed = fusion.local_corrections(boundary, retry, ev, clean)
    assert fixed["text"] == "Silver. Rivers Carry lanterns home tonight."
    for bad in ("Silver silver carry lanterns home tonight.", "Silver carry carry lanterns home tonight.",
                "Silver cloudy days carry lanterns home tonight."):
        assert fusion.local_corrections(missing, dict(text=bad), ev, clean) is missing
    empty = acoustic([], 8)
    ev = (*ev[:4], fusion.support(empty, short))
    assert fusion.local_corrections(missing, retry, ev, empty) is missing
    clipped = dict(text="Silver rivers carry lanterns.")
    assert fusion.keep_ending(original[0], clipped, clean) == TEXT
    assert fusion.keep_ending(original[0], clipped, empty) == clipped["text"]
    assert fusion.keep_ending(original[0], retry, clean) == retry["text"]
    assert fusion.keep_ending(dict(text="Carry home home."), dict(text="Carry home."), clean) == "Carry home."
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        voice, song = root / "vocals.flac", root / "source.flac"
        sf.write(voice, np.full((44100 * 8, 2), 0.2), 44100)
        sf.write(song, np.full((44100 * 8, 2), 0.5), 44100)
        saved = [f.read_bytes() for f in (voice, song)]
        temporary = []

        def listen(path, app, notify, backend, *, windows):
            x, rate = sf.read(path)
            temporary.append(path)
            assert path != voice and rate == 44100 and windows == [(0.0, 6.0)]
            assert len(x) == 6 * rate and np.allclose(x, 0.266, atol=1e-4)
            return [dict(start=0, end=6, text=TEXT)]

        def retry():
            return fusion.retry_sections(
                voice, song, root, "cpu", reference, original, weak, lambda *_: None
            )

        with patch.object(word_listen, "check", side_effect=listen):
            assert retry() == [dict(original[0], text=TEXT)]
            assert original[0]["text"] != TEXT
            assert not temporary[0].exists()
            assert [f.read_bytes() for f in (voice, song)] == saved
            sf.write(song, np.ones(44100 * 3), 44100)
            assert retry() is original and len(temporary) == 1


if __name__ == "__main__":
    placement()
    choice()
    responses()
    overlap()
    rapid()
    captions()
    held()
    loops()
    stalled_reader()
    flow()
    fallback_and_caps()
    short_and_fast()
    recheck()
    print("Word placement, reader choice, responses, captions, loops and fallbacks passed")
