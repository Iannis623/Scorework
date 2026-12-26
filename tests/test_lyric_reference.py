"""Reference-assisted word correction without a recording, network or models."""

import copy
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scorework"))
import lyric_reference as ref
import lyrics
import vocal_cues
import word_edits


def rejects(action):
    try:
        action()
    except ValueError:
        return
    raise AssertionError("Invalid reference accepted")


def check_input(folder):
    supplied = ("12 Contributors\nA Morning Song Lyrics\n[Verse 1: Jane]\n"
                "I’ll go home (go)\n[Chorus]\nThe sun is rising\n(Oh!)")
    for encoding in ("utf-8-sig", "utf-16"):
        path = folder / "Words – café.txt"
        path.write_text(supplied, encoding=encoding)
        assert ref.prepare(ref.load(path)) == "I’ll go home\nThe sun is rising"
    timed = ("[ar:Someone]\n[00:02.30][00:14.55]Round we go\n"
             "[00:05.00]<00:05.00>Around <00:05.45>again\n[00:18.00]\n")
    assert ref.prepare(timed) == "Round we go\nAround again\nRound we go"
    path = folder / "Repeat.lrc"
    path.write_text(timed, encoding="utf-8")
    assert ref.load_timed(path) == ("[ar:Someone]\n[00:02.30]Round we go\n[00:05.00]Around again\n"
                                    "[00:14.55]Round we go\n[00:18.00]")
    page = "Search\nArtist\n" + supplied.replace(
        "[Chorus]", "You might also like\nSong A\nArtist A\n[Chorus]") + "\nEmbed\nAbout\nCredits\n"
    assert ref.prepare(page) == ref.prepare(supplied)
    assert "Artist A" not in ref.page_lyrics(page) and "Song A" not in ref.page_lyrics(page)
    url = "https://genius.com/An-example-song-lyrics"
    assert ref.genius_page(url + "?from=web") == url
    assert not ref.genius_page("https://genius.com.example.org/test-lyrics")
    assert not ref.genius_page("file:///song-lyrics")
    for bad in ("", "[Chorus]\n(yeah)", "https://genius.com/A-song-lyrics", "www.example.com",
                "one\x00two", "lyrics " * 5001, "[00:01.00]" * 1500 + "hello " * 80):
        rejects(lambda: ref.prepare(bad))
    for data in (b"\x00\x01", b"\xff\x01", b"x" * (ref.MAX_BYTES + 1)):
        path.write_bytes(data)
        rejects(lambda: ref.load(path))
    rejects(lambda: ref.compare("hello world", "[00:01](answer)\n[00:03.00]"))


def check_subtitles(folder):
    song = "[00:00.20]Round we go\n[00:02.17]The sun is rising"
    srt = ("1\r\n00:00:01,345 --> 00:00:02,005\r\n<i>Round</i> we go\r\n\r\n"
           "2\r\n00:00:03,450 --> 00:00:05,000\r\nThe sun is rising\r\n")
    path = folder / "Night.SRT"
    for encoding in ("utf-8-sig", "utf-16"):
        path.write_bytes(srt.encode(encoding))
        assert ref.load_timed(path) == ("[00:01.345]Round we go\n[00:02.005]\n"
                                        "[00:03.45]The sun is rising\n[00:05.00]")
        assert vocal_cues.lines(ref.load_timed(path))[-1] == (5, "", False)
        assert ref.prepare(srt) == ref.prepare(ref.load(path)) == "Round we go\nThe sun is rising"
        assert ref.compare(srt, song.replace("sun", "son"))["text"] == song

    vtt = ("WEBVTT\nKind: captions\nLanguage: en\n\nNOTE Taken from a local video\n\n"
           "STYLE\n::cue {color: red}\n\nc0\n00:01.000 --> 00:02.000 align:start position:25%\n"
           "<v Jane><c.gold>Rain</c> <00:01.330>&amp; sun</v>\n\n"
           "00:02.000 --> 00:03.000\nRain &amp; sun\n♪ Hear us ♪\n\n"
           "00:03.000 --> 00:04.000\nHear us\n\n"
           "00:04.000 --> 00:04.800\n[Applause]\n\n"
           "01:00:04.000 --> 01:00:05.000\n<ruby>海<rt>うみ</rt></ruby> again")
    path = folder / "Day.vtt"
    path.write_text(vtt, encoding="utf-8")
    assert ref.load_timed(path) == ("[00:01.00]Rain & sun\n[00:02.00]Hear us\n[00:03.00]Hear us\n"
                                    "[00:04.00]\n[60:04.00]海 again\n[60:05.00]")
    assert ref.supplied("Go --> home") == "Go --> home"
    for bad in ("A verse", "WEBVTT\n", "1\n00:00:01,000 --> 00:00:02,000\n[Music]",
                srt.replace("03,450", "01,300"), srt.replace("05,000", "03,450"),
                srt.replace("01,345", "01,3456"), srt.replace("\r\n\r\n", "\n")):
        path.write_text(bad, encoding="utf-8")
        rejects(lambda: ref.load_timed(path))
        rejects(lambda: ref.load(path))
    path = folder / "Invalid.lrc"
    for bad in ("lyrics", "[99:67]Hi", "[02:02]Hi\nA missing stamp", "[ar:Only a tag]\n[00:01.00]",
                "[00:01]" * 500 + "a" * 1000):
        path.write_text(bad, encoding="utf-8")
        rejects(lambda: ref.load_timed(path))


