"""Word-specific pronunciation hints for the local English singing voices.

The spelling stays in the user's lyrics and in any note linked to the word.
Only the singer sees the temporary dictionary entry. Optional eSpeak NG
reads spellings and can play a short spoken example in the editor.
Only the phonemes go to the singers. No preview audio enters a song.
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
    lib, _ = local_voice(lang)
    read = lib.espeak_TextToPhonemes
    read.argtypes = [c.POINTER(c.c_void_p), c.c_int, c.c_int]
    read.restype = c.c_char_p
    answers = []
    for token in tokens:
        data = c.create_string_buffer(token.encode("utf-8"))
        cursor = c.cast(data, c.c_void_p)
        ipa = read(c.byref(cursor), 1, 2 + (ord("|") << 8))
        if not ipa or cursor.value:
            raise ValueError("Incomplete pronunciation. Try a shorter spelling.")
        answers.append(ipa.decode("utf-8"))
    return answers


def local_voice(lang):
    """Use synchronous output in an isolated helper, never the default speaker."""
    import ctypes as c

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
    # Synchronous callback mode. DONT_EXIT keeps errors local.
    name = "en-us" if lang == "en" else lang
    rate = init(2, 0, data_path, 0x8000)
    if rate <= 0 or voice(name.encode("ascii")) != 0:
        raise RuntimeError("The local pronunciation language is unavailable.")
    return lib, rate


def preview_phones(cut, dictionary, neighbors=("", "")):
    """Resolve just this occurrence through the singer's dictionary path."""
    from collections import ChainMap

    if not isinstance(neighbors, (list, tuple)) or len(neighbors) != 2:
        raise ValueError("Choose one lyric to hear.")
    lex = ChainMap({}, dictionary)
    alias = spelling(cut, lex, {}, neighbors=neighbors)
    tokens = we.TOKEN.findall(alias or cut.get("pronounce") or cut["new"])
    if not 1 <= len(tokens) <= 8:
        raise ValueError("Choose a word or a phrase of up to eight words.")
    sounds = [word_phones.english(w, lex) for w in tokens]
    if sum(map(len, sounds)) > 68:
        raise ValueError("Try a shorter pronunciation.")
    return sounds


def example_text(sounds):
    """Map only approved English phones. Raw lyric/markup never reaches the synth."""
    vowels = dict(zip("AA AE AH AO AW AY EH ER EY IH IY OW OY UH UW".split(),
                      "A: a V O: aU aI E 3: eI I i: oU OI U u:".split()))
    labels = {"CH": "tS", "DH": "D", "HH": "h", "JH": "dZ", "NG": "N",
              "SH": "S", "TH": "T", "Y": "j", "ZH": "Z"}
    values = []
    for group in sounds:
        word = []
        for ph in group:
            if ph not in word_phones.VALID:
                raise ValueError("Could not read that sound. Choose a dictionary pronunciation.")
            if ph in word_phones.CONS:
                word.append(labels.get(ph, ph.lower()))
            elif ph in ("AH0", "ER0"):
                word.append("@" if ph == "AH0" else "3")
            else:
                word.append({"1": "'", "2": ",", "0": ""}[ph[-1]] + vowels[ph[:-1]])
        values.append("".join(word))
    return "[[" + " ".join(values) + "]]"


