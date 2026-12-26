"""Constrained speaker-guided EQ, used only inside a re-sung word.

This fits a small, smooth set of audible filter gains, common to L and R.
WavLM similarities from the output are therefore *fit values*. They are not
a blind quality measurement or a probability of recognizing the singer.
No parameters in either the singer or the recognizer are changed. Nothing
derived from the speaker, other than the audio and summary, is written out.
"""

import math
import numpy as np
from scipy import signal
from singing import RATE
import model_audio


def bands(freq, count):
    # Quasi-logarithmic bands up to 7.8 kHz. Leave the top octave alone.
    centers = np.geomspace(530.0, 8225.0, count) - 425.0
    filters = np.array([np.interp(freq, centers, w) for w in np.eye(count)])
    filters *= np.interp(freq, [0, 80, 4000, 7600, 9700], [0.5, 1, 1, 0.78, 0])[None]
    return filters.astype("f")


def crop_lengths(samples):
    # At 16 kHz the WavLM feature extractor needs 400 samples and
    # advances by 320. The speaker head consumes 14 frames. Leave it
    # at least two for the sample standard deviation plus a small margin.
    floor = 400 + 16 * 320
    return [
        min(samples, max(floor, round(samples - min(s * 16000, 0.21 * samples))))
        for s in (0.038, 0.064, 0.091, 0.119)
    ]