def check_exports(folder):
    song = ("[ar:Someone]\n[00:00.005]Rain & <shine>\n[00:00.005](Sing along)\n"
            "[00:02.30]Back again\n[00:03.00]\n[60:01.00]Exhale\n[60:03.00]\n")
    assert ref.export_lyrics(song, ".LRC") == song
    assert ref.export_lyrics(song, ".txt") == "Rain & <shine>\n(Sing along)\nBack again\nExhale\n"
    for extension, separator in ((".srt", ","), (".vtt", ".")):
        text = ref.export_lyrics(song, extension)
        assert text.startswith("WEBVTT\n\n") == (extension == ".vtt")
        assert text.count(" --> ") == 3
        assert "Rain &amp; &lt;shine&gt;\n(Sing along)\n" in text
        assert f"00:00:00{separator}005 --> 00:00:02{separator}300" in text
        assert f"01:00:01{separator}000 --> 01:00:03{separator}000" in text
        path = folder / ("Draft" + extension)
        path.write_text(text, encoding="utf-8")
        assert ref.load_timed(path) == song.split("\n", 1)[1].strip()
    assert ref.export_lyrics("[00:05]Fine", ".srt", 6).endswith(" --> 00:00:06,000\nFine\n")
    assert ref.export_lyrics("[00:05]Fine", ".srt").endswith(" --> 00:00:09,500\nFine\n")
    for invalid in ("[00:01]", "[00:88]Here", "[00:04]One\n[00:02]Two", "bad", "[ar:Only]"):
        rejects(lambda: ref.export_lyrics(invalid, ".vtt", 5))
    rejects(lambda: ref.export_lyrics(song, ".json"))
    rejects(lambda: ref.export_lyrics(song, ".srt", 15))


