"""Offline cross-checks for generated words in the vocal and full mix.

Recognition gets no lyrics, title, prompt, keyword hints or constrained
vocabulary. A line must contain the requested phrase. The isolated edit
must match the entire utterance, including any repeated words.
Short clips, screams and context can throw off either check.
"""

from collections import OrderedDict
import hashlib
import sys
import numpy as np
from scipy import signal
from word_edits import TOKEN, clean
from singing import RATE
import model_audio


def sound_key(text):
    return [clean(w).replace("'", "") for w in TOKEN.findall(text)]


def found(text, words):
    a, b = sound_key(text), sound_key(words)
    return bool(b) and any(a[i : i + len(b)] == b for i in range(len(a) - len(b) + 1))


def exact(text, words):
    """Extra words can sound plausible in context but spoil a short edit."""
    wanted = sound_key(words)
    return bool(wanted) and sound_key(text) == wanted


def waveform(x):
    y = signal.resample_poly(model_audio.mono(x).astype("float32"), 160, 441)
    return y


def speaker(net, ref, trial):
    """Report a fit on actual audio following crossfades and limiting."""
    if net is None or not (0.37 * RATE <= len(ref) <= 4 * RATE):
        return None
    import torch

    rows = np.stack([waveform(x) for x in (ref, trial)])
    if min(rows.std(1)) < 1e-5:
        return None
    rows *= 0.1 / rows.std(1)[:, None]
    with torch.inference_mode():
        v = net(torch.from_numpy(rows)).embeddings
        score = torch.nn.functional.cosine_similarity(v[:1], v[1:])
    if not torch.isfinite(score).all():
        return None
    return round(float(score[0]), 6)


def error_db(source, trial, a, b):
    # Evaluate 100 ms passages on a shared time grid with 10 ms hop.
    from scipy.ndimage import uniform_filter1d

    def level(x):
        power = np.mean(np.square(x.astype("d")), axis=1)
        return uniform_filter1d(power, 4410)[a:b:441]

    x, y = level(source), level(trial)
    keep = x > 1.0e-6
    if not np.any(keep):
        return {}
    delta = 10 * np.log10(np.maximum(1e-8, y[keep]) / x[keep])
    return dict(
        mean_absolute_db=round(float(np.mean(abs(delta))), 3),
        low_db=round(float(delta.min()), 3),
        high_db=round(float(delta.max()), 3),
    )


class Reader:
    def __init__(self, home, checkpoint="large-v3-turbo"):
        if checkpoint not in ("large-v3-turbo", "medium.en"):
            raise ValueError("Unknown local lyric checker.")
        import torch

        sys.path.insert(0, str(home / "song-libs"))
        try:
            import whisper
        finally:
            sys.path.pop(0)
        torch.set_num_threads(5)
        self.lib = whisper
        self._recent = OrderedDict()
        self._file = home / "models" / (checkpoint + ".pt")
        self._net = None
        self.opts = whisper.DecodingOptions(
            language="en",
            fp16=False,
            temperature=0,
            without_timestamps=True,
            sample_len=26,
        )

    @property
    def net(self):
        # A previous audition may supply every required check. Silence
        # and exact cache hits never need to open a large checkpoint.
        if self._net is None:
            import whisper_local

            self._net = whisper_local.load(self._file)
        return self._net

    def decode(self, x):
        audio = waveform(x) if x.ndim == 2 else signal.resample_poly(x, 160, 441)
        if len(audio) < 1000 or audio.std() < 0.0001:
            return ""
        audio = np.pad(
            (audio * (0.15 / (audio.std() + 1.0e-6))).astype("f"), (2400, 3520)
        )
        # Repeated passes sometimes change only the band or neighbouring
        # words. Keep a few exact decodes within this worker, keyed by what
        # the reader heard, independent of any proposed lyric or score.
        key = hashlib.sha256(audio).digest()
        if key in self._recent:
            self._recent.move_to_end(key)
            return self._recent[key]
        mel = self.lib.log_mel_spectrogram(
            self.lib.pad_or_trim(audio), n_mels=self.net.dims.n_mels
        )
        text = self.net.decode(mel, self.opts).text.strip()
        self._recent[key] = text
        if len(self._recent) > 64:
            self._recent.popitem(last=False)
        return text

    def audit(self, voice, mix, a, b, words):
        # Identical spacing for every candidate. Never count an isolated
        # hit as success in the mixed song.
        ctx = slice(max(0, a - round(1.3 * RATE)), b + round(1.18 * RATE))
        answers = {}
        for name, signal_ in (
            ("vocal", voice[ctx]),
            ("mix", mix[ctx]),
            ("alone", voice[a:b]),
        ):
            txt = self.decode(signal_)
            answers[name] = exact(txt, words) if name == "alone" else found(txt, words)
        return answers


