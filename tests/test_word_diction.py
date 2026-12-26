"""Per-word pronunciation, spelling and score round trips on synthetic text."""

from pathlib import Path
import sys
import json
import tempfile
import ctypes.util

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_edits as we
import word_diction as wd
import word_reuse
import word_mix as wm
import word_phones
import word_samples as ws
import word_fit
import word_studio
import singing
import sheet_words


def reject(f, *args):
    try:
        f(*args)
    except ValueError:
        return
    raise AssertionError("Expected validation error")


def test_text():
    lrc = "[00:01.25]We love rain.\n[00:03.33](rain)\n"
    q = dict(start=1.25, units=[["We", 25], ["love", 32], ["rain.", 76]])
    for text, lang in [
        ("caffè", "it"),
        ("πίτσα", "el"),
        ("95", "en"),
        ("mañana", "es"),
        ("привет", "ru"),
    ]:
        result, count = we.substitute(lrc, "rain", text)
        assert count == 1 and text + "." in result and "(rain)" in result
        (cut,) = we.plans(lrc, result, [q])
        assert cut["old"] == "rain." and cut["new"] == text + "."
        assert not we.check_english(cut)
        saved = dict(cut, diction=lang)
        assert wd.we.diction(saved) == lang
        if lang != "en":
            assert word_reuse.key(cut) != word_reuse.key(saved)
        pair = wm.adjust_cuts([dict(cut)], [saved], 5)
        assert pair[0]["diction"] == lang
        row, a, b = we.locate_edit(result, [q], [cut], 0)
        assert result.splitlines()[row][a:b] == text
        parts = [dict(id="0", lyric="ra-"), dict(id="1", lyric="in.")]
        import re

        group = {"fragments": [(p, re.search(r"\S+", p["lyric"])) for p in parts]}
        changes = sheet_words.spell(group, text)
        new = {key: dict(id=key, lyric=v) for key, v in changes.items()}
        assert sheet_words.read_change(group, new) == text
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "Lyric edit 001.flac").touch()
            (folder / "Lyric edit 001.json").write_text(
                json.dumps(
                    dict(base="Generated", lead_mode="word_studio", changes=[saved])
                )
            )
            assert (
                we.previous(folder, "Generated", [dict(cut)], "Lyric edit 001")[0][
                    "diction"
                ]
                == lang
            )
    assert we.comparison("[Verse 1]\n95 días", "[00:03.33]95 días")["wer"] == 0
    reject(we.diction, dict(diction="../de"))
    reject(we.diction, dict(diction=[]))
    assert we.check_english(dict(new="Don't!"))
    assert not we.check_english(dict(new="come", diction="it"))


def test_phones():
    assert wd.map_phones("p|ˈi|tsː|a") == ("P", "IY1", "T", "S", "AA0")
    assert wd.map_phones("θ|ˈa|n|a|t|ˌo|s") == (
        "TH",
        "AA1",
        "N",
        "AA0",
        "T",
        "OW2",
        "S",
    )
    assert wd.map_phones("b|ˈɔ̃") == ("B", "AO1", "N")
    reject(wd.map_phones, "(en)|ɑ")
    reject(wd.map_phones, "k|p")
    reject(wd.map_phones, "h|a|☆")
    assert wd.english_number("95") == "ninety five"
    assert wd.english_number("007") == "zero zero seven"
    assert wd.english_number("1241") == "one thousand two hundred forty one"
    assert wd.spelling(dict(new="Rákóczi"), {}, {}) == "rakoczi"
    assert wd.spelling(dict(new="π", pronounce="pie"), {}, {}) is None
    reject(wd.spelling, dict(new="幸福"), {}, {})
    reject(wd.spelling, dict(new="hi" * 80), {}, {})
    reject(wd.local_read, "it", ["some\x00word"])
    lex = {"come": ["K", "AH1", "M"]}
    d = {"come": ["k", "ah", "m"]}
    # Exact tokens are temporary. Keep the same spelling in English usable.
    old = wd.pronounce
    wd.pronounce = lambda lang, items: [("K", "OW1", "M", "EH0")]
    try:
        a = wd.spelling(dict(new="come", diction="it"), lex, d)
        assert a.isalpha() and a != "come"
        assert lex[a] == ["K", "OW1", "M", "EH0"]
        assert singing.phones(a, d) == ["k", "ow", "m", "eh"]
        assert singing.phones("come", d) == ["k", "ah", "m"]
        assert wd.spelling(dict(new="come"), lex, d) is None
    finally:
        wd.pronounce = old
    if sys.platform == "win32":
        predicted = word_phones.predict("zoradilly")
        assert predicted and set(predicted) <= word_phones.VALID
        assert any(p.endswith("1") for p in predicted)
    if sys.platform == "win32" or ctypes.util.find_library("espeak-ng"):
        for code, word in [
            ("it", "pizza"),
            ("el", "πίτσα"),
            ("es", "mañana"),
            ("de", "schön"),
        ]:
            try:
                (seq,) = wd.pronounce(code, (word,))
            except ValueError as exc:
                if sys.platform != "win32" and "local eSpeak NG" in str(exc):
                    continue  # Optional language data missing
                raise
            assert set(seq) <= word_phones.VALID and any(s[-1].isdigit() for s in seq)
            if code in ("el", "it"):
                assert seq[0] == "P" and seq[-1][:-1] == "AA"


