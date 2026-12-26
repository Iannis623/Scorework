"""Offline SoulX-Singer melody synthesis with a short, in-memory vocal prompt."""

import hashlib, json, os, sys
import numpy as np
from scipy import signal
import soundfile as sf
import word_phones
import model_audio
from singing import cached_phrase, save_wave, FPS, HOP, RATE


def anchor(phrases, path):
    # Prefer a clear single singer to a wide chorus or a trailing vowel.
    def cost(q):
        with sf.SoundFile(path) as f:
            f.seek(round(q["start"] * RATE))
            x = f.read(round(q["times"][-1] * RATE), dtype="float32", always_2d=True)
        mid = model_audio.mono(x)
        level = np.sqrt(np.mean(mid**2))
        side = np.sqrt(np.mean((x[:, 0] - mid) ** 2))
        return (
            side / max(0.001, level)
            + 0.06 * abs(q["times"][-1] - 3.2)
            + 0.05 * max(0, len(q["units"]) - 5)
            - min(0.1, level)
        )

    choices = [
        q
        for q in phrases
        if 2.4 < q["times"][-1] < 4.7
        and 3 <= len(q["units"]) <= 6
        and not q.get("response")
    ]
    return min(choices or phrases, key=cost)


def _mapped_singer(make, checkpoint):
    """Use the installed CPU weights directly, without a second 2.6 GiB copy.

    SoulX builds its large trainable weights with torch.empty. Defer those
    allocations only. Full meta-device construction also discards rotary
    frequencies that are computed at startup and absent from the checkpoint.
    """
    import torch

    class WeightShapes(torch.overrides.TorchFunctionMode):
        def __torch_function__(self, func, types, args=(), kwargs=None):
            kwargs = kwargs or {}
            if func is torch.empty and kwargs.get("device") is None:
                kwargs = {**kwargs, "device": "meta"}
            return func(*args, **kwargs)

    weights = torch.load(
        checkpoint, weights_only=True, map_location="cpu", mmap=True
    )["state_dict"]
    with WeightShapes():
        model = make()
    # assign=True preserves the checkpoint dtype. Fall back to a normal
    # copy if a different release needs casting or an extra runtime buffer.
    cast = any(
        name in weights and weights[name].dtype != tensor.dtype
        for name, tensor in model.state_dict().items()
    )
    if not cast:
        model.load_state_dict(weights, strict=True, assign=True)
        if not any(t.is_meta for t in model.buffers()) and not any(
            t.is_meta for t in model.parameters()
        ):
            return model.eval()
    del model
    model = make()
    model.load_state_dict(weights, strict=True)
    return model.eval()


