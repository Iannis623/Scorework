"""Optional English singing voice for contextual replacements on a local CPU.

YingMusic-Singer-Plus by ASLP-lab (CC BY 4.0, with a separate VAE license).
Powered by Stability AI. See the accompanying Notice.txt and licenses.
The network is loaded once per worker. No checkpoint contains project audio.
"""

from contextlib import redirect_stdout
import json
from pathlib import Path
import sys
import os

import numpy as np
import safetensors.torch as st
import torch
import torch.nn.functional as F

import word_edits as we
import word_phones
from singing import RATE


class English:
    """Use the same CMU and optional Flite pronunciations as the note singer."""

    def __init__(self, src, lex):
        vocab = json.loads((src / "utils/f5_tts/g2p/g2p/vocab.json").read_text())[
            "vocab"
        ]
        self.phone2id = {k: int(i) + 1 for k, i in vocab.items()}
        self.phone2id["<SEP>"] = len(self.phone2id) + 2
        self.lex = lex
        self.ipa = dict(
            zip(
                "aa ae ah ao aw ay eh er ey ih iy ow oy uh uw ax b ch d dh f g hh jh k l m n ng p r s sh t th v w y z zh".split(),
                "ɑː æ ʌ ɔː aʊ aɪ ɛ ɚ eɪ ɪ iː oʊ ɔɪ ʊ uː ə b tʃ d ð f ɡ h dʒ k l m n ŋ p ɹ s ʃ t θ v w j z ʒ".split(),
                strict=True,
            )
        )

    def word(self, w, left="", right=""):
        ph = word_phones.english(w, self.lex, singer=True, left=left, right=right)
        items = [self.ipa[x] for x in ph]
        seq = []
        for p in items:
            if seq and (seq[-1] + p) in (
                "tɹ",
                "dɹ",
                "ts",
                "dz",
                "ɪɹ",
                "ɛɹ",
                "ʊɹ",
                "ɑːɹ",
                "ɔːɹ",
                "oːɹ",
            ):
                seq[-1] += p
            else:
                seq.append(p)
        return seq

    def encode(self, text):
        phones = []
        words = we.TOKEN.findall(text.lower().replace("’", "'"))
        for i, w in enumerate(words):
            if phones:
                phones.append("_")
            phones += self.word(w, words[i - 1] if i else "", words[i + 1] if i + 1 < len(words) else "")
        return [self.phone2id[p] for p in phones]


class StereoVAE:
    """Functional stereo Oobleck for the packaged VAE only. Built with Stability AI."""

    def __init__(self, source):
        self.values = source.copy()
        self.kernels = {}
        for k in list(source):
            if not k.endswith("weight_v"):
                continue
            name = k[:-9]
            v = self.values.pop(k)
            gain = self.values.pop(name + ".weight_g")
            w = v * (gain / torch.linalg.vector_norm(v, dim=(1, 2), keepdim=True))
            self.kernels[name] = (w, self.values.pop(name + ".bias", None))
        for k in self.values:
            if not k.endswith((".alpha", ".beta")):
                raise ValueError("Unexpected waveform decoder weights.")
            self.values[k] = self.values[k].exp()[None, :, None]

    def snake(self, x, k):
        return x + torch.sin(x * self.values[k + ".alpha"]).square() / (
            self.values[k + ".beta"] + 1e-9
        )

    def conv(self, x, k, rate=1, dl=1, up=False):
        w, b = self.kernels[k]
        pad = rate // 2 if rate > 1 else (w.shape[2] // 2) * dl
        fn = F.conv_transpose1d if up else F.conv1d
        return fn(x, w, b, stride=rate, padding=pad, dilation=dl)

    def residual(self, x, k):
        for j, d in enumerate((1, 3, 9)):
            path = k.format(j) + ".layers."
            y = self.conv(self.snake(x, path + "0"), path + "1", dl=d)
            x = x + self.conv(self.snake(y, path + "2"), path + "3")
        return x

    def encode(self, x):
        y = x[None] * (0.5011872336 / torch.max(abs(x)).clamp_min(1e-8))
        stem = "encoder.layers."
        y = self.conv(y, stem + "0")
        for i, s in enumerate((2, 4, 4, 8, 8), 1):
            k = stem + str(i) + ".layers."
            y = self.residual(y, k + "{}")
            y = self.conv(self.snake(y, k + "3"), k + "4", rate=s)
        mu, q = self.conv(self.snake(y, stem + "6"), stem + "7").chunk(2, dim=1)
        return (mu + torch.randn_like(mu) * (F.softplus(q) + 0.0001)).transpose(1, 2)

    def decode(self, y):
        stem = "decoder.layers."
        y = self.conv(y.transpose(1, 2), stem + "0")
        for i, s in enumerate((8, 8, 4, 4, 2), 1):
            k = stem + str(i) + ".layers."
            y = self.conv(self.snake(y, k + "0"), k + "1", rate=s, up=True)
            for j, d in enumerate((1, 3, 9), 2):
                path = k + str(j) + ".layers."
                z = self.conv(self.snake(y, path + "0"), path + "1", dl=d)
                y = y + self.conv(self.snake(z, path + "2"), path + "3")
        return self.conv(self.snake(y, stem + "6"), stem + "7")[0].T


