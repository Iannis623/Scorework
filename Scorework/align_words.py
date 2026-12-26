"""Frame-level English word alignment from an isolated vocal track."""

import numpy as np
from scipy import signal
import soundfile as sf
import re
import lyric_rhythm

LABELS = "-|ETAONIHSRDLUMWCFGYPBVK'XJQZ"


def letter_model(model):
    """Load the local recognizer once per job that needs frame-level letters."""
    import torch, torchaudio

    torch.set_num_threads(5)
    net = torchaudio.models.wav2vec2_base(aux_num_out=29)
    state = torch.load(model, map_location="cpu", weights_only=True)
    for k in ["aux.weight", "aux.bias"]:
        state[k] = torch.cat([state[k][:1], state[k][4:]])
    net.load_state_dict(state)
    return net.eval()


def emissions(path, model):
    import torch

    net = letter_model(model)
    audio, sr = sf.read(path, dtype="float32", always_2d=True)
    x = (
        signal.resample_poly(audio.mean(axis=1), 160, sr // 100)
        if sr == 44100
        else signal.resample_poly(audio.mean(axis=1), 16000, sr)
    )
    clip = 16000 * 16
    out = []
    with torch.inference_mode():
        for i in range(0, len(x), clip):
            start = max(0, i - 16000)
            wave = x[start : i + clip + 16000]
            if len(wave) < 400:
                break
            pred = net(torch.from_numpy(wave)[None])[0][0].log_softmax(1)
            offset = (i - start) // 320
            out.append(pred[offset : offset + clip // 320].numpy())
    return np.concatenate(out)


def locate(words, sizes, probs, start, end, env, prior=None):
    """Align the transcript to letter probabilities with duration constraints.

    Use a monotone sequence of acoustic peaks. The soft timing prior prevents a
    misrecognized consonant from capturing a whole held vowel or the next word.
    """
    if len(words) == 1:
        return [start, end]
    letters = [re.sub("[^A-Z]", "", w.upper()) for w in words]
    seq = [LABELS.index(ch) for w in letters for ch in w]
    duration = end - start
    weights = sizes.astype(float)
    weights[-1] += min(2, max(0.35, duration * 1.6 - 0.55 * sum(sizes)))
    ideal = start + duration * np.r_[0, np.cumsum(weights)] / weights.sum()
    minimum = np.minimum(0.155 * sizes, 0.78 * duration * sizes / sum(sizes))
    if prior is not None:
        # A long final vowel can otherwise pull an entire line a beat late.
        # Only trust distinct onsets within this line, never duplicate stamps.
        spans = np.diff(np.r_[prior, end])
        gap = spans >= 0.075
        # A run of rapid words before a held note needs a shorter floor.
        # A single close timestamp is often just a clipped consonant.
        crowded = np.count_nonzero(gap & (spans < minimum)) >= 2
        if crowded:
            floor = np.maximum(0.096, sizes * 0.075)
            minimum = np.minimum(minimum, np.where(gap, np.maximum(spans, floor), minimum))
        else:
            gap = spans >= 0.085
        good = np.r_[True, gap[:-1]] & gap & (prior >= start) & (prior < end)
        weight = 0.94 if crowded else 0.8
        ideal[1:-1] += np.where(good[1:], weight * (prior[1:] - ideal[1:-1]), 0)
    ideal = lyric_rhythm.fit_onsets(ideal, minimum)
    a = max(0, round(start * 50) - 2)
    raw = probs[a : round(end * 50)]
    times = np.arange(len(raw)) * 0.02 + a * 0.02
    if len(times) < len(seq) + 2:
        return ideal
    center = np.concatenate(
        [np.linspace(x, y, len(w), endpoint=False) for x, y, w in zip(ideal, ideal[1:], letters)]
    )
    # CTC blanks are common inside sung vowels. Permit gaps between every letter.
    reward = np.clip(raw[:, seq].T + 7, -4, 7) - ((times[None] - center[:, None]) / 0.32) ** 2
    prev = np.zeros(len(times))
    back = []
    for row in reward:
        best = np.maximum.accumulate(prev)
        where = np.maximum.accumulate(np.where(prev == best, np.arange(len(prev)), 0))
        prev = row + np.r_[-1e10, best[:-1]]
        back.append(where)
    j = prev.argmax()
    matched = []
    for pos in reversed(back):
        matched.append(j)
        j = pos[max(0, j - 1)]
    idx = np.array(matched[::-1])
    choice = [start]
    for k, i in enumerate(np.cumsum(list(map(len, letters)))[:-1], 1):
        pos = idx[i]
        t = times[pos] - 0.035
        if max(raw[pos, seq[i]], raw[idx[i - 1], seq[i - 1]]) < -5:
            t = 0.55 * t + 0.45 * ideal[k]
        # Bias the attack towards a nearby short break.
        left = max(0, int((t - 0.085) * 100))
        section = env[left : int((t + 0.055) * 100)]
        if len(section) and section.min() < section.max() * 0.4:
            t = 0.7 * t + 0.3 * (left + section.argmin() + 1) / 100
        choice.append(t)
    choice.append(end)
    return lyric_rhythm.fit_onsets(choice, minimum)