def check_edits():
    text = ("[ar:Band]\r\n[00:02.30]We walked by sea.\r\n[00:04.10](Reply!)\r\n"
            "[00:06.08]I know know the way home.\r\n[00:09.10]\r\n")
    reference = "[Verse 1: Lee]\nWe walk by the sea (ah)\nI know the way home"
    result = ref.compare(reference, text)
    rows = result["rows"]
    expected = text.replace("walked by sea", "walk by the sea").replace("know know", "know")
    assert result["text"] == expected
    assert result["summary"]["applied"] == 3 and result["summary"]["review"] == 0
    assert {row["kind"] for row in rows} == {"add", "remove", "replace"}
    assert word_edits.apply_reference(text, rows[::-1]) == (expected, 3)
    assert not ref.compare(reference, expected)["rows"]
    assert ref.compare("i'll go home", "[00:01]I’ll go home!")["rows"] == []
    assert ref.compare("take it slow (hey) and go", "[00:01]Take it snow (ah!) and go.")["text"] == (
        "[00:01]Take it slow (ah!) and go."
    )
    assert ref.compare("we sing together now", "[00:01]we sing extra (oh!) together now")["text"] == (
        "[00:01]we sing (oh!) together now"
    )
    inline = "[00:01]we sing extra (oh ! (quiet)) together now"
    assert ref.compare("we sing (ah (echo)) together now", inline)["text"] == inline.replace("extra ", "")
    assert ref.compare("we sing", "[00:01]we sing (echo without a close")["rows"] == []
    for keep in ("follow", "road", "follow-a"):
        compound = "[00:01]We just follow-a-road out now."
        result = ref.compare(f"We just {keep} out now.", compound)
        assert result["text"] == compound.replace("follow-a-road", keep)
    assert ref.compare("we will walk home", "[00:01]we'll walk home.")["text"] == (
        "[00:01]we will walk home."
    )
    assert ref.compare("one step at a time", "[00:02]step at a time.")["text"] == (
        "[00:02]one step at a time."
    )
    timed = "[00:01.00]Keep holding.\n[00:03.00]Watch the sun rise"
    clear = ref.compare("Keep holding on\nWatch the sun rise", timed)
    assert clear["text"] == timed.replace("holding", "holding on")
    ambiguous = ref.compare("Keep holding on watch the sun rise", timed)
    assert ambiguous["text"] == timed
    assert not ambiguous["rows"][0]["auto"] and ambiguous["rows"][0]["reason"]
    # Timestamps of supplied lyrics never replace the recording's timeline.
    ref_lrc = "[00:16.00][01:05.45]We go home\n[00:25.00]Once more"
    repeated = "[00:02]We go home\n[00:08]Once more\n[00:15]We go alone"
    assert ref.compare(ref_lrc, repeated)["text"] == repeated.replace("alone", "home")
    row, = ref.compare(ref_lrc, repeated, locate=True)["rows"]
    assert row["location"] == (0, ref_lrc.index("home"), ref_lrc.index("home") + 4)
    unrelated = ref.compare("run through fields and open doors", timed)
    assert unrelated["text"] == timed and not unrelated["aligned"]
    omitted = "[00:01]Look at me.\n[00:02]Look at her.\n[00:03]Look at me."
    assert ref.compare("Look at me\nLook at me", omitted)["text"] == omitted
    blank = "[00:01]Keep holding\n[00:03]\n[00:08]Watch the sun rise"
    assert ref.compare("Keep holding on\nWatch the sun rise", blank)["text"] == blank


def check_choices():
    text = "[00:01.00]Keep holding.\n[00:03.00]Watch the sun rise.\n"
    supplied = "Keep holding on tight watch the sun rise"
    plan = ref.compare(supplied, text, locate=True)
    review = ref.Review(text, plan)
    assert review.preview() == (text, 0, None)
    assert set(review.destinations(review.rows)) == {"previous", "next"}
    rejects(lambda: review.choose(review.rows, "provided"))
    assert review.choose(review.rows[::-1], "previous") == (text.replace("holding", "holding on tight"), 2, 0)
    assert review.choose(review.rows, "next") == (text.replace("Watch", "on tight Watch"), 2, 1)
    assert ref.Review(text, plan, previous=review.decisions()).preview() == review.preview()
    assert review.choose(review.rows, None) == (text, 0, None)
    assert not review.decisions() and all(row["line"] is None for row in review.rows)
    # A second reader cannot silently overwrite the project, even in an easy case.
    other = ref.compare("Keep hoping\nWatch the sun rise", text, locate=True)
    assert other["text"] != text
    review = ref.Review(text, other, second_reading=True)
    assert review.preview() == (text, 0, None)
    assert review.choose(review.rows, "provided") == (other["text"], 1, 0)
    # Don't allow a manual choice to empty the entire lead track.
    last = "[00:01.00]One.\n[00:02.00]Two!\n"
    review = ref.Review(last, ref.compare("Other", last, locate=True))
    assert review.choose([review.rows[1]], "provided") == (last.replace("Two!", ""), 1, 1)
    assert review.choose(review.rows, None) == (last, 0, None)


