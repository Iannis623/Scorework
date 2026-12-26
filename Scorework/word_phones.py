"""One local pronunciation for melody, guide and consonant synthesis.

CMUdict supplies stress for known English words. Local eSpeak NG on Windows
or system Flite on Linux handles unfamiliar names and coinages.
"""

from functools import lru_cache
import ctypes
import re
import sys

VOWELS = set("AA AE AH AO AW AY EH ER EY IH IY OW OY UH UW".split())
CONS = set("B CH D DH F G HH JH K L M N NG P R S SH T TH V W Y Z ZH".split())
VALID = CONS | {v + s for v in VOWELS for s in "012"}


@lru_cache(maxsize=1)
def _load():
    ptr = ctypes.c_void_p
    string = ctypes.c_char_p
    try:
        # Resolve the optional CMU lexicon via the installed Flite 2 ABI.
        flite = ctypes.CDLL("libflite.so.1")
        cmu = ctypes.CDLL("libflite_cmulex.so.1")
        for lib, fn, args, returns in (
            (flite, "flite_init", [], ctypes.c_int),
            (cmu, "cmu_lex_init", [], ptr),
            (flite, "lex_lookup", [ptr, string, string, ptr], ptr),
            (flite, "val_car", [ptr], ptr),
            (flite, "val_cdr", [ptr], ptr),
            (flite, "val_string", [ptr], string),
            (flite, "delete_val", [ptr], None),
        ):
            f = getattr(lib, fn)
            f.argtypes = args
            f.restype = returns
        flite.flite_init()
        ref = cmu.cmu_lex_init()
        if ref:
            return flite, cmu, ref
    except (OSError, AttributeError):
        return None


@lru_cache(maxsize=512)
def predict(word):
    if not re.fullmatch("[a-z]{2,56}", word):
        return ()
    if sys.platform == "win32":
        import word_diction

        try:
            return word_diction.pronounce("en", (word,))[0]
        except ValueError:
            return ()
    libs = _load()
    if not libs:
        return ()
    flite, cmu, ref = libs
    start = flite.lex_lookup(ref, word.encode("ascii"), None, None)
    if not start:
        return ()
    try:
        out = []
        item = start
        while item and len(out) < 112:
            raw = flite.val_string(flite.val_car(item))
            if not raw:
                return ()
            name = raw.decode("ascii", errors="replace").upper().replace("AX", "AH")
            if name not in VALID:
                return ()
            out.append(name)
            item = flite.val_cdr(item)
        if item or not any(p[-1].isdigit() for p in out):
            return ()
        if not any(p.endswith("1") for p in out):
            i = next(i for i, p in enumerate(out) if p[-1].isdigit())
            out[i] = out[i][:-1] + "1"
        return tuple(out)
    finally:
        flite.delete_val(start)


def unstressed(seq):
    return ["ax" if ph == "AH0" else ph.rstrip("012").lower() for ph in seq]


def english(text, lex, *, singer=False, weak=None):
    """Resolve the same spelling for the phrase singer and the guide singer.

    The phrase model expects stressed CMU names. The guide's lexicon already
    uses lower-case names without stress. Preserve any user-supplied aliases.
    """
    from lyric_rhythm import spoken

    seq = []
    weak = weak or {}
    for word in re.findall("[a-z']+", spoken(text).lower().replace("’", "'")):
        plain = word.strip("'")
        if not plain:
            continue
        ph = weak.get(word) or lex.get(word) or lex.get(plain) or lex.get(word.replace("'", ""))
        seq.extend(ph or aliases(plain, lex, singer=singer))
    return seq or (["ah"] if singer else ["AH1"])


def aliases(word, lex, *, singer=False):
    """Use regular inflections before approximating an unknown word."""
    def convert(seq):
        return unstressed(seq) if singer else list(seq)

    word = word.replace("'", "")
    if not 2 <= len(word) <= 56:
        return list(lex.get(word, ())) or convert(["AH1"])
    # A stretched vowel in a lyric is still one vowel. Prefer a standard
    # double-letter spelling, then try the single-letter spelling.
    for count in (2, 1):
        compact = re.sub(r"([a-z])\1{2,}", lambda m: m[1] * count, word)
        if compact in lex:
            return list(lex[compact])
    for ending, phones in (
        ("ing", ["IH0", "NG"]),
        ("ed", ["D"]),
        ("ly", ["L", "IY0"]),
        ("s", ["Z"]),
    ):
        if word.endswith(ending) and len(word) > len(ending) + 2:
            stem = word[: -len(ending)]
            for test in (stem, stem + "e", stem[:-1] if stem[-1] == stem[-2] else ""):
                if test not in lex:
                    continue
                base = lex[test]
                tail = base[-1].upper()
                if ending == "ed":
                    if tail in ("D", "T"):
                        phones = ["IH0", "D"]
                    elif tail in ("P", "K", "F", "S", "SH", "CH", "TH"):
                        phones = ["T"]
                elif ending == "s":
                    if tail in ("S", "Z", "SH", "ZH", "CH", "JH"):
                        phones = ["IH0", "Z"]
                    elif tail in ("P", "T", "K", "F", "TH"):
                        phones = ["S"]
                return base + convert(phones)
    for i in sorted(range(3, len(word) - 2), key=lambda j: abs(j - len(word) / 2)):
        if word[:i] in lex and word[i:] in lex:
            return lex[word[:i]] + lex[word[i:]]
    proposed = predict(word)
    if proposed:
        return convert(proposed)
    return sum((lex.get(c, []) for c in word), []) or convert(["AH1"])