def place_tokens(encoder, old, pieces, prefix, total, start, stop):
    """Keep the replacement between its neighbors on the codec clock."""
    data = torch.zeros((1, total), dtype=torch.long)
    last = 0

    def write(text, at, end):
        nonlocal last
        if not text:
            return
        part = encoder.encode(text) + [encoder.phone2id[end]]
        first = max(last, round(at))
        last = first + len(part)
        if last >= total:
            raise ValueError("Too many sounds for the available room. Try Word guide.")
        data[0, first:last] = torch.tensor(part)

    before, word, after = pieces
    write(old, 0, "<SEP>")
    if last > prefix:
        raise ValueError("Use a longer reference or try Word guide.")
    write(before, prefix, "_")
    write(word, start, "_" if after else "<SEP>")
    write(after, stop, "<SEP>")
    return data


def window_mask(total, prefix, start, stop, dtype):
    """Keep most of the neighboring synthesized phrase fixed during sampling."""
    if not 0 < prefix <= start < stop <= total:
        raise ValueError("Check the word's position in the line.")
    centers = torch.arange(total, dtype=dtype) + 0.5
    # A two-frame margin gives the model room for an attack and release.
    rising = ((centers - start + 3.15) / 1.44).clamp(0, 1)
    falling = ((stop + 3.15 - centers) / 1.44).clamp(0, 1)
    mask = (rising * falling)[None, :, None]
    mask[:, :prefix] = 0
    return mask


def pitch_hint(logits, guide, reference_seconds, melody_seconds):
    """Interpolate a measured melody into the target word's pitch probabilities.

    The teacher also encodes the reference performance. Leave those frames,
    the silence between takes and the predicted syllable boundaries intact.
    """
    first, duration, notes = guide
    scale = logits.shape[1] / (reference_seconds + melody_seconds)
    start = reference_seconds + first
    lo, hi = round(start * scale), round((start + duration) * scale)
    if not 0 <= lo < hi <= logits.shape[1] or logits.shape[2] != 128:
        raise ValueError("This melody does not fit the word guide.")
    times = np.arange(lo, hi) / scale - start
    curve = np.interp(
        times, np.linspace(0, duration, len(notes), endpoint=False), notes
    )
    pitch = torch.as_tensor(curve, dtype=logits.dtype, device=logits.device)
    key = torch.arange(128, dtype=logits.dtype, device=logits.device)
    spread = torch.exp(-0.5 * ((key[None] - pitch[:, None]) / 1.05) ** 2)
    original = logits[:, lo:hi].sigmoid()
    # A soft prior keeps some of the singer's original scoops and vibrato.
    blend = torch.lerp(original, spread[None] * 0.994, 0.79)
    out = logits.clone()
    out[:, lo:hi] = torch.logit(blend.clamp(1.0e-6, 1 - 1.0e-6))
    return out