def check_draft():
    original = ("[ar:Artist]\r\n[00:01.30]  We go.\r\n[00:03.70](Sing!)\r\n"
                "[00:05.00]And we stay.\r\n[00:08.50]\r\n")
    draft = ref.TimedDraft(original)
    assert draft.times == ["", "00:01.30", "00:03.70", "00:05.00", "00:08.50"]
    assert draft.result() == (original, 0, None)
    proposal = original.replace("We go", "We know")
    draft.suggest(proposal)
    words = draft.words()
    words[3] = "Now we stay."
    draft.edit(words)
    assert draft.result() == (proposal.replace("And we", "Now we"), 2, 1)
    draft.suggest(original)
    assert draft.result() == (original.replace("And we", "Now we"), 1, 3)
    draft.edit(draft.current)
    assert not draft.manual and draft.result() == (original, 0, None)
    rejects(lambda: draft.edit(draft.current[:-1]))
    rejects(lambda: draft.edit(["[ar:Somebody]"] + draft.current[1:]))
    rejects(lambda: draft.edit(draft.current[:1] + ["[00:12]Added"] + draft.current[2:]))
    assert draft.result() == (original, 0, None)
    words[1] = words[3] = ""
    draft.edit(words)
    assert not draft.valid() and "[00:01.30]\r\n" in draft.result()[0]


def check_timing():
    for given, ms, shown in (("00:00", 0, "00:00.00"), ("1:23.4", 83400, "01:23.40"),
                             ("83,45", 83450, "01:23.45"), (" 1:02.007 ", 62007, "01:02.007"),
                             ("120:45.010", 7245010, "120:45.01")):
        assert ref.time_ms(given) == ms
        assert ref.time_text(ms) == shown and ref.time_ms(shown) == ms
    for bad in ("", "00:63", "120:00:00", "-1", "3,4.7", "1.1234", "600000", "nan"):
        rejects(lambda: ref.time_ms(bad))

    text = ("[ar:Someone]\r\n[00:02.00]  We\r\n[00:03.5]go\r\n[00:05]home.\r\n"
            "[00:06](Sing)\r\n[00:07](again)\r\n[00:08.00]Stay here.")
    draft = ref.TimedDraft(text)
    assert draft.cues() == list(range(1, 7)) and not draft.changed
    assert draft.neighboring_pair(3) == (2, 3) and draft.neighboring_pair(5) == (4, 5)
    assert draft.bounds(1, 3) == (0, 6000) and draft.bounds(6, 6, 9.26) == (7000, 9260)
    assert draft.phrase(1, 3) == "We go home."
    assert draft.phrase(4, 5) == "(Sing again)"
    for start, end, ms, words in ((0, 2, "2", "We go"), (3, 1, "3", "Reversed"),
                                  (1, 4, "3", "Mixed lead and backing"), (2, 3, "1.99", "Too soon"),
                                  (2, 3, "6.001", "Too late"), (6, 6, "11", "Past end"),
                                  (1, 3, "2", ""), (1, 2, "2", "[00:07]Time"), (1, 1, "3", "a\nb")):
        rejects(lambda: draft.set_phrase(start, end, ms, words, 10))
        assert draft.result() == (text, 0, None) and not draft.changed
    draft.set_phrase(2, 2, "3.25", "go")
    assert draft.result() == (text.replace("[00:03.5]", "[00:03.25]"), 1, 2)
    draft.set_phrase(2, 2, "3.50", "go")
    assert not draft.changed and draft.result() == (text, 0, None)
    draft.set_phrase(6, 6, "8.123", "Stay together.")
    draft.set_phrase(1, 2, "2.5", "We go")
    draft.suggest(text.replace("go", "walk"))
    assert draft.phrase(1, 2) == "We walk"
    assert draft.stamp(2) == "00:02.50" and draft.times[2] == "00:03.5"
    assert draft.output_index(2) == 1 and draft.output_index(3) == 2
    draft.set_phrase(1, 3, "2.6", "We walk home.")
    draft.set_phrase(4, 5, "6", draft.phrase(4, 5))
    expected = "[ar:Someone]\r\n[00:02.60]  We walk home.\r\n[00:06](Sing again)\r\n[00:08.123]Stay together."
    assert draft.result() == (expected, 3, 1)
    assert draft.output_index(6) == 3 and draft.cues() == [1, 4, 6]
    assert vocal_cues.lines(expected) == [(2.6, "We walk home.", False), (6.0, "Sing again", True),
                                           (8.123, "Stay together.", False)]
    edited = draft.words()
    edited[2] = "cannot type on the hidden row"
    rejects(lambda: draft.edit(edited))
    assert draft.result()[0] == expected
    edited = draft.words()
    edited[1] = "We sing together."
    draft.edit(edited)
    assert set(draft.manual) == {1, 2, 3, 6}
    draft.reset_words(3)
    assert draft.result()[0] == expected
    draft.split(3)
    assert draft.cues() == [1, 3, 4, 6] and draft.stamp(1) == "00:02.50"
    draft.split(1)
    assert draft.cues() == [1, 2, 3, 4, 6] and draft.times[2] == draft.stamp(2)
    draft.set_phrase(6, 6, "6.50", "Stay together.")
    rejects(lambda: draft.split(4))
    draft.set_phrase(6, 6, "8", "Stay here.")
    draft.split(4)
    assert draft.result() == (text.replace("go", "walk"), 1, 2) and not draft.changed
    draft.set_phrase(3, 3, "4.990", "home again.")
    state = draft.result()
    draft.set_phrase(2, 3, "3.111", "together.")
    draft.split(2)
    assert draft.result() == state
    last = ref.TimedDraft("[00:00]Here\n[00:01]we go")
    last.set_phrase(0, 1, "0.001", last.phrase(0, 1))
    assert last.result() == ("[00:00.001]Here we go", 1, 0)
    last.split(0)
    assert last.result() == (last.source, 0, None)


