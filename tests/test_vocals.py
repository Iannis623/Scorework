from pathlib import Path
import sys
import numpy as np

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "app" if (root / "app").is_dir() else root.parent / "Scorework"))
import engine, vocal_cues as vc, singing, guitar, band_analysis as b, second_pass as alt
import align_words
import torchaudio


def check():
    assert tuple(align_words.LABELS) == torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H.get_labels()
    data = "[00:00.10]Hello there\n[00:01.00](Hello)\n[00:02.30]Good morning\n"
    cues = vc.lines(data)
    assert vc.to_lrc(cues) == data
    lex = singing.dictionary(engine.APP / "models/performance/cmudict.dict")
    words = vc.prepare(cues, np.ones(350), np.zeros((175, 29)), lex)
    assert len(words) == 5 and words[2]["backing"] and words[1]["end"] > words[2]["start"]
    times = vc.prepare(
        [(0.1, "Quiet notes", False)],
        np.ones(100),
        np.zeros((50, 29)),
        lex,
        [dict(start=0.10), dict(start=0.10)],
    )
    assert times[0]["start"] < times[1]["start"] < times[1]["end"]
    assert len(list(singing.sung_units({"units": [["Hello", 60]]}, lex))) == 2
    assert b.vocal_score(np.ones(1000), [], [], lex) == ([], [])
    first = [
        dict(word=w, confidence=0.25, start=1 + i, end=1.5 + i)
        for i, w in enumerate(["turn", "blue"])
    ]
    second = [dict(first[0], word="burn", confidence=0.92), first[1]]
    assert alt.reconcile(first, second, [(0.5, 2.4)])[0]["word"] == "burn"
    notes = [[0, 0.4, 58, 87], [0, 0.4, 63, 92]]
    styles = [dict(kind="muted", bend=[]), dict(kind="lead", bend=[[0.2, 0.25]])]
    events = list(guitar.events(notes, styles))
    assert len({c for t, op, c, x, v in events if op == 3}) == 2
    assert any(op == 2 and x == 9216 for t, op, c, x, v in events)
    print("Cues, overlapped voices, word timing, double recognition and per-string bends passed")


if __name__ == "__main__":
    check()