def match(
    net, original, voice, left=0, stop=None, steps=44, limit=7.0, direct=None, aim=None
):
    """Match the isolated vocal at 44.1 kHz using local EQ automation.

    original and voice include optional short surroundings. Only [left:stop]
    is processed. Use short inward crops as well as a wider context to avoid
    a brittle dependency on the boundaries. Skip uncertain short attacks.
    """
    import torch
    import torch.nn.functional as F

    if stop is None:
        stop = len(voice)
    dry = voice[left:stop].astype("f")
    size = len(dry)
    if (
        not (0.37 * RATE <= size <= 4 * RATE)
        or min(original[left:stop].std(), dry.std()) < 1.0e-4
    ):
        return dry, {}
    net.requires_grad_(False)
    torch.set_num_threads(5)
    n = 1792
    params = dict(n_fft=n, hop_length=n // 4, window=torch.hann_window(n))
    spec = torch.stft(
        torch.from_numpy(np.ascontiguousarray(dry.T)), **params, return_complex=True
    )
    count = 22
    frames = max(2, round(size / RATE * 10) + 1)
    ctrl = torch.zeros((count, frames), requires_grad=True)
    table = torch.from_numpy(bands(np.arange(n // 2 + 1) * RATE / n, count))
    solver = torch.optim.Adam([ctrl], lr=0.16)

    def mono(x):
        return torch.from_numpy(signal.resample_poly(model_audio.mono(x).astype("f"), 160, 441))

    def compare(x):
        if x.ndim == 1:
            x = x[None]
        scaled = x * (0.1 / x.std(-1, keepdim=True, unbiased=False).clamp(min=1e-5))
        return F.normalize(net(scaled).embeddings)

    ref = mono(original[left:stop])
    signal_in, side_input = model_audio.fold(dry)
    raw = torch.from_numpy(signal.resample_poly(signal_in, 160, 441))
    # 16 kHz windowed-sinc resampling, with a differentiable audio path.
    index = torch.arange(len(ref)).double() * 441 / 160
    ids = torch.floor(index).long()[:, None] + torch.arange(-29, 30)[None, :]
    z = (index[:, None] - ids) * (160 / 441)
    window = torch.i0(5.0 * torch.sqrt((1 - (z / 10) ** 2).clamp(min=0))) / torch.i0(
        torch.tensor(5.0)
    )
    filt = torch.sinc(z) * window * (z.abs() <= 10) * (ids >= 0) * (ids < size)
    filt = (filt * (160 / 441)).float()
    ids = ids.clamp(0, size - 1)
    start = max(0, left - int(0.91 * RATE))
    end = min(stop + int(0.51 * RATE), len(voice))
    before = mono(voice[start:left]) if left > start else torch.empty(0)
    after = mono(voice[stop:end]) if stop < end else torch.empty(0)
    wide = len(before) + len(after) > 4000
    lengths = crop_lengths(len(raw))

    def crops(y, i):
        m = lengths[i]
        diff = len(y) - m
        return torch.stack([y[pos : pos + m] for pos in (0, round(diff * 0.57), diff)])

    with torch.no_grad():
        target = compare(ref)
        # A long delay can dominate the full cut. Also match the direct
        # performance up to its first reflection, never a repeated waveform.
        focus = (
            round(direct * 160 / 441)
            if direct and 0.37 * RATE <= direct < size
            else None
        )
        focused = compare(ref[:focus]) if focus else None
        initial = (compare(raw) * target).sum().item()
        unique = {}
        short = []
        for idx, length in enumerate(lengths):
            if length not in unique:
                unique[length] = compare(crops(ref, idx))
            short.append(unique[length])
        if wide:
            context = compare(mono(original[start:end]))
    # An equalizer can shape timbre but must not be used to change timing or
    # create speech. Penalize both large gains and rapid changes on either axis.
    samples = torch.from_numpy(np.ascontiguousarray(dry))
    edge = torch.arange(size)
    guard = (torch.minimum(edge, edge.flip(0)).float() / 441.0).clamp(0, 1)
    guard = 0.5 - 0.5 * torch.cos(math.pi * guard)

    def energy(x):
        power = x.square().mean(dim=1)
        ms = F.avg_pool1d(power[None, None], 44, 44, ceil_mode=True)
        a = F.avg_pool1d(ms, 77, stride=1, padding=38, count_include_pad=False)
        return F.interpolate(a, size=size, mode="linear", align_corners=False)[0, 0]

    if direct:
        # Keep the singer's consonants distinct from the delayed vowels.
        power = spec.abs().square().sum(0)
        treble = power[int(n * 4600 / RATE) :].sum(0) / power.sum(0).clamp(min=1e-8)
        ratio = F.interpolate(
            treble[None, None, :], size=size, mode="linear", align_corners=True
        )[0, 0]
        guard = guard * (1.0 - 0.52 * ((ratio - 0.068) * 3.8).clamp(0, 1))
    target_level = energy(samples)
    floor = target_level.max() * 0.015 + 1e-8
    for i in range(steps + 1):
        solver.zero_grad()
        sliders = limit * ctrl.tanh()
        path = F.interpolate(
            sliders[None], size=spec.shape[-1], mode="linear", align_corners=True
        )[0]
        gains = table.T @ path
        wet = torch.istft(
            spec * (gains * (math.log(10) / 20)).exp(), **params, length=size
        ).T
        wet = wet * (float(dry.std()) / wet.std(unbiased=False).clamp(min=1.0e-6))
        level = (
            ((target_level + floor) / (energy(wet) + floor)).sqrt().clamp(0.65, 1.52)
        )
        wet = wet * (1.0 + 0.88 * (level - 1.0))[:, None]
        wet = samples + guard[:, None] * (wet - samples)
        # Keep the differentiable analysis path on the same channel as
        # the initial comparison. The EQ itself still acts on both channels.
        signal_in = (wet[:, 0] - wet[:, 1]) * 0.5 if side_input else wet.mean(1)
        x = (signal_in[ids] * filt).sum(1)
        same = (compare(x) * target).sum()
        if not math.isfinite(same.item()):
            return dry, {}
        # A phrase guide carries its own timbre, backing voices and room.
        # Stop shaping it as soon as the broad match is sufficient.
        if i == steps or (aim is not None and same.detach().item() >= aim):
            break
        if wide and i % 3 == 1:
            local = (compare(torch.cat([before, x, after])) * context).sum()
        else:
            idx = i % len(short)
            local = (compare(crops(x, idx)) * short[idx]).sum(-1).mean()
        penalty = (
            0.00032 * sliders.square().mean()
            + 0.00023 * sliders.diff(dim=0).square().mean()
            + 0.00017 * sliders.diff(dim=1).square().mean()
        )
        loss = penalty - 0.38 * same - 0.62 * local
        if focus and i % 3 != 1:
            immediate = (compare(x[:focus]) * focused).sum()
            # In a quiet echo, the direct word can fit well while the complete
            # sound remains dissimilar. Keep the two objectives balanced.
            portion = (0.25 + 1.50 * (same.detach() - immediate.detach())).clamp(
                0.10, 0.39
            )
            loss = loss + 0.25 * local - portion * immediate - (0.25 - portion) * same
        loss.backward()
        solver.param_groups[0]["lr"] = 0.024 + 0.14 * (
            0.5 + 0.5 * math.cos(math.pi * i / steps)
        )
        solver.step()
    result = wet.detach().numpy()
    if (
        not np.isfinite(result).all()
        or not math.isfinite(initial)
        or same.item() < initial
    ):
        return dry, {}
    return result, dict(
        model="WavLM Base Plus SV",
        steps=i,
        bands=count,
        limit_db=limit,
        before=round(initial, 5),
        fit=round(same.item(), 5),
    )
