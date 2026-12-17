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


if __name__ == "__main__":
    test_text()
    test_phones()
    print("Local diction, accents, numbers, per-cut lexicons and lyric handoff passed")
