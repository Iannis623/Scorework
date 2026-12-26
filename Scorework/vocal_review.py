"""Measure vocal continuity and same-interval similarity locally.

Only times, scores and aggregate statistics go into the take. Never persist
speaker embeddings. The reference vocal can contain responses and bleed.
"""

from contextlib import ExitStack
import json
from pathlib import Path
import model_store
import model_audio
import sys
import numpy as np
from scipy import signal
import soundfile as sf

RATE = 44100
BLOCK = 3 * RATE
NAME = "Vocal comparison.json"


def model(assets):
    import torch

    # Reuse the optional, locally installed Transformers library. Load
    # directly from local files, with no Hub code or checkpoint execution.
    sys.path.insert(0, str(assets / "SoulX/lib"))
    try:
        from transformers import WavLMConfig, WavLMForXVector
    finally:
        sys.path.pop(0)
    folder = assets / "WavLM"
    net = WavLMForXVector(WavLMConfig.from_json_file(folder / "config.json"))
    state = torch.load(
        folder / "pytorch_model.bin", map_location="cpu", weights_only=True
    )
    keys = set(net.state_dict())
    for old, new in (
        ("weight_g", "parametrizations.weight.original0"),
        ("weight_v", "parametrizations.weight.original1"),
    ):
        for key in list(state):
            if key.endswith(old) and key.replace(old, new) in keys:
                state[key.replace(old, new)] = state.pop(key)
    net.load_state_dict(state, strict=True)
    return net.eval()


def levels(x):
    return np.sqrt(np.mean(x[: len(x) // 441 * 441].reshape(-1, 882) ** 2, axis=1))


def continuity(ref, lead, backing):
    envelope = [[], [], []]
    sections = []
    for a in range(0, len(ref), BLOCK):
        x = ref.read(BLOCK, dtype="float32")
        y = lead.read(len(x), dtype="float32")
        z = y + backing.read(len(x), dtype="float32") if backing is not None else y
        if len(x) > RATE and x.mean(axis=1).std() > 0.035:
            sections.append((a, a + len(x)))
        for rows, value in zip(envelope, (x, y, z)):
            rows.append(levels(value))
    x, y, z = (np.concatenate(rows) for rows in envelope)
    if not len(x):
        return {}, []
    active = x > max(1e-5, np.percentile(x, 99) * 0.1)

    def quiet(samples):
        mask = samples < max(1e-5, np.percentile(samples, 99) * 0.075)
        return round(float(np.sum(active & mask)) * 0.01, 2)

    return dict(
        active_seconds=round(float(active.sum()) * 0.01, 2),
        quiet_lead_seconds=quiet(y),
        quiet_combined_seconds=quiet(z),
    ), sections


def phrase_ranges(phrases, frames):
    times = []
    for q in phrases:
        a = max(0, round(q["start"] * RATE))
        b = min(frames, a + 512 * sum(n for _, n in q["units"]))
        # A very short syllable has insufficient frames for the x-vector head.
        if RATE // 2 <= b - a <= 15 * RATE:
            times.append((a, b))
    return times


def embedding(net, track, a, b):
    import torch

    track.seek(a)
    x = model_audio.mono(track.read(b - a, dtype="float32"))
    if len(x) != b - a or not np.isfinite(x).all():
        raise ValueError("Invalid vocal comparison interval.")
    if np.max(abs(x)) < 1e-5:
        return np.zeros(net.config.xvector_output_dim, dtype="float32")
    data = signal.resample_poly(x, 160, 441)
    data *= 0.1 / max(1e-5, data.std())
    with torch.inference_mode():
        v = net(torch.from_numpy(data)[None]).embeddings[0].numpy()
    if not np.isfinite(v).all():
        raise ValueError("Vocal measurement is unavailable.")
    return v / max(np.linalg.norm(v), 1e-8)


def compare(net, ref, lead, sections, notify):
    """Mean of the off-diagonal pairs without a quadratic distance matrix."""
    if not sections:
        return None
    samples = []
    n = len(sections)
    ref_sum, lead_sum = 0.0, 0.0
    for i, (a, b) in enumerate(sections):
        if i % 5 == 0 or i == n - 1:
            notify(i + 1, n)
        x = embedding(net, ref, a, b)
        y = embedding(net, lead, a, b)
        ref_sum += x.astype("d")
        lead_sum += y.astype("d")
        samples.append(float(np.clip(x @ y, -1, 1)))
    cross = (ref_sum @ lead_sum - sum(samples)) / (n * (n - 1)) if n > 1 else None
    return dict(
        n=n,
        mean=round(float(np.mean(samples)), 6),
        minimum=round(min(samples), 6),
        different=round(float(cross), 6) if cross is not None else None,
        above=sum(v >= 0.90 for v in samples),
        intervals=[
            dict(
                start=round(float(a / RATE), 3),
                end=round(float(b / RATE), 3),
                cosine=round(value, 6),
            )
            for (a, b), value in zip(sections, samples)
        ],
    )


def measure(stems, out, assets, ranges, tell):
    """Use only the separated vocal and the final Singing and Backing faders."""
    with ExitStack() as stack:

        def audio(path):
            f = stack.enter_context(sf.SoundFile(path))
            if f.samplerate != RATE or f.channels != 2 or not f.frames:
                raise ValueError("Expected synchronized 44.1 kHz stereo vocals.")
            return f

        source = audio(stems / "vocals.flac")
        lead = audio(out / "Singing.flac")
        path = out / "Backing.flac"
        backing = audio(path) if path.is_file() else None
        if len(source) != len(lead) or (
            backing is not None and len(backing) != len(lead)
        ):
            raise ValueError("Vocal track lengths differ.")
        coverage, windows = continuity(source, lead, backing)
        if not coverage or coverage["active_seconds"] == 0:
            return None
        info = dict(
            coverage=coverage,
            reference="Separated vocals",
            target="Singing",
            comparison="Same intervals. Similarity also reflects words, pitch, timing and source spectra.",
        )
        if (
            not (ranges or windows)
            or not model_store.ready(Path(assets).parent.parent, "tone")
        ):
            return info
        tell(99, "Loading the local vocal comparison model")
        net = model(assets)
        info["model"] = "microsoft/wavlm-base-plus-sv"
        for name, sections, label in [
            ("phrases", ranges, "lead phrases"),
            ("windows", windows, "active windows"),
        ]:
            if sections:
                info[name] = compare(
                    net,
                    source,
                    lead,
                    sections,
                    lambda i, n: tell(99, f"Comparing {label}  ·  {i}/{n}"),
                )
        return info


def save(out, info):
    if not info:
        return
    text = json.dumps(info, indent=2, ensure_ascii=False, allow_nan=False)
    (Path(out) / NAME).write_text(text + "\n")
