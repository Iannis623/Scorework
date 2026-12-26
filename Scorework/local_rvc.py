"""Local Scorework RVC v2 adaptation, pitch estimation and latent retrieval.

Only a CHiAKi guide reaches the content encoder for conversion. Reference
features are learned from the separated recording and stay in the session.
"""

from pathlib import Path
import hashlib, json, os, pickle, struct
import model_store
import numpy as np
from scipy import signal, ndimage
import soundfile as sf
import torch, torchaudio
from torch.nn import functional as F
import singing
import model_audio
from rvc_core.infer.module.models import SynthesizerTrnMs768NSFsid
from diction import normalize

CORE = Path(__file__).parent / "rvc_core"


def tensor(path):
    return torch.load(path, weights_only=True, map_location="cpu", mmap=True)


def generator(home):
    g = SynthesizerTrnMs768NSFsid(
        513,
        32,
        **json.loads((CORE / "32k.json").read_text())["model"],
        sr=32000,
        is_half=False,
    )
    g.load_state_dict(tensor(home / "G.pth")["model"])
    return g.eval()


class Pitch:
    def __init__(self, home):
        self.p = singing.onnx(home / "rmvpe.onnx")
        self.mel = torchaudio.functional.melscale_fbanks(
            513, 30, 8000, 128, 16000, norm="slaney", mel_scale="htk"
        )

    @torch.no_grad()
    def pitch(self, x):
        a = signal.resample_poly(x, 160, 441)
        ts = torch.from_numpy(a.astype("f"))
        m = (
            (
                self.mel.T
                @ torch.stft(
                    ts,
                    1024,
                    160,
                    1024,
                    window=torch.hann_window(1024),
                    return_complex=True,
                ).abs()
            )
            .clamp_min(1.0e-5)
            .log()
        )
        n = m.shape[-1]
        out = self.p.run(
            None, {"input": torch.nn.functional.pad(m[None], (0, -n % 32)).numpy()}
        )[0][0, :n]
        ix = out.argmax(1)
        w = out * (np.abs(ix[:, None] - np.arange(360)) <= 4)
        hz = 10 * 2 ** (
            (
                1997.3794084376191
                + 20 * (w @ np.arange(360)) / np.maximum(1e-8, w.sum(1))
            )
            / 1200
        )
        hz[out.max(1) < 0.03] = 0
        return ts, hz


class Front(Pitch):
    def __init__(self, home):
        self.h = torchaudio.models.hubert_base()
        self.h.load_state_dict(tensor(home / "hubert.pth"))
        self.h.eval()
        super().__init__(home)

    @torch.no_grad()
    def extract(self, x):
        ts, hz = self.pitch(x)
        f = self.h.extract_features(ts[None])[0][-1][0]
        return f, torch.from_numpy(hz.astype("f"))


def coarse(f):
    mel = 1127 * (1 + f / 700).log()
    low, high = 1127 * np.log(1 + np.array([50, 1100]) / 700)
    return ((mel - low) * 254 / (high - low) + 1).round().clamp(1, 255).long()


def analyze(path, phrases, front):
    bank = []
    with sf.SoundFile(path) as audio:
        if audio.samplerate != 44100:
            raise ValueError("RVC needs a 44.1 kHz separated vocal.")
        for q in phrases:
            a = round((q["start"] - 0.18) * 44100)
            n = round((sum(f for w, f in q["units"]) / singing.FPS + 0.44) * 44100)
            audio.seek(max(0, min(len(audio), a)))
            x = model_audio.mono(audio.read(n + min(0, a), dtype="float32", always_2d=True))
            if a < 0:
                x = np.pad(x, (-a, 0))
            if len(x) < 4410:
                raise ValueError("Check vocal phrase timing.")
            x = signal.sosfilt(
                signal.butter(5, 48, btype="high", fs=44100, output="sos"), x
            ).astype("f")
            x = x * (0.85 / max(0.001, abs(x).max()))
            h, f = front.extract(x)
            y = torch.from_numpy(signal.resample_poly(x, 320, 441))
            k = len(h) * 2
            bank.append((h.clone(), f[:k].clone(), y[: k * 320].clone()))
    return bank


