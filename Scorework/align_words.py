"""Frame-level English word alignment from an isolated vocal track."""

import numpy as np
from scipy import signal
import soundfile as sf
import re

LABELS = "-|ETAONIHSRDLUMWCFGYPBVK'XJQZ"


def emissions(path, model):
    import torch, torchaudio

    torch.set_num_threads(5)
    net = torchaudio.models.wav2vec2_base(aux_num_out=29)
    state = torch.load(model, map_location="cpu", weights_only=True)
    for k in ["aux.weight", "aux.bias"]:
        state[k] = torch.cat([state[k][:1], state[k][4:]])
    net.load_state_dict(state)
    net.eval()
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
    if prior is not None:
        good = np.r_[True, np.diff(prior) > 0.10] & np.r_[np.diff(prior) > 0.10, True]
        ideal[1:-1] += np.where(good[1:], 0.45 * np.clip(prior[1:] - ideal[1:-1], -0.45, 0.45), 0)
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
    minimum = np.minimum(0.155 * sizes, 0.78 * duration * sizes / sum(sizes))
    for k in range(len(words) - 1, 0, -1):
        choice[k] = min(choice[k], choice[k + 1] - minimum[k])
    for k in range(1, len(words)):
        choice[k] = max(choice[k], choice[k - 1] + minimum[k - 1])
    return choice
