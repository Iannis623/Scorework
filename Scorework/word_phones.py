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


def readings(word, lex):
    """All the dictionary readings of this spelling, in dictionary order."""
    word = word.lower().replace("’", "'")
    if word in lex:
        yield lex[word]
    for i in range(2, 33):
        alt = lex.get(f"{word}({i})")
        if not alt:
            break
        yield alt


def manual(value):
    """The dictionary picker stores its exact sounds, never a row number."""
    if not isinstance(value, str) or len(value) > 120 or any(c in value for c in "\r\n\0"):
        raise ValueError("Enter a short pronunciation on one line.")
    value = value.strip()
    if not value:
        return ()
    if "[" not in value and "]" not in value:
        if not any(c.isalnum() for c in value):
            raise ValueError("Enter a pronunciation in words or choose a dictionary sound.")
        return ()
    tokens = value[1:-1].upper().split()
    if (not value.startswith("[") or not value.endswith("]")
            or not any(p[-1].isdigit() for p in tokens) or not all(p in VALID for p in tokens)):
        raise ValueError("Choose a dictionary sound or type a spelling without brackets.")
    return tuple(tokens)


def syllable_cuts(seq, vowels):
    """Give each nucleus its onset, in either singer's phone alphabet."""
    cuts = [0]
    for a, b in zip(vowels, vowels[1:]):
        c = max(a + 1, b - 1)
        # Keep a legal blend together (se-cret, a-sleep, a-fraid).
        # Sequences such as the /t/ and /s/ in pizza still straddle the beat.
        if c > a + 1:
            pair = (seq[c - 1].lower(), seq[c].lower())
            if (pair[1] in ("r", "l", "w", "y")
                    and pair[0] in ("b", "p", "d", "t", "k", "g", "f", "s")) or pair == ("sh", "r"):
                c -= 1
        cuts.append(c)
    cuts.append(len(seq))
    return cuts


def describe(phones):
    """A readable cue for a dictionary choice. The singer uses the exact phones."""
    examples = {
        "L IH V": "live here", "L AY V": "live show", "L EH D": "led",
        "L IY D": "lead the way", "R IY D": "reed", "R EH D": "red",
        "T EH R": "tear apart", "T IH R": "a tear", "W IH N D": "wind blowing",
        "W AY N D": "wind up", "B EY S": "bass guitar", "B AE S": "bass fish",
        "K L OW S": "stay close", "K L OW Z": "close the door",
        "Y UW S": "no use", "Y UW Z": "use it", "B AW": "take a bow",
        "B OW": "bow and arrow", "W AW N D": "wound up", "W UW N D": "a wound",
        "L IH V Z": "she lives", "L AY V Z": "our lives",
        "P ER F IH K T": "a perfect day", "P ER F EH K T": "perfect the sound",
        "P R EH Z AH N T": "a present", "P R IY Z EH N T": "present a prize",
        "AA B JH EH K T": "an object", "AH B JH EH K T": "I object",
        "R EH K ER D": "a record", "R AH K AO R D": "record a song",
        "D EH Z ER T": "the desert", "D IH Z ER T": "desert a post",
        "R EH B AH L": "a rebel", "R IH B EH L": "to rebel",
        "M IH N AH T": "a minute", "M AY N UW T": "minute details",
    }
    key = " ".join(p.rstrip("012") for p in phones)
    if key in examples:
        return "as in “" + examples[key] + "”"
    vowels = dict(zip("AA AE AH AO AW AY EH ER EY IH IY OW OY UH UW".split(),
                      "ah a uh aw ow eye eh er ay ih ee oh oy u oo".split()))
    letters = {"DH": "th", "HH": "h", "JH": "j", "ZH": "zh"}
    cuts = syllable_cuts(phones, [i for i, p in enumerate(phones) if p[-1].isdigit()])
    syllables = []
    for a, b in zip(cuts, cuts[1:]):
        part = ""
        for phone in phones[a:b]:
            if phone[-1].isdigit():
                sound = vowels[phone[:-1]]
                part += sound.upper() if phone.endswith("1") else sound
            else:
                part += letters.get(phone, phone.lower())
        syllables.append(part)
    return " · ".join(syllables)


def display(value):
    try:
        phones = manual(value)
    except ValueError:
        return value
    return describe(phones) if phones else value