def check_shifts():
    original = ("[ar:Someone]\r\n[00:02.00]We\r\n[00:03.5]go\r\n[00:05]home.\r\n"
                "[00:06](Sing)\r\n[00:07](again)\r\n[00:08.00]\r\n")
    draft = ref.TimedDraft(original)
    all_lines = draft.cues()
    assert draft.shift_bounds(2, all_lines, 10) == (1500, 5500)
    assert draft.shift_bounds(2, [2, 4], 10) == (2500, 4500)
    for anchor, group, new in ((1, [1, 2], "3.501"), (2, [2, 4], "2.499"),
                               (1, [2], "3"), (2, all_lines, "1.499"), (2, all_lines, "5.501")):
        rejects(lambda: draft.shift(anchor, group, new, 10))
        assert not draft.changed and draft.result() == (original, 0, None)
    draft.shift(2, all_lines, "3,001", 10)
    assert draft.result() == ("[ar:Someone]\r\n[00:01.501]We\r\n[00:03.001]go\r\n[00:04.501]home.\r\n"
                              "[00:05.501](Sing)\r\n[00:06.501](again)\r\n[00:07.501]\r\n", 6, 1)
    draft.shift(2, all_lines, "3.500", 10)
    assert not draft.changed and draft.result()[0] == original
    draft.set_phrase(2, 3, "03.55", "go home.")
    draft.set_phrase(1, 2, "02.10", "We go home!")
    snapshot = draft.merges.copy()
    draft.shift(1, draft.cues(), "01.100", 10)
    assert draft.result()[0].startswith("[ar:Someone]\r\n[00:01.10]We go home!\r\n[00:05.00](Sing)")
    draft.split(1)
    assert draft.stamp(2) == "00:02.55"
    draft.split(2)
    assert [draft.stamp(i) for i in draft.cues()] == [
        "00:01.00", "00:02.50", "00:04.00", "00:05.00", "00:06.00", "00:07.00"
    ]
    assert snapshot[1].old_start == "00:02.00"
    shifted = ref.TimedDraft("[00:01]a\n[00:01](b)\n[00:02]c")
    shifted.shift(0, [0, 1], "0.5")
    assert shifted.result()[0] == "[00:00.50]a\n[00:00.50](b)\n[00:02]c"


