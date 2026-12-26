"""Mono input for speech, pitch and voice models. Never used for playback."""

import numpy as np


def fold(audio):
    """Return a mono analysis signal and whether we used the side channel.

    A microphone wired with reversed polarity on one channel can be perfectly
    audible in stereo, yet almost disappear when averaged. Keep the usual mid
    unless it is more than 14 dB below the side on the whole selection.
    """
    if audio.ndim == 1:
        return audio, False
    mid = audio.mean(axis=1)
    if audio.shape[1] == 2 and len(mid):
        side = (audio[:, 0] - audio[:, 1]) * 0.5
        if side.std() > max(1e-6, 5 * mid.std()):
            return side, True
    return mid, False


def mono(audio):
    return fold(audio)[0]