def rank(summary):
    hits = summary.get("recognized", {})
    speaker = summary.get("voice_fit")
    balance = summary.get("flow", {}).get("mean_absolute_db", 0.0)
    # Favour the words in the mix, retaining the best voice if both
    # candidates sound alike to the recognizer. Avoid level jumps.
    score = (speaker if speaker is not None else 0.75) - 0.18 * min(1.0, balance)
    if speaker is not None:
        score -= min(0.62, max(0.0, 0.907 - speaker) * 7.0)
    if summary.get("direct_fit") is not None:
        # A long reflection can mask a weak direct voice.
        score -= min(0.35, max(0.0, 0.90 - summary["direct_fit"]) * 2.1)
    if summary.get("projected"):
        # If playback and word checks are close, prefer the natural shout
        # to a pitched note with synthetic distortion added afterwards.
        score += 0.055
    if summary.get("syllable_gap", {}).get("early_or_late"):
        # A clearly early or late vowel on a melodic step is audible even
        # if the same words are recognized. Prefer a closer repeated line.
        score -= 0.125
    if summary.get("melody_check"):
        # A similar voice can be singing the wrong melody. Compare the
        # rendered word on its voiced frames only, allowing for vibrato.
        score -= 0.115 * min(2.0, summary["melody_check"]["excess"])
    score += (
        0.39 * hits.get("mix", False)
        + 0.30 * hits.get("vocal", False)
        + 0.15 * hits.get("alone", False)
    )
    return score


def retry_word(cut):
    """Spend one extra take only on a short, missed automatic replacement."""
    heard = cut.get("recognized") or {}
    return bool(
        heard.get("mix") is False
        and not (heard.get("vocal") and heard.get("alone"))
        and cut.get("voice_fit") is not None
        and 0.37 <= cut["end"] - cut["start"] <= 1.6
        and len(sound_key(cut["new"])) == 1
        and cut.get("reference", "auto") == "auto"
        and cut.get("guide", "auto") == "auto"
        and cut.get("voicing", "auto") == "auto"
        and cut.get("take", 1) == 1
        and not cut.get("pronounce")
        and not cut.get("pitch_steps")
        and not cut.get("sung_span")
        and not cut.get("sample_info")
        and not cut.get("direct_seconds")
    )


def clearer_word(prior, revised):
    """Require corroboration and guard the delivery of the original choice."""
    hits = revised.get("recognized") or {}
    mixed = hits.get("mix")
    if not retry_word(prior) or sum(bool(hits.get(k)) for k in ("vocal", "alone", "mix")) < 2:
        return False
    # A solo-only improvement is useful for pronunciation, but does not
    # justify any appreciable loss of voice similarity in the song.
    loss = 0.015 if mixed else 0.004
    if (revised.get("voice_fit") or 0) < max(0.90, prior["voice_fit"] - loss):
        return False
    before = prior.get("melody_check") or {}
    pitch = revised.get("melody_check") or {}
    if before and (not pitch or pitch["median"] > max(0.85, before["median"] + 0.18)):
        return False
    if pitch.get("median", 0) > 1.25 or revised.get("syllable_gap", {}).get("early_or_late"):
        return False
    old = prior.get("delivery") or {}
    new = revised.get("delivery") or {}
    if old and new.get("timing_ms", 999) > old["timing_ms"] + 8.0:
        return False
    flow = revised.get("flow") or {}
    previous = prior.get("flow") or {}
    return bool(
        flow.get("mean_absolute_db", 999)
        <= min(0.85, previous.get("mean_absolute_db", 0.7) + 0.15)
        and flow.get("low_db", -999) >= min(-1.3, previous.get("low_db", 0) - 0.3)
        and rank(revised) > rank(prior)
    )