class SingerModel:
    def __init__(self, assets, lex):
        base = Path(assets) / "YingMusic-Singer-Plus"
        src = base / "runtime/src/YingMusicSinger"
        before = sys.path[:]
        sys.path[:0] = [
            str(base / "runtime"),
            str(base / "packages"),
            str(Path(assets) / "SoulX/lib"),
        ]
        try:
            from omegaconf import OmegaConf
            from src.YingMusicSinger.models.model import (
                Singer,
                interpolation_midi_continuous,
            )
            from src.YingMusicSinger.models.dit import DiT
            from src.YingMusicSinger.utils.mel_spectrogram import MelodySpectrogram
            from src.YingMusicSinger.melody.midi_extractor import MIDIExtractor
            from src.YingMusicSinger.utils.lrc_align import align_lrc_sentence_level
        finally:
            sys.path[:] = before
        self.align = align_lrc_sentence_level
        self.interpolate = interpolation_midi_continuous
        torch.set_num_threads(min(8, os.cpu_count() or 4))
        data = st.load_file(str(base / "model.safetensors"), device="cpu")

        def state(prefix):
            return {
                k[len(prefix) :]: data.pop(k)
                for k in list(data)
                if k.startswith(prefix)
            }

        self.vae = StereoVAE(state("vae.model."))
        self.en = English(src, lex)
        cfg = OmegaConf.load(src / "config/YingMusic_Singer.yaml")
        self.teacher = MIDIExtractor()
        self.teacher.load_state_dict(state("midi_teacher."), strict=True, assign=True)
        self.teacher.eval()
        self.spectrum = MelodySpectrogram()
        self.spectrum.load_state_dict(
            state("melody_spectrogram_extract."), strict=True, assign=True
        )
        self.spectrum.eval()
        cfg1 = cfg.model
        spec = cfg1.mel_spec
        with redirect_stdout(sys.stderr):
            dit = DiT(
                **cfg1.arch,
                text_num_embeds=cfg.datasets_cfg.text_num_embeds,
                mel_dim=spec.n_mel_channels,
                use_guidance_scale_embed=False,
            )
        self.model = Singer(
            transformer=dit,
            mel_spec_kwargs=spec,
            is_tts_pretrain=cfg1.is_tts_pretrain,
            melody_input_source=cfg1.melody_input_source,
            cka_disabled=cfg1.cka_disabled,
            num_channels=None,
            extra_parameters=cfg.extra_parameters,
            distill_stage=1,
            use_guidance_scale_embed=False,
        )
        self.model.load_state_dict(state("model."), strict=True, assign=True)
        self.model.eval()
        if data:
            raise ValueError("Unexpected phrase singer weights.")

    def revoice(self, prompt, prior, tokens, melody, seed, first, duration, cfg, start):
        """Start the flow from a noisy encoding of the generated vocal group.

        The preceding take contributes timing, harmony and room. Only its
        latent representation enters the solver. No waveform is spliced
        from the reference recording. Keep the prompt and padded edges
        on their path toward silence while the word changes.
        """
        length = prompt.shape[1]
        source = torch.cat([prompt, prior], dim=1)
        n = source.shape[1]
        if (
            n != tokens.shape[1]
            or start not in (9, 10, 11, 12)
            or self.model.melody_input_source != "some_pretrain_fuzzdisturb"
        ):
            raise ValueError(
                "This voice cannot use the saved ensemble. Try Word guide."
            )
        pitch = (
            F.interpolate(
                melody.transpose(1, 2), size=n, mode="linear", align_corners=False
            )
            .transpose(1, 2)
            .clone()
        )
        pitch = self.model.smoothMelody_MIDIFuzzDisturb(pitch)
        pitch[:, :length] = 0
        reference = torch.zeros_like(source)
        reference[:, :length] = prompt
        t = (torch.arange(n) + 0.5 - length) / (RATE / 2048)
        left = ((t - first + 0.22) / 0.14).clamp(0, 1)
        right = ((first + duration + 0.24 - t) / 0.14).clamp(0, 1)
        mask = (left * right)[None, :, None]
        noise = torch.randn(source.shape, generator=torch.Generator().manual_seed(seed))

        def bridge(t):
            return noise * (1.0 - t) + source * t

        # Use the same shifted time grid as the phrase voice, entering
        # partway along the path from noise to singing.
        grid = np.linspace(0.0, 1.0, 19)[start:]
        times = grid / (2.0 - grid)
        x = bridge(times[0])
        for a, b in zip(times, times[1:]):
            output = self.model.transformer(
                x=x,
                cond=reference,
                text=tokens,
                midi=pitch,
                time=torch.tensor(a, dtype=x.dtype),
                mask=None,
                drop_audio_cond=False,
                drop_text=False,
                drop_midi=False,
                cache=False,
                cfg_infer=True,
                cfg_infer_ids=(True, False, False, True),
            )[0]
            voiced, noise_only = output.chunk(2, dim=0)
            x = x + (b - a) * (voiced + cfg * (voiced - noise_only))
            x = mask * x + (1 - mask) * bridge(b)
        return x

    @torch.inference_mode()
    def infill(self, reference, melody, generated, old, pieces, first, n, curve, seed):
        """Sing one opening in a generated line. Discard all other samples.

        The isolated performance supplies the singer prompt and pitch. The
        audio conditioning around the gap comes from the synthesized vocals.
        No instrumental or recorded audio is pasted into the edit.
        """
        if (
            min(len(reference), len(melody)) < 2048
            or len(reference) > 10 * RATE
            or len(melody) > 6 * RATE
            or generated.shape != melody.shape
            or not 0 <= first < first + n <= len(melody)
        ):
            raise ValueError("Try a shorter edit or Word guide.")
        torch.set_num_threads(min(6, os.cpu_count() or 4))
        torch.manual_seed(seed)

        def wave(x, silence):
            return F.pad(
                torch.from_numpy(np.ascontiguousarray(x.T, dtype="float32")),
                (0, round(RATE * silence)),
            )

        a = wave(reference, 0.48)
        b = wave(melody, 0.86)
        prompt = self.vae.encode(a)
        prior = self.vae.encode(wave(generated, 0.86))
        known = torch.cat((prompt, prior), 1)
        total, prefix = known.shape[1], prompt.shape[1]
        start = prefix + first / 2048
        stop = start + n / 2048
        tokens = place_tokens(self.en, old, pieces, prefix, total, start, stop)
        mask = window_mask(total, prefix, start, stop, known.dtype)
        ref = torch.where(mask < 0.03, known, torch.zeros_like(known))
        mel = torch.cat([self.spectrum(w, RATE) for w in (a, b)], 2).transpose(1, 2)
        notes, edges = self.teacher(mel)
        if curve is not None:
            notes = pitch_hint(
                notes,
                (first / RATE, n / RATE, curve),
                a.shape[-1] / RATE,
                b.shape[-1] / RATE,
            )
        aligned, _ = self.interpolate(midi_p=notes, bound_p=edges, total_len=total)
        hint = self.model.smoothMelody_MIDIFuzzDisturb(aligned) * mask
        noise = torch.randn(known.shape, generator=torch.Generator().manual_seed(seed))
        grid = np.linspace(0, 1, 17)
        grid = grid / (2 - grid)
        x = noise
        for t, u in zip(grid, grid[1:]):
            prediction = self.model.transformer(
                x=x,
                cond=ref,
                text=tokens,
                midi=hint,
                time=torch.tensor(float(t), dtype=x.dtype),
                mask=None,
                drop_audio_cond=False,
                drop_text=False,
                drop_midi=False,
                cache=False,
                cfg_infer=True,
                cfg_infer_ids=(True, False, False, True),
            )[0]
            voiced, blank = prediction.chunk(2, dim=0)
            x = x + float(u - t) * (voiced + 3.0 * (voiced - blank))
            # At the next sampling time, restore the neighbors to the same
            # noise level as the new center. Leave no hard seam at the cut.
            x = mask * x + (1 - mask) * (noise * float(1 - u) + known * float(u))
        made = self.vae.decode(x[:, prefix:-4]).numpy()
        return made[first : first + n].copy()

    @torch.inference_mode()
    def sing(
        self,
        reference,
        melody,
        old,
        new,
        seed=666,
        steps=24,
        cfg=3.0,
        shift=0.5,
        sil=0.5,
        guide=None,
        ensemble=None,
    ):
        if (
            min(len(reference), len(melody)) < 2048
            or max(len(reference), len(melody)) > RATE * 10
        ):
            raise ValueError("Use a shorter sung line or the note guide.")
        torch.set_num_threads(min(8, os.cpu_count() or 4))
        torch.manual_seed(seed)
        rate = RATE / 2048

        def wave(x, t):
            return F.pad(
                torch.from_numpy(np.ascontiguousarray(x.T, dtype="float32")),
                (0, round(RATE * t)),
            )

        melody_shape = melody.shape
        a = wave(reference, sil)
        b = wave(melody, 1.0)
        u = self.vae.encode(a)
        v = self.vae.encode(b)
        length = u.shape[1]
        midi = torch.cat((u, v), dim=1)
        total = midi.shape[1]
        notes = torch.cat([self.spectrum(x, RATE) for x in (a, b)], dim=2).transpose(
            1, 2
        )
        melody, edges = self.teacher(notes)
        if guide is not None:
            melody = pitch_hint(melody, guide, a.shape[-1] / RATE, b.shape[-1] / RATE)
        if (
            len(self.en.encode(old)) + 2 >= length
            or len(self.en.encode(new)) + 2 >= total - length
        ):
            raise ValueError(
                "The syllables need a longer cut. Try the word or note guide."
            )
        tokens, _ = self.align(self.en, [0.0, length / rate], [old, new], total, rate)
        tokens = torch.as_tensor(tokens, dtype=torch.long)[None]
        if ensemble is not None:
            previous, first, duration, start = ensemble
            if previous.shape != melody_shape or not np.isfinite(previous).all():
                raise ValueError("The previous stereo vocal does not match the guide.")
            prior = self.vae.encode(wave(previous, 1.0))
            take = self.revoice(
                u, prior, tokens, melody, seed, first, duration, cfg, start
            ).float()
        else:
            take = self.model.sample(
                cond=u,
                midi_in=midi,
                text=tokens,
                duration=total,
                steps=steps,
                cfg_strength=cfg,
                sway_sampling_coef=None,
                use_epss=False,
                seed=seed,
                midi_p=melody,
                t_shift=shift,
                bound_p=edges,
                guidance_scale=cfg,
            )[0].float()
        audio = self.vae.decode(take[:, length : -int(rate)]).numpy()
        if not np.isfinite(audio).all() or len(audio) < 2 or np.max(abs(audio)) <= 1e-6:
            raise ValueError("The phrase singer returned no usable audio.")
        return audio
