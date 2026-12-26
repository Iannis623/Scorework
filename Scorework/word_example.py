"""Private spoken preview. Keep the singing and recording tools off this path."""

import base64
import contextlib
import json
from pathlib import Path
import sys


def pronunciation(req, app):
    """Send native-rate samples to the player, which already resamples for SDL."""
    import numpy as np
    import model_store
    import word_fit
    import word_diction

    if req["op"] != "pronunciation" or not Path(req["root"]).is_dir():
        raise ValueError("Open a song and select one word.")
    if not model_store.ready(app, "dictionary"):
        raise ValueError("Install or repair the English dictionary in Models first.")
    lex = word_fit.example_lexicon(app / "models/performance/cmudict.dict", req["cut"])
    sounds = word_diction.preview_phones(req["cut"], lex, req["neighbors"])
    raw, rate = word_diction.spoken_example(sounds)
    samples = np.frombuffer(raw, dtype=np.int16)
    if not 8000 <= rate <= 48000 or not 0 < len(samples) <= 8 * rate:
        raise ValueError("Try a shorter pronunciation.")
    samples = np.pad(samples, (round(.07 * rate), round(.13 * rate)))
    pcm = np.repeat(samples, 2).astype("<i2").tobytes()
    return dict(pcm=base64.b64encode(pcm).decode("ascii"), rate=rate)


if __name__ == "__main__":
    import engine  # Apply the same network restriction as for other vocal jobs.

    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = pronunciation(json.loads(sys.stdin.buffer.read(65536)), engine.APP)
    except (ValueError, TypeError, KeyError, IndexError, OSError, RuntimeError, ImportError) as exc:
        result = dict(error=str(exc)[:280])
    print(json.dumps(result, allow_nan=False))