def fit(g, bank, progress=None):
    # Freeze the vocoder and acoustic posterior. Fit the content prior and normalizing flow by KL.
    g.requires_grad_(False)
    samples = []
    with torch.no_grad():
        window = torch.hann_window(1024)
        for h, f, y in bank:
            n = len(f)
            spec = torch.stft(
                F.pad(y[None], (352, 352), mode="reflect"),
                1024,
                320,
                1024,
                window=window,
                center=False,
                return_complex=True,
            ).abs()
            _, m_q, l_q, _ = g.enc_q(
                spec, torch.LongTensor([n]), g=g.emb_g.weight[:1, :, None]
            )
            if n > 112 and (f > 0).sum() > 25:
                samples.append(
                    (h.repeat_interleave(2, dim=0), coarse(f), m_q[0].T, l_q[0].T)
                )
    g.enc_p.requires_grad_(True)
    g.flow.requires_grad_(True)
    opt = torch.optim.AdamW(
        [
            dict(params=g.enc_p.parameters(), lr=6.0e-5),
            dict(params=g.flow.parameters(), lr=4.0e-5),
        ],
        betas=(0.8, 0.99),
    )
    if not samples:
        raise ValueError(
            "RVC needs at least one voiced phrase longer than 1.12 seconds including padding."
        )
    rng = np.random.default_rng(692)
    for step in range(1, 451):
        chunks = []
        for j in rng.integers(len(samples), size=4):
            e = samples[j]
            k = rng.integers(0, len(e[0]) - 112)
            chunks.append([v[k : k + 112] for v in e])
        h, p, mq, lq = [torch.stack(t) for t in zip(*chunks)]
        m, l, mask = g.enc_p(h, p, torch.full((4,), 112))
        z = mq + torch.randn_like(mq) * lq.exp()
        zp = g.flow(
            z.transpose(1, 2), mask, g=g.emb_g.weight[:1, :, None].expand(4, -1, -1)
        )
        loss = (
            l - lq.transpose(1, 2) - 0.5 + 0.5 * (zp - m).square() * torch.exp(-2 * l)
        ).mean()
        opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(g.parameters(), 1.0)
        opt.step()
        if progress and step % 30 == 0:
            progress(step)

    return {
        k: v.detach().clone()
        for k, v in g.state_dict().items()
        if k.startswith(("enc_p.", "flow."))
    }


@torch.no_grad()
def index(g, bank):
    emb = g.emb_g.weight[:1, :, None]
    rows = []
    for h, f, y in bank:
        spec = torch.stft(
            F.pad(y[None], (352, 352), mode="reflect"),
            1024,
            320,
            1024,
            window=torch.hann_window(1024),
            center=False,
            return_complex=True,
        ).abs()
        _, m, _, _ = g.enc_q(spec, torch.LongTensor([len(f)]), g=emb)
        rows.append((h.clone(), f.clone(), m[0].T.reshape(len(h), -1).contiguous()))
    return rows


def file_id(path, phrases):
    digest = hashlib.sha256(b"scorework-rvc-32-v1")
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    timings = [(q["start"], sum(t for w, t in q["units"])) for q in phrases]
    digest.update(json.dumps(timings).encode())
    return digest.hexdigest()


def profile_version():
    """Only the fixed content, pitch and generator weights affect training.

    Relocating a project, changing guide singers or repairing a dictionary
    should never force a new adaptation of the same recording.
    """
    sources = {}
    for key in ("pitch", "rvc"):
        sources.update(model_store.CATALOG[key]["files"])
    return hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()


def store(profile, weights, rows):
    tmp = profile.with_suffix(f".{os.getpid()}.tmp")
    try:
        torch.save(dict(models=profile_version(), weights=weights, rows=rows), tmp)
        tmp.replace(profile)
    finally:
        tmp.unlink(missing_ok=True)


def profile_data(path, generator, count):
    """Reuse complete local profiles, including the original two-field format."""
    if not path.is_file():
        return None
    try:
        saved = tensor(path)
    except (OSError, EOFError, ValueError, RuntimeError, pickle.UnpicklingError,
            LookupError, TypeError, AttributeError, struct.error):
        return None
    if not isinstance(saved, dict) or ("models" in saved and (
            not isinstance(saved["models"], str) or saved["models"] != profile_version())):
        return None
    rows, weights = saved.get("rows"), saved.get("weights")
    if not isinstance(rows, (tuple, list)) or not rows or len(rows) != count:
        return None
    if not isinstance(weights, dict):
        return None
    expected = {k: v for k, v in generator.state_dict().items() if k.startswith(("enc_p.", "flow."))}
    if expected.keys() != weights.keys():
        return None

    def valid(t, shape):
        return (isinstance(t, torch.Tensor) and t.layout == torch.strided
                and t.device.type == "cpu" and t.dtype == torch.float32
                and t.shape == shape and torch.isfinite(t).all().item())

    for key, value in weights.items():
        if not valid(value, expected[key].shape):
            return None
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) != 3:
            return None
        h, f, z = row
        if not isinstance(h, torch.Tensor) or h.ndim != 2 or len(h) < 4:
            return None
        if not (valid(h, (len(h), 768)) and valid(f, (len(h) * 2,)) and valid(z, (len(h), 384))):
            return None
    return saved


