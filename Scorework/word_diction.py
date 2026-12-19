"""Word-specific pronunciation hints for the local English singing voices.

The spelling stays in the user's lyrics and in any note linked to the word.
Only the singer sees the temporary dictionary entry. Optional eSpeak NG
does text-to-phoneme conversion in a short, isolated local helper process.
No eSpeak speech samples are generated, played or mixed.
"""

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import word_edits as we
import word_phones

# Approximate foreign sounds using the existing singers' shared vocabulary.
# The phoneme separator is requested explicitly so affricates and diphthongs
# remain distinct. Preserve stress on each vowel when possible.
IPA = {
    "a": "AA",
    "ɑ": "AA",
    "ɐ": "AH",
    "ɒ": "AO",
    "æ": "AE",
    "e": "EH",
    "ɛ": "EH",
    "ɜ": "ER",
    "ɚ": "ER",
    "ɝ": "ER",
    "ə": "AH",
    "ɘ": "AH",
    "ʌ": "AH",
    "ɤ": "AH",
    "i": "IY",
    "ı": "IH",
    "ɨ": "IH",
    "ɪ": "IH",
    "y": "IY",
    "ʏ": "IH",
    "o": "OW",
    "ɔ": "AO",
    "ø": "ER",
    "œ": "EH",
    "ɵ": "OW",
    "u": "UW",
    "ɯ": "UH",
    "ʉ": "UW",
    "ʊ": "UH",
    "aɪ": "AY",
    "ai": "AY",
    "aj": "AY",
    "ɑɪ": "AY",
    "ɑj": "AY",
    "aʊ": "AW",
    "au": "AW",
    "aw": "AW",
    "ɑʊ": "AW",
    "ɔɪ": "OY",
    "ɔj": "OY",
    "oi": "OY",
    "oɪ": "OY",
    "əʊ": "OW",
    "oʊ": "OW",
    "ou": "OW",
    "eɪ": "EY",
    "ei": "EY",
    "ej": "EY",
    "ɡ": "G",
    "ʒ": "ZH",
    "ʐ": "ZH",
    "ʑ": "ZH",
    "ʃ": "SH",
    "ʂ": "SH",
    "ɕ": "SH",
    "ŋ": "NG",
    "ɲ": "N Y",
    "ɳ": "N",
    "ɱ": "M",
    "ʎ": "L Y",
    "ɫ": "L",
    "tʃ": "CH",
    "tɕ": "CH",
    "tʂ": "CH",
    "dʒ": "JH",
    "dʐ": "JH",
    "dʑ": "JH",
    "ts": "T S",
    "dz": "D Z",
    "θ": "TH",
    "ð": "DH",
    "β": "V",
    "ʋ": "V",
    "ʀ": "R",
    "ʁ": "R",
    "ɹ": "R",
    "ɾ": "R",
    "ɻ": "R",
    "ɽ": "R",
    "h": "HH",
    "ɦ": "HH",
    "ç": "HH",
    "χ": "HH",
    "x": "HH",
    "ɣ": "G",
    "c": "K",
    "ɟ": "G",
    "j": "Y",
    "ʝ": "Y",
    "ɥ": "W",
    "ʔ": "",
    **{p: p.upper() for p in "bdfgklmnprstvwz"},
}
ALPHABETS = {"el": ("GREEK",), "ru": ("CYRILLIC",)}


def map_phones(text):
    seq = []
    for value in re.split(r"[|\s]+", text.strip()):
        if not value:
            continue
        if "(" in value or ")" in value:
            raise ValueError("This spelling switched languages. Try Sing as.")
        stress = "1" if "ˈ" in value else "2" if "ˌ" in value else "0"
        nasal = "\u0303" in value
        phone = "".join(
            c
            for c in unicodedata.normalize("NFD", value)
            if c not in "ˈˌːˑʲʷʰ" and not unicodedata.combining(c)
        )
        if not phone:
            continue
        parts = [phone] if phone in IPA else list(phone)
        for part in parts:
            if part not in IPA:
                raise ValueError(
                    "That sound is unavailable. Try a spelling in Sing as."
                )
            for sound in IPA[part].split():
                if sound in word_phones.VOWELS:
                    seq.append(sound + stress)
                    if nasal:
                        seq.append("N")
                    stress = "0"
                else:
                    seq.append(sound)
    if not 1 <= len(seq) <= 96 or not all(p in word_phones.VALID for p in seq):
        raise ValueError("Try a shorter pronunciation in Sing as.")
    vowels = [i for i, p in enumerate(seq) if p[-1].isdigit()]
    if not vowels:
        raise ValueError("A sung word needs a vowel. Try Sing as.")
    if not any(seq[i][-1] == "1" for i in vowels):
        i = vowels[0]
        seq[i] = seq[i][:-1] + "1"
    return tuple(seq)