def check_responses():
    lead = "We chase the morning light"
    misheard = "We hear a melody"
    supplied = f"{lead}\nBefore we turn around\n{lead}\n({lead})\nNow we find our way home"
    opening = f"[00:01]{lead}.\n[00:04]Before we turn around.\n"
    ending = "[00:12]Now we find our way home."
    pair = f"[00:07]{misheard}.\n[00:10]{misheard}.\n"
    text = opening + pair + ending
    result = ref.compare(supplied, text)
    assert result["summary"]["repeats"] == 1
    assert result["text"] == text.replace(misheard, lead)
    assert all(r["repeated"] for r in result["rows"])
    located = ref.compare(supplied, text, locate=True)["rows"]
    assert {r["location"][0] for r in located} == {2, 3}
    for row in located:
        line, start, end = row["location"]
        assert supplied.splitlines()[line][start:end] == row["reference"]
    assert not ref.compare(supplied, result["text"])["rows"]
    # A mistake at the start of the next verse is independent of the echo.
    next_verse = text.replace("Now we", "How he")
    assert ref.compare(supplied, next_verse)["text"] == result["text"]
    # A single performance, another lyric or an actual backing response
    # does not authorize creating an extra copy or erasing an entire line.
    for second in ("", "[00:10]We heard a melody.\n", f"[00:10]({misheard}.)\n"):
        different = opening + f"[00:07]{misheard}.\n" + second + ending
        plan = ref.compare(supplied, different)
        assert not plan["summary"].get("repeats")
        assert plan["text"] == (different if second else different.replace(misheard, lead))
    for uncertain in (text.replace(lead, "We wish for daylight"),
                      text.replace("[00:10]", "[00:09]\n[00:10]")):
        assert not ref.compare(supplied, uncertain)["summary"].get("repeats")
    assert not ref.compare(supplied.replace(f"({lead})", "(Hey!)"), text)["summary"].get("repeats")


def check_worker(folder):
    words = [
        dict(word=w, start=round(i * 0.4, 3), end=round(i * 0.4 + 0.34, 3), confidence=0.7)
        for i, w in enumerate("We walked by sea. Echo! I know know the way home.".split())
    ]
    words[4]["backing"] = True
    original = copy.deepcopy(words)
    before = vocal_cues.from_words(original)
    warnings = []
    corrected, stats = lyrics.match_words(words, "We walk by the sea\nI know the way home", warnings)
    assert not warnings and words == original
    assert stats["applied"] == 3 and stats["after"] == 1
    after = vocal_cues.from_words(corrected)
    assert before[1] == after[1] and [t for t, *_ in after] == [t for t, *_ in before]
    assert [s for _, s, _ in after] == ["We walk by the sea.", "Echo!", "I know the way home."]
    assert all(w["start"] < w["end"] for w in corrected)
    assert all(a["start"] < b["start"] for a, b in zip(corrected, corrected[1:]))
    assert corrected[4]["start"] == words[3]["start"]
    assert corrected[0]["confidence"] == words[0]["confidence"]
    assert corrected[1]["from_reference"] and "confidence" not in corrected[1]
    lyrics.sidecars(folder, corrected)
    assert json.loads((folder / "Words.json").read_text()) == corrected
    assert (folder / "Lyrics.txt").read_text().splitlines() == ["We walk by the sea.", "(Echo!)", "I know the way home."]
    assert (folder / "Lyrics.lrc").read_text().startswith(vocal_cues.to_lrc(after))
    unchanged, stats = lyrics.match_words(words, "different song altogether", warnings)
    assert unchanged == original and warnings and not stats["applied"]
    assert lyrics.match_words([], "empty input", warnings) == ([], None)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        check_input(Path(root))
        check_subtitles(Path(root))
        check_exports(Path(root))
        check_edits()
        check_choices()
        check_draft()
        check_timing()
        check_shifts()
        check_responses()
        check_worker(Path(root))
    print("Reference import, lead matching, repeats, uncertain edits and cue timing passed")