def _hint(word, left, right):
    """Choose only where adjacent words give a useful English sense cue.

    The result names a distinguishing sound, never an index into a particular
    dictionary. An unknown spelling, accent or ambiguous cue keeps its default.
    """
    verb = left in ("to", "will", "can", "could", "would", "should", "shall", "must",
                    "won't", "can't", "please", "let's", "don't", "i'll", "we'll", "you'll")
    article = left in ("a", "an", "the", "my", "our", "your", "his", "her", "their",
                       "this", "that", "each", "every")
    obj = right in ("me", "you", "her", "him", "them", "us", "it", "my", "your", "this",
                    "his", "our", "their", "these", "those", "the", "a")
    if word == "live":
        if verb or left in ("i", "we", "you", "they", "let", "rather", "never", "wanna",
                            "he'll", "she'll", "they'll", "cannot", "couldn't", "wouldn't") or (
            not article and right in ("forever", "again", "another", "without", "through", "inside")
        ):
            return "ih"
    elif word == "lives" and left in ("our", "their", "many", "these", "those", "two", "both"):
        return "ay"
    elif word == "read" and (verb or right in ("between", "aloud")):
        return "iy"
    elif word == "lead" and (verb or obj or right in ("on", "away", "singer", "guitar", "vocal", "role")
                             or left in ("i", "we", "you", "they", "take")):
        return "iy"
    elif word == "wind" and right not in ("up", "down", "back", "around", "me", "it"):
        if article or left in ("cold", "wild", "north", "south", "east", "west", "strong") or (
            right in ("blows", "blowing", "howls", "beneath", "chimes")
        ):
            return "ih"
    elif word in ("tear", "tears") and right not in ("apart", "down", "up", "me", "you", "us", "it"):
        if article or left in ("cry", "cried", "wipe", "shed", "no", "more", "silent") or (
            right in ("roll", "run", "fall", "falls", "falling", "flow", "in", "from", "dry")
        ):
            return "ih"
    elif word == "wound" and (article or left in ("open", "deep", "old") or right in ("heals", "bleeds")):
        return "uw"
    elif word == "close" and (verb or (obj and left not in ("so", "how", "too", "this", "that"))):
        return "z"
    elif word == "use" and (verb or (obj and left not in ("the", "no", "of"))):
        return "z"
    elif word == "bass" and (right in ("guitar", "line", "drum", "drop", "player", "hits", "beat")
                             or left in ("drop", "play", "heavy", "deep", "that")):
        return "ey"
    elif word == "minute" and right in ("detail", "details", "particles", "amounts", "quantities"):
        return "ay"
    elif word == "record" and (article or left in ("broken", "vinyl", "gold", "new", "old")):
        return "eh"
    elif word == "bow" and right in ("and", "tie", "string", "strings", "arrow") and article:
        return "ow"
    elif word == "dove" and right in ("in", "into", "down", "deep") and not article:
        return "ow"
    elif word in ("present", "object", "desert", "rebel") and verb:
        return {"present": "iy", "object": "ah", "desert": "ih", "rebel": "ih"}[word]
    elif word == "perfect" and not verb and (
        article or left in ("so", "too", "is", "was", "look", "looks", "seems", "feel", "feels",
                            "it's", "you're", "we're", "i'm", "almost", "just")
        or right in ("day", "night", "world", "storm", "match", "time", "love", "stranger")
    ):
        return "ih"
    elif word == "excuse" and (verb or right in ("me", "him", "her", "them", "us")):
        return "z"
    return ""


def resolve(word, lex, left="", right=""):
    """Keep the original dictionary immutable across occurrences and singers."""
    plain = word.strip("'")
    direct = lex.get(word) or lex.get(plain)
    if word.endswith("in'") and not lex.get(word):
        # A dropped g is still a sung syllable. Some spellings without the
        # apostrophe also happen to be unrelated proper names.
        original = lex.get(plain + "g")
        if original and original[-1].upper() == "NG":
            return [*original[:-1], "n" if original[-1].islower() else "N"]
    if direct and (left or right) and plain + "(2)" in lex:
        target = _hint(plain, left, right)
        if target:
            for seq in readings(plain, lex):
                if any(p.rstrip("012").lower() == target or (target == "ah" and p == "ax") for p in seq):
                    return seq
    return direct or lex.get(word.replace("'", ""))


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


def english(text, lex, *, singer=False, weak=None, left="", right=""):
    """Resolve the same spelling for the phrase singer and the guide singer.

    The phrase model expects stressed CMU names. The guide's lexicon already
    uses lower-case names without stress. Preserve any user-supplied aliases.
    """
    from lyric_rhythm import spoken

    seq = []
    weak = weak or {}
    words = re.findall("[a-z']+", spoken(text).lower().replace("’", "'"))
    for i, word in enumerate(words):
        plain = word.strip("'")
        if not plain:
            continue
        ph = weak.get(word) or resolve(word, lex, words[i - 1] if i else left,
                                       words[i + 1] if i + 1 < len(words) else right)
        seq.extend(ph or aliases(plain, lex, singer=singer))
    return seq or (["ah"] if singer else ["AH1"])


def neighbors(units, first, last):
    """Nearest sung words in the same phrase. Never look through a rest."""
    def tokens(i):
        return re.findall("[a-z']+", units[i][0].lower().replace("’", "'")) if 0 <= i < len(units) else []

    return (tokens(first - 1) or [""])[-1], (tokens(last) or [""])[0]


def edited_neighbors(units, cut, nearby):
    """Use revised adjacent words for both a one-word preview and the final mix."""
    first, last = cut["first"], cut["last"]
    left, right = neighbors(units, first, last)
    for p in nearby:
        if not p or p.get("phrase") != cut["phrase"] or p.get("pitch_only"):
            continue
        if p.get("last") == first:
            left = neighbors([(p["new"], 1)], 1, 1)[0]
        if p.get("first") == last:
            right = neighbors([(p["new"], 1)], 0, 0)[1]
    return left, right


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