class ReferenceVoice:
    def __init__(self, assets, path, prompt, cache, *, shared=None):
        self.home = assets / "SoulX"
        # A render can use several references for different singers. Share
        # the heavy, fixed weights within this worker, never the prompt audio.
        self.shared = {} if shared is None else shared
        if self.shared.setdefault("home",self.home) != self.home:
            raise ValueError("Shared singing models must use the same local assets.")
        if "dictionary" not in self.shared:
            dictionary = {}
            for line in (assets / "cmudict.dict").read_text().splitlines():
                tokens = line.split("#")[0].split()
                if len(tokens) > 1:
                    dictionary.setdefault(tokens[0], tokens[1:])
            self.shared["dictionary"]=dictionary
        self.dictionary = self.shared["dictionary"]
        if "weights" not in self.shared:
            import model_store

            self.shared["weights"] = model_store.fingerprint(assets.parent.parent, "studio")
        self.cache = cache
        self.cache.mkdir(exist_ok=True)
        self.prompt = prompt
        self.model = None
        n = round((sum(f for w, f in prompt["units"]) / FPS + 0.44) * RATE)
        a = round((prompt["start"] - 0.18) * RATE)
        audio, rate = sf.read(path, start=max(0, a), frames=n, dtype="float32", always_2d=True)
        if rate != RATE or audio.shape[1] not in (1, 2):
            raise ValueError("The reference needs mono or stereo vocals at 44.1 kHz.")
        x = model_audio.mono(audio)
        x = np.pad(x, (max(0, -a), n))
        self.clip = signal.resample_poly(x[:n], 80, 147)
        self.identity = hashlib.sha256(
            self.clip.tobytes() + json.dumps(
                [self.shared["weights"], prompt, list(self.units(prompt))], sort_keys=True
            ).encode()
        ).hexdigest()

    def condition(self):
        import torch

        self.reference = self.inputs(self.prompt)
        size = self.reference["mel2note"].shape[1] * 480
        self.reference["waveform"] = torch.from_numpy(
            np.pad(self.clip, (0, max(0, size - len(self.clip))))[:size]
        )[None]

    def load(self):
        import torch

        if "model" in self.shared:
            self.processor=self.shared["processor"]
            self.condition()
            self.model=self.shared["model"]
            return
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        sys.path.insert(0, str(self.home / "lib"))
        try:
            from omegaconf import OmegaConf
            from soulxsinger.models.soulxsinger import SoulXSinger
            from soulxsinger.utils.data_processor import DataProcessor
        finally:
            sys.path.pop(0)
        torch.set_num_threads(min(10, os.cpu_count() or 4))
        package = self.home / "lib/soulxsinger"
        self.processor = DataProcessor(
            480, 24000, str(package / "utils/phoneme/phone_set.json"), device="cpu"
        )
        self.condition()
        cfg = OmegaConf.load(self.home / "config.yaml")
        self.model = _mapped_singer(lambda: SoulXSinger(cfg), self.home / "model.pt")
        self.shared.update(processor=self.processor,model=self.model)

    def units(self, phrase):
        for i, (word, frames) in enumerate(phrase["units"]):
            left, right = word_phones.neighbors(phrase["units"], i, i + 1)
            ph = word_phones.english(word, self.dictionary, left=left, right=right)
            # Give sustained multisyllabic words separate consonant attacks.
            vowels = [i for i, p in enumerate(ph) if p[-1].isdigit()]
            duration = frames / FPS
            if len(vowels) >= 2 and duration > 1.45:
                cuts = word_phones.syllable_cuts(ph, vowels)
                hold = min(0.59, duration / len(vowels))
                for i, (a, b) in enumerate(zip(cuts, cuts[1:])):
                    yield (
                        "en_" + "-".join(ph[a:b]),
                        hold if b < len(ph) else duration - i * hold,
                    )
            else:
                yield "en_" + "-".join(ph), duration

    def inputs(self, q):
        import torch

        notes = [("<SP>", 0.18), *self.units(q), ("<SP>", 0.26)]
        phones, lengths = zip(*notes)
        types = [1 if s == "<SP>" else 2 for s in phones]
        item = self.processor.preprocess(lengths, phones, [0] * len(types), types)
        t = np.arange(item["mel2note"].shape[1]) * 0.02 - 0.18
        pitch = np.interp(t, q["times"], q["pitches"])
        f0 = np.where(
            (t < 0) | (t > sum(lengths) - 0.44), 0.0, 440 * np.exp2((pitch - 69) / 12)
        )
        item["f0"] = torch.tensor(f0).float()[None, :]
        return item

    def key(self, q):
        digest = hashlib.sha256(
            (self.identity + json.dumps([q, list(self.units(q))], sort_keys=True)).encode()
        ).hexdigest()
        return self.cache / (digest + ".wav")

    def sing(self, q):
        import torch

        dest = self.key(q)
        y = cached_phrase(dest, q)
        if y is not None:
            return y
        if self.model is None:
            self.load()
        with torch.inference_mode():
            torch.manual_seed(q.get("take_seed", 55))
            data = dict(prompt=self.reference, target=self.inputs(q))
            y = self.model.infer(data, n_steps=14, control="melody").ravel().numpy()
        if not np.all(np.isfinite(y)) or np.std(y) < 0.00001:
            raise ValueError("Reference singer produced an invalid phrase.")
        y = signal.resample_poly(y, 147, 80)[round(0.18 * RATE) - 15 * HOP :]
        save_wave(dest, y)
        return y
