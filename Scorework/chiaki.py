"""English guide voice for conversion. Guide Vocal: CHiAKi (DiffSinger) v1.8.1."""

import json
import numpy as np
import singing


class Chiaki(singing.Singer):
    def __init__(self, assets, bank):
        self.d = singing.dictionary(assets / "cmudict.dict")
        self.models = {}
        self.ids = {}
        self.emb = {}
        for name in ["dsdur", "dsvariance", "dsmain"]:
            self.ids[name] = json.loads(
                (
                    bank
                    / "files"
                    / (
                        "phonemes.json"
                        if name == "dsmain"
                        else "phonemes-variance.json"
                    )
                ).read_text()
            )
            folder = bank if name == "dsmain" else bank / name
            self.emb[name] = np.fromfile(folder / "embeds/chiaki.emb", "<f4")
        for name, file in [
            ("dsdur/linguistic", "files/linguistic-dur"),
            ("dsdur/dur", "files/dur"),
            ("dsvariance/linguistic", "files/linguistic-variance"),
            ("dsvariance/variance", "files/variance"),
            ("dsmain/acoustic", "files/acoustic"),
            ("dsvocoder/gda_pc-hifigan", "dsvocoder/chiaki_vocoder_2026.12.1"),
        ]:
            self.models[name] = singing.onnx(bank / (file + ".onnx"))

    def info(self, name, ph):
        ids = self.ids[name]
        return dict(
            tokens=np.array(
                [[ids[s if s in ids else "en/" + s] for s in ph]], np.int64
            ),
            languages=np.array([[0 if s in ids else 3 for s in ph]], np.int64),
        )

    def run(self, model, **x):
        if model == "dsdur/dur":
            x.pop("word_dur")
            x.pop("word_div")
        if model in ("dsmain/acoustic", "dsvariance/variance"):
            x.pop("voicing")
        if model == "dsvariance/variance":
            x["retake"] = x["retake"][:, :, :2]
            b, t = super().run(model, **x)
            return b, None, t
        if model == "dsmain/acoustic":
            x["depth"] = np.asarray(0.3, np.float32)
        return super().run(model, **x)