class Converter:
    def __init__(self, home, path, folder, phrases, guide, mode):
        self.prompt = None
        self.guide = guide
        self.mode = mode
        self.home = home
        self.path = path
        self.phrases = phrases
        self.ids = {q["start"]: i for i, q in enumerate(phrases)}
        self.cache = folder / ".local-rvc"
        self.cache.mkdir(mode=0o700, exist_ok=True)
        self.key = file_id(path, phrases)
        self.models = model_store.fingerprint(home.parent.parent.parent, "rvc")
        self.profile = self.cache / (self.key + ".pt")
        self.front = None
        self.lex = singing.dictionary(home.parent / "cmudict.dict")

    def prepare(self, progress=None):
        torch.set_num_threads(min(7, os.cpu_count() or 1))
        torch.manual_seed(10)
        g = generator(self.home)
        self.front = Front(self.home)
        pack = profile_data(self.profile, g, len(self.phrases))
        if pack is not None:
            g.load_state_dict(pack["weights"], strict=False)
            self.rows = pack["rows"]
        else:
            bank = analyze(self.path, self.phrases, self.front)
            weights = fit(g, bank, progress)
            g.remove_weight_norm()
            self.rows = index(g, bank)
            store(self.profile, weights, self.rows)
            g = generator(self.home)
            g.load_state_dict(weights, strict=False)
        g.remove_weight_norm()
        self.g = g.eval()
        self.emb = g.emb_g.weight[:1, :, None]
        self.db = F.normalize(torch.cat([h for h, f, z in self.rows]))
        self.latents = torch.cat([z for h, f, z in self.rows])
        self.offsets = np.cumsum([0] + [len(h) for h, f, z in self.rows])

    @torch.no_grad()
    def convert(self, x, j, aligned):
        h, f = self.front.extract(x)
        n = len(x)
        k = len(h) * 2
        if aligned:
            start, end = self.offsets[j : j + 2]
            sim = F.normalize(h) @ self.db[start:end].T
            delta = torch.arange(len(h))[:, None] - torch.arange(end - start)[None, :]
            weights, idx = (sim - 0.0035 * delta.float().square()).topk(4, dim=1)
            w = torch.softmax(weights * 19, dim=1).unsqueeze(-1)
            idx += int(start)
        else:
            sim = F.normalize(h) @ self.db.T
            weights, idx = sim.topk(5, dim=1)
            w = torch.softmax(weights * 36, dim=1).unsqueeze(-1)
        post = (self.latents[idx] * w).sum(1).reshape(k, -1).T[None]
        h = h.repeat_interleave(2, dim=0)
        f = f[:k].clone()
        src = self.rows[j][1][:k]
        m = min(len(src), k)
        voiced = (f[:m] > 0) & (src[:m] > 0) & ((f[:m] / src).log2().abs() < 0.35)
        f[:m] = torch.where(voiced, f[:m].lerp(src, 0.85), f[:m])
        torch.manual_seed(709)
        mean, _, mask = self.g.enc_p(h[None], coarse(f)[None], torch.tensor([k]))
        prior = self.g.flow(mean, mask, g=self.emb, reverse=True)
        z = prior.lerp(post, 0.72 if aligned else 0.58)
        y = self.g.dec(z, f[None], g=self.emb)[0, 0].numpy()
        y = signal.resample_poly(y, 441, 320)
        return np.pad(y, (0, max(0, n - len(y))))[:n]

    @torch.no_grad()
    def reconstruct(self, x, j):
        """Use the synchronized posterior only for an unchanged performance."""
        from reconstruct import rebuild

        n = len(x)
        hcf, fch = self.front.extract(x)
        h, f, post = self.rows[j]
        k = len(f)
        z = post.reshape(k, -1).T[None]
        # Align the 15-hop guide to the 180ms margin used by RVC.
        ts = torch.arange(len(h)).clamp(0, len(hcf) - 1)
        ch = hcf[ts].repeat_interleave(2, dim=0)
        p = fch[torch.arange(k).clamp(0, len(fch) - 1)]
        m = (p > 0) & (f > 0) & ((p / f).log2().abs() < 0.2)
        f = torch.where(m, torch.lerp(f, p, 0.18), f)
        torch.manual_seed(709)
        xx, _, mask = self.g.enc_p(ch[None], coarse(f)[None], torch.tensor([k]))
        prior = self.g.flow(xx, mask, g=self.emb, reverse=True)
        similarity = F.cosine_similarity(h, hcf[ts], dim=1).repeat_interleave(2)
        a = (0.18 * (similarity + 0.35).clamp(0.3, 1.15))[None, None]
        y = self.g.dec(z.lerp(prior, a), f[None], g=self.emb)[0, 0].numpy()
        y = signal.resample_poly(y, 441, 320)[round(0.18 * 44100) - 15 * 512 :]

        v = np.pad(y, (0, max(0, n - len(y))))[:n]
        start = round(self.phrases[j]["start"] * 44100) - 15 * 512
        with sf.SoundFile(self.path) as track:
            track.seek(max(0, min(start, len(track))))
            src = model_audio.mono(track.read(
                max(0, n + min(0, start)), dtype="float32", always_2d=True
            ))
        src = np.pad(src, (max(0, -start), max(0, n - len(src) + min(0, start))))[:n]
        if src.std() < 1e-5 or v.std() < 1e-5 or n < 1025:
            return v
        if not hasattr(self, "vocoder"):
            self.vocoder = singing.onnx(
                self.home.parent / "Chiaki/dsvocoder/chiaki_vocoder_2026.12.1.onnx"
            )
            self.filters = torchaudio.functional.melscale_fbanks(
                1025, 40, 16000, 128, 44100, norm="slaney", mel_scale="slaney"
            )

        def spect(samples):
            spec = torch.stft(
                torch.from_numpy(samples),
                2048,
                512,
                2048,
                window=torch.hann_window(2048),
                center=True,
                return_complex=True,
            ).abs()
            return (spec.T @ self.filters).clamp(min=1e-5).log().numpy()

        # Limit the reference correction before generating a new phase seed.
        target = spect(src)
        rvc = spect(v * (src.std() / v.std()))
        hz = self.rows[j][1].numpy()
        time = np.arange(len(target)) * 512 / 44100 + 0.18 - 15 * 512 / 44100
        pitch = np.interp(time, np.arange(len(hz)) * 0.01, hz)
        mel = (rvc + 0.90 * np.clip(target - rvc, -3.6, 3.6)).astype("f")
        seed = self.vocoder.run(None, dict(mel=mel[None], f0=pitch.astype("f")[None]))[
            0
        ].ravel()
        return rebuild(src, seed[:n], 2048, np.random.default_rng(945), 6)

    def sing(self, q):
        x = self.guide.sing(q)
        j = self.ids[q["start"]]
        aligned = (
            self.mode in ("rvc_time", "rvc_ref")
            and self.phrases[j]["units"] == q["units"]
        )
        ref = self.mode == "rvc_ref" and aligned
        version = "rebuild-v1" if ref else ""
        key = hashlib.sha256(
            (version + self.key + self.models + str(aligned) + str(j)).encode() + x.tobytes()
        ).hexdigest()
        f = self.cache / (key + ".wav")
        y = singing.cached_wave(f, len(x))
        if y is None:
            # Regenerate just this phrase. A truncated cache is not a
            # reason to delete the singer's profile or other good phrases.
            if self.front is None:
                self.prepare()
            y = self.reconstruct(x, j) if ref else self.convert(x, j, aligned)
            if y.shape != x.shape or not np.isfinite(y).all():
                raise ValueError("The voice conversion produced invalid audio. Try another guide.")
            singing.save_wave(f, y)
        if self.mode not in ("rvc_lite", "rvc_rich"):
            return y
        x = normalize(x)
        y = normalize(y)
        vel = np.ones(len(x))
        pos = 512 * 15
        for _, n in singing.sung_units(q, self.lex):
            vel = np.minimum(
                vel,
                1 - 0.94 * np.exp(-(((np.arange(len(x)) - pos - 1650) / 5000) ** 2)),
            )
            pos += 512 * n

        def env(v):
            return np.sqrt(ndimage.uniform_filter1d(v**2, 3530).clip(1.0e-6))

        a, b = (0.08, 0.38) if self.mode == "rvc_lite" else (0.26, 0.65)
        ratio = (a + b * vel) * np.minimum(1, env(x) / env(y))
        return (x + ratio * y).astype("f")
