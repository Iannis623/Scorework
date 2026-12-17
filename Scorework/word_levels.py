"""Match the reference and the generated mix on unchanged audio for listening."""

from array import array
import io
import math
import statistics
import sys
import wave

RATE = 44100
UNITY = (1.0, 1.0)


def _read(blob):
    with wave.open(io.BytesIO(blob), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (RATE, 2, 2):
            raise ValueError("Expected stereo 16-bit preview")
        samples = array("h", wav.readframes(wav.getnframes()))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def match(a, b, intervals, *, before_gain=1.0):
    """Return monitor trims for A and all generated versions together.

    Compare 50 ms blocks around the actual edits. Ignore quiet gaps and
    require agreement across several blocks. A fixed attenuation on the
    louder source preserves performance dynamics and avoids clipping.
    """
    if not a or not b or not intervals or not 0 < before_gain <= 1:
        return UNITY
    try:
        raw, prior = _read(a), _read(b)
    except (ValueError, wave.Error, EOFError):
        return UNITY
    if len(raw) != len(prior):
        return UNITY
    first = min(left for left, _ in intervals) - 0.12
    last = max(right for _, right in intervals) + 0.12
    step = RATE // 20
    levels = []
    for i in range(0, len(raw) // 2 - step + 1, step):
        if i + step > first * RATE and i < last * RATE:
            continue
        # Both stereo channels, sampling every fifth frame.
        l, r = i * 2, (i + step) * 2

        def power(samples):
            return sum(x * x for ch in (0, 1) for x in samples[l + ch : r : 10])

        levels.append((power(raw), power(prior) * before_gain**2))
    if len(levels) < 4:
        return UNITY
    floor = [max(80**2 * (step * 2 // 5), max(p) * 0.0004) for p in zip(*levels)]
    db = [10 * math.log10(y / x) for x, y in levels if x > floor[0] and y > floor[1]]
    if len(db) < 4:
        return UNITY
    shift = statistics.median(db)
    if abs(shift) < 0.2 or statistics.median(abs(x - shift) for x in db) > 2.0:
        return UNITY
    trim = 10 ** (-min(abs(shift), 12.0) / 20)
    return (trim, 1.0) if shift < 0 else (1.0, trim)
