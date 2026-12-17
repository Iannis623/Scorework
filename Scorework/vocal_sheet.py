"""Engrave updated lead lyrics alongside each saved performance."""

import json, re, sys, tempfile
from pathlib import Path
import numpy as np
import mido
import lyrics, songpulse, song


def engrave(folder, out, words, engine):
    abc = folder / "Lead sheet.abc"
    mid = folder / "Lead sheet.mid"
    review = folder / "Song review.json"
    if not all(p.is_file() for p in (abc, mid, review)):
        return 0
    data = json.loads(review.read_text())
    beats = data["beat_seconds"]
    times = np.interp(np.arange(2 * len(beats) - 1) / 2, np.arange(len(beats)), beats)
    notes = songpulse.midi_events(mido.MidiFile(mid), 1)
    lead = [w for w in words if not w.get("backing")]
    sys.path.insert(0, str(engine.APP / "song-libs"))
    try:
        text = re.sub(r"^w:.*\n", "", abc.read_text(), flags=re.M)
        text, count = lyrics.underlay(text, lead, notes, times)
    finally:
        sys.path.pop(0)
    if count:
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            tmp = Path(tmp)
            song.render(tmp, text, None, engine.SAGE / "runtime", engine.call)
            for ext in (".abc", ".pdf"):
                (tmp / ("score" + ext)).replace(out / ("Vocal lead sheet" + ext))
    return count