def test_readings():
    rows = """live L AY1 V
live(2) L IH1 V
read R EH1 D
read(2) R IY1 D
wind W AY1 N D
wind(2) W IH1 N D
bass B AE1 S
bass(2) B EY1 S
record R AH0 K AO1 R D
record(2) R EH1 K ER0 D
close K L OW1 S
close(2) K L OW1 Z
singing S IH1 NG IH0 NG
perfect P ER0 F EH1 K T
perfect(2) P ER1 F IH2 K T
reed R IY1 D
red R EH1 D
secret S IY1 K R AH0 T
minute M IH1 N AH0 T
minute(2) M AY0 N UW1 T
"""
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        path = root / "dictionary"
        assert not word_fit.dictionary(path)
        path.write_text(rows)
        lex = dict(word_fit.dictionary(path))
        guide = singing.dictionary(path)
        # Native-rate spoken preview needs all variants of this word and
        # must preserve full spelling fallback for compounds and numbers.
        for clip, context in [
            (dict(new="Live!"), ("we", "forever")),
            (dict(new="Live!"), ("a", "show")),
            (dict(new="read", pronounce="[R IY1 D]"), ("", "")),
            (dict(new="read", pronounce="reed"), ("", "")),
            (dict(new="singin’"), ("", "")),
            (dict(new="wind"), ("the", "blows")),
        ]:
            subset = word_fit.example_lexicon(path, clip)
            assert wd.preview_phones(clip, subset, context) == wd.preview_phones(clip, lex, context)
        assert len(word_fit.example_lexicon(path, {"new": "live"})) == 2
        assert word_fit.example_lexicon(path, {"new": "unlisted"}) == lex
        assert word_fit.example_lexicon(path, {"new": "21"}) == lex
        path.write_text(rows + "you Y UW1\n")
        assert "you" in word_fit.dictionary(path)
        path.unlink()
        assert not word_fit.dictionary(path)
        for word, left, right, alt in [
            ("live", "we", "forever", True), ("live", "a", "show", False),
            ("read", "will", "it", True), ("read", "already", "it", False),
            ("wind", "the", "blows", True), ("wind", "we", "up", False),
            ("bass", "", "guitar", True), ("bass", "a", "fish", False),
            ("record", "this", "", True), ("record", "to", "it", False),
            ("record", "broken", "", True), ("live", "they'll", "here", True),
            ("minute", "each", "", False), ("minute", "", "details", True),
            ("perfect", "so", "", True), ("perfect", "to", "it", False),
            ("close", "", "your", True), ("close", "so", "to", False),
        ]:
            target = word + ("(2)" if alt else "")
            assert word_phones.english(word, lex, left=left, right=right) == lex[target]
            assert singing.phones(word, guide, left, right) == guide[target]
            alias = wd.spelling({"new": word}, lex, guide, neighbors=(left, right))
            assert lex[alias or word] == lex[target]
            assert guide[alias or word] == guide[target]
        mixed = wd.spelling(dict(new="We live 21 nights in Zürich"), lex, guide)
        tokens = mixed.split()
        assert tokens[2:] == ["twenty", "one", "nights", "in", "zurich"]
        assert lex[tokens[1]] == lex["live(2)"] and guide[tokens[1]] == guide["live(2)"]
        folded = wd.spelling(dict(new="A pérfect day"), lex, guide)
        assert lex[folded.split()[1]] == lex["perfect(2)"]
        assert wd.spelling(dict(new="007"), lex, guide) == "zero zero seven"
        assert len(list(word_phones.readings("live", lex))) == 2
        assert word_phones.display("[L IH1 V]") == "as in “live here”"
        assert word_phones.display("reed") == "reed"
        # Spoken examples use the actual per-occurrence sound, even when
        # there is no alias because the typed hint is already a real word.
        original = dict(lex)
        for word, hint, context, expected in (
            ("read", "reed", ("", ""), "reed"), ("read", "red", ("", ""), "red"),
            ("live", "", ("we", "here"), "live(2)"),
            ("live", "[L AY1 V]", ("we", "here"), "live"),
            ("live", "", ("a", "show"), "live"),
        ):
            sounds = wd.preview_phones(dict(new=word, pronounce=hint), lex, context)
            assert sounds == [lex[expected]]
        assert wd.example_text([lex["reed"]]) != wd.example_text([lex["red"]])
        assert wd.example_text([lex["perfect"]]) != wd.example_text([lex["perfect(2)"]])
        reject(wd.example_text, [["HH", "]]", "AH1"]])
        reject(wd.preview_phones, dict(new="live " * 9), lex)
        assert original == lex
        alias = wd.spelling(dict(new="singin’"), lex, guide)
        assert lex[alias][-2:] == ["IH0", "N"] and guide[alias][-1] == "n"
        assert lex["singing"][-1] == "NG"
        exact = "[L IH1 V]"
        alias = wd.spelling(dict(new="live", pronounce=exact), lex, guide)
        assert guide[alias] == ["l", "ih", "v"] and lex["live"] == ["L", "AY1", "V"]
        assert word_fit.profile(exact, lex=lex)["syllables"] == 1
        assert we.minimum_ms(exact) == we.minimum_ms("live")
        # A note guide and a phrase guide should agree even in isolation.
        singer = word_studio.WordSinger.__new__(word_studio.WordSinger)
        singer.dictionary, singer.prompt = lex, {}
        assert list(singer.units(dict(units=[[alias, 33]])))[0][0] == "en_L-IH1-V"
        assert singing.syllables(guide["secret"]) == [["s", "iy"], ["k", "r", "ax", "t"]]
        assert singing.syllables(["p", "iy", "t", "s", "ax"]) == [["p", "iy", "t"], ["s", "ax"]]
        assert word_phones.describe(lex["secret"]) == "sEE · kruht"
        phrase = dict(units=[["secret", 162]])
        for units in (singer.units(phrase), word_studio.ReferenceVoice.units(singer, phrase)):
            pairs = list(units)
            assert pairs[0][0] == "en_S-IY1" and pairs[1][0].startswith("en_K-R-")
            assert abs(sum(d for _, d in pairs) - 162 / singing.FPS) < 1e-8
        # Stress can move between syllables at the same written word.
        verb = list(singer.units(dict(units=[["perfect", 88]])))
        adjective = wd.spelling(dict(new="perfect"), lex, guide, neighbors=("a", "day"))
        other = list(singer.units(dict(units=[[adjective, 88]])))
        assert verb[0][1] < verb[1][1] and other[0][1] > other[1][1]
        for result in (verb, other):
            assert abs(sum(d for _, d in result) - 88 / singing.FPS) < 1e-8
        # The manual held ending keeps each word and the vocal prompt on
        # their original clocks. It must not split a one-syllable word.
        held = dict(hold_final=True, units=[["perfect", 88], [alias, 34], ["secret", 110]])
        extended = list(singer.units(held))
        assert abs(extended[0][1] - .29) < 1e-8 and extended[1][1] > verb[1][1]
        assert abs(sum(d for _, d in extended[:2]) - 88 / singing.FPS) < 1e-8
        assert extended[2] == ("en_L-IH1-V", 34 / singing.FPS)
        assert abs(sum(d for _, d in extended[3:]) - 110 / singing.FPS) < 1e-8
        assert extended[0][0] == verb[0][0] and extended[1][0] == verb[1][0]
        singer.prompt = held
        assert list(singer.units(held)) == list(word_studio.ReferenceVoice.units(singer, held))
        singer.prompt = {}
        short = list(singer.units(dict(units=[["perfect", 40]])))
        assert short == list(singer.units(dict(units=[["perfect", 40]], hold_final=True)))
        assert short[0][1] == short[1][1] and "ER0" in short[0][0]
        for bad in ("[L V]", "[L AY9 V]", "[L IH1 V", "[]", "\nno", "?!", 1, None):
            reject(word_phones.manual, bad)
        reject(wd.spelling, dict(new="live", pronounce=exact, diction="it"), lex, guide)
        text = "[00:01.00]We live here.\n[00:04.00]A live show.\n"
        phrases = [dict(start=t, units=[[w, 42] for w in line.split()])
                   for t, line in ((1.0, "We live here."), (4.0, "A live show."))]
        slots = ws.slots(text, text, phrases)
        slots[1]["pronounce"] = exact
        linked = ws.mappings(slots)
        assert ws.revise(text, slots) == text
        assert len(linked) == 1 and linked[0]["pronounce"] == exact
        ws.draft(root, "Generated", text, linked)
        assert ws.read_draft(root, "Generated") == (text, linked)
        (patch,) = we.plans(text, text, phrases, samples=linked)
        assert patch["old"] == patch["new"] == "live"
        assert patch["pronounce"] == exact
        assert word_reuse.key(patch) != word_reuse.key(dict(patch, pronounce="[L AY1 V]"))
        assert word_reuse.key(patch) != word_reuse.key(dict(patch, reading_context=["a", "show"]))
        assert word_phones.edited_neighbors(
            phrases[0]["units"], patch, [None, dict(phrase=0, first=0, last=1, new="Just a"),
                                        dict(phrase=0, first=2, last=3, new="show today")]
        ) == ("a", "show")
        (other,) = we.plans(text, text.replace("We live", "We stay"), phrases, samples=linked)
        assert "pronounce" not in other
        assert not we.plans(text, text, phrases, samples=[], allow_empty=True)


if __name__ == "__main__":
    test_text()
    test_phones()
    test_readings()
    print("Local diction, accents, numbers, per-cut lexicons and lyric handoff passed")