def local_read(lang, tokens):
    """Call only the text conversion functions of the installed library."""
    import ctypes as c

    if (
        lang not in we.DICTION
        or not isinstance(tokens, list)
        or not 1 <= len(tokens) <= 128
    ):
        raise ValueError("Invalid local pronunciation request.")
    if not all(
        isinstance(w, str) and len(w) <= 56 and we.TOKEN.fullmatch(w) for w in tokens
    ):
        raise ValueError("Use simple words or a short spelling in Sing as.")
    data_path = None
    if sys.platform == "win32":
        import espeakng_loader

        lib = c.CDLL(espeakng_loader.get_library_path())
        data_path = str(Path(espeakng_loader.get_data_path()).parent).encode("utf-8")
    else:
        lib = c.CDLL("libespeak-ng.so.1")
    init = lib.espeak_Initialize
    init.argtypes = [c.c_int, c.c_int, c.c_char_p, c.c_int]
    init.restype = c.c_int
    voice = lib.espeak_SetVoiceByName
    voice.argtypes = [c.c_char_p]
    voice.restype = c.c_int
    read = lib.espeak_TextToPhonemes
    read.argtypes = [c.POINTER(c.c_void_p), c.c_int, c.c_int]
    read.restype = c.c_char_p
    # Synchronous callback mode, no playback. DONT_EXIT keeps errors local.
    local_voice = "en-us" if lang == "en" else lang
    if init(2, 0, data_path, 0x8000) <= 0 or voice(local_voice.encode("ascii")) != 0:
        raise RuntimeError("The local pronunciation language is unavailable.")
    answers = []
    for token in tokens:
        data = c.create_string_buffer(token.encode("utf-8"))
        cursor = c.cast(data, c.c_void_p)
        ipa = read(c.byref(cursor), 1, 2 + (ord("|") << 8))
        if not ipa or cursor.value:
            raise ValueError("Incomplete pronunciation. Try a shorter spelling.")
        answers.append(ipa.decode("utf-8"))
    return answers


@lru_cache(maxsize=256)
def pronounce(lang, words):
    for w in words:
        for ch in w:
            if ch.isalpha() and not unicodedata.name(ch, "").startswith(
                ALPHABETS.get(lang, ("LATIN",))
            ):
                raise ValueError("Check the spelling for this language or use Sing as.")
    try:
        job = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve())],
            input=json.dumps([lang, words]).encode(),
            capture_output=True,
            timeout=8,
            check=True,
        )
        answers = json.loads(job.stdout)
        if not isinstance(answers, list) or len(answers) != len(words):
            raise ValueError("Check the local phoneme data.")
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        raise ValueError(
            "Could not read that language with local eSpeak NG. Choose English and enter a spelling in Sing as."
        ) from err
    return tuple(map_phones(v) for v in answers)


def english_number(text):
    """Say a short integer as a number, a code with leading zeros digit by digit."""
    small = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
    tens = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
    if not text.isdecimal() or len(text) > 12:
        raise ValueError("Use Sing as to spell out this number.")
    if text.startswith("0") or len(text) > 4:
        return " ".join(small[int(x)] for x in text)
    n = int(text)
    if n < 20:
        return small[n]
    for value, label in ((1000, "thousand"), (100, "hundred"), (10, "")):
        if n >= value:
            high, low = divmod(n, value)
            head = f"{small[high]} {label}" if label else tens[high]
            return head + (" " + english_number(str(low)) if low else "")
    raise ValueError("Use Sing as to spell out this number.")


def spelling(cut, lex, dictionary):
    """Return a singer-only alias or None. Never change words shared by two cuts."""
    if cut.get("pitch_only"):
        return None
    language = we.diction(cut)
    raw = unicodedata.normalize("NFC", cut.get("pronounce") or cut["new"]).replace(
        "’", "'"
    )
    tokens = we.TOKEN.findall(raw)
    if not tokens or len(tokens) > 128 or any(len(w) > 56 for w in tokens):
        raise ValueError("Enter a short word or phrase in Sing as.")
    if language == "en":
        if all(re.fullmatch(r"[a-zA-Z']+", w) for w in tokens):
            return None
        values = []
        for word in tokens:
            for chunk in re.findall(r"\d+|[^\d]+", word):
                if chunk.isdecimal():
                    values.append(english_number(chunk))
                    continue
                roman = chunk.casefold().translate(
                    str.maketrans(
                        {"ø": "o", "ł": "l", "æ": "ae", "œ": "oe", "ð": "th", "þ": "th"}
                    )
                )
                folded = "".join(
                    c
                    for c in unicodedata.normalize("NFKD", roman)
                    if not unicodedata.combining(c)
                )
                if not re.fullmatch(r"[a-z']+", folded):
                    raise ValueError(
                        "Choose this word's language in Voice and mix settings or type its sound in Sing as using English letters."
                    )
                values.append(folded)
        return " ".join(values)
    keys = []
    for seq in pronounce(language, tuple(tokens)):
        # Alphabetic keys also pass through the older note singer unmodified.
        key = "sw" + hashlib.sha256(" ".join(seq).encode()).hexdigest()[:20].translate(
            str.maketrans("0123456789abcdef", "abcdefghijklmnop")
        )
        if key in lex and list(seq) != lex[key]:
            raise ValueError("The local pronunciation conflicts with an existing word.")
        lex[key] = list(seq)
        dictionary[key] = word_phones.unstressed(seq)
        keys.append(key)
    return " ".join(keys)


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.read(65536))
    print(json.dumps(local_read(*request)))