def spoken_example(sounds):
    """Return one bounded local speech example to Scorework's own audio player."""
    import ctypes as c

    text = example_text(sounds).encode("ascii")
    try:
        lib, rate = local_voice("en")
    except (OSError, ImportError, AttributeError, RuntimeError) as exc:
        library = "the Windows worker" if sys.platform == "win32" else "libespeak-ng1"
        raise ValueError(f"Spoken previews need {library}. You can still review the sung word.") from exc
    data = bytearray()

    @c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_int, c.c_void_p)
    def accept(samples, count, _events):
        if samples and count > 0:
            if len(data) + 2 * count > 2 * rate * 8:
                return 1
            data.extend(c.string_at(samples, count * 2))
        return 0

    lib.espeak_SetSynthCallback.argtypes = [type(accept)]
    lib.espeak_SetSynthCallback.restype = None
    lib.espeak_SetSynthCallback(accept)
    synth = lib.espeak_Synth
    synth.argtypes = [c.c_char_p, c.c_size_t, c.c_uint, c.c_int, c.c_uint, c.c_uint,
                      c.c_void_p, c.c_void_p]
    synth.restype = c.c_int
    try:
        # UTF-8, phoneme input. No SSML or output devices.
        if synth(text, len(text) + 1, 0, 1, 0, 0x101, None, None) or not data:
            raise ValueError("Could not speak that example. Try a shorter spelling.")
    finally:
        lib.espeak_Terminate()
    return data, rate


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


def _register(seq, lex, dictionary):
    # Alphabetic keys also pass through the older note singer unmodified.
    key = "sw" + hashlib.sha256(" ".join(seq).encode()).hexdigest()[:20].translate(
        str.maketrans("0123456789abcdef", "abcdefghijklmnop")
    )
    if key in lex and list(seq) != lex[key]:
        raise ValueError("The local pronunciation conflicts with an existing word.")
    lex[key] = list(seq)
    dictionary[key] = word_phones.unstressed(seq)
    return key


def spelling(cut, lex, dictionary, *, neighbors=("", "")):
    """Return a singer-only alias or None. Never change words shared by two cuts."""
    if cut.get("pitch_only"):
        return None
    language = we.diction(cut)
    manual = word_phones.manual(cut.get("pronounce", ""))
    if manual:
        if language != "en":
            raise ValueError("Choose English for a dictionary sound, or type the spelling instead.")
        return _register(manual, lex, dictionary)
    raw = unicodedata.normalize("NFC", cut.get("pronounce") or cut["new"]).replace(
        "’", "'"
    )
    tokens = we.TOKEN.findall(raw)
    if not tokens or len(tokens) > 128 or any(len(w) > 56 for w in tokens):
        raise ValueError("Enter a short word or phrase in Sing as.")
    if language == "en":
        # Normalize numbers and accented letters *before* selecting a
        # reading. One digit in a phrase mustn't disable context elsewhere.
        words = []
        dropped = set()
        for match in we.TOKEN.finditer(raw):
            word = match.group()
            for chunk in re.findall(r"\d+|[^\d]+", word):
                if chunk.isdecimal():
                    words.extend(english_number(chunk).split())
                    continue
                roman = chunk.casefold().translate(
                    str.maketrans(
                        {"ø": "o", "ł": "l", "æ": "ae", "œ": "oe", "ð": "th", "þ": "th"}
                    )
                )
                folded = "".join(
                    c for c in unicodedata.normalize("NFKD", roman)
                    if not unicodedata.combining(c)
                )
                if not re.fullmatch(r"[a-z']+", folded):
                    raise ValueError(
                        "Choose this word's language in Voice and mix settings or type its sound in Sing as using English letters."
                    )
                words.append(folded)
            if words[-1].endswith("in") and raw[match.end():match.end() + 1] == "'":
                dropped.add(len(words) - 1)
        if len(words) > 128:
            raise ValueError("Spell out a shorter phrase in Sing as.")
        # The guide can sing just one word, losing the context that makes
        # 'live' or 'lead' unambiguous. Bind the chosen sounds locally.
        result = words.copy()
        before, after = neighbors if not cut.get("pronounce") else ("", "")
        for i, plain in enumerate(words):
            word = plain + "'" if i in dropped else plain
            seq = word_phones.resolve(
                word, lex, words[i - 1] if i else before,
                words[i + 1] if i + 1 < len(words) else after,
            )
            if seq and seq != lex.get(plain):
                result[i] = _register(seq, lex, dictionary)
        return " ".join(result) if result != [w.lower() for w in tokens] else None
    return " ".join(_register(seq, lex, dictionary) for seq in pronounce(language, tuple(tokens)))


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.read(65536))
    print(json.dumps(local_read(*request)))
