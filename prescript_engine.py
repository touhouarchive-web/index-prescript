"""
prescript_engine.py
===================
Zero-cost, fully offline Procedural Prescript Engine.

Every Prescript is assembled from four slot pools:

    TRIGGER     "upon seeing the color blue"
    DIRECTIVE   "pour a glass of water and leave it untouched"
    CONSTRAINT  "while keeping your left hand in your pocket"
    CLOSER      "The Will of the City is absolute."

Rules of the grammar
--------------------
* Triggers are lowercase adverbial clauses that read correctly both at the
  start of a sentence ("Upon seeing the color blue, ...") and trailing a
  directive ("... upon seeing the color blue").
* Directives are bare, positive imperative verb phrases ("walk slowly to ...").
* Constraints are trailing clauses that begin with their own connector word.
* Dynamic variables such as {m}, {nth}, {color} are resolved with
  ``secrets.SystemRandom`` every time a template is used.

Anti-repetition
---------------
Each pool entry has a stable ID (T01, D17, C09, K03 ...). ``generate_prescript``
receives the IDs a user has seen recently and rerolls any slot whose ID is in
that set (falling back to the full pool only if every entry has been seen).
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

# --------------------------------------------------------------------------- #
# RNG
# --------------------------------------------------------------------------- #

_RNG = secrets.SystemRandom()

IRL = "irl"
DIGITAL = "digital"
MIXED = "mixed"

# Pool tags: I = IRL / physical, D = Discord / digital, B = both.
_TAG_MODES = {
    "I": frozenset({IRL}),
    "D": frozenset({DIGITAL}),
    "B": frozenset({IRL, DIGITAL}),
}


@dataclass(frozen=True)
class Component:
    cid: str
    text: str
    modes: frozenset


def _build(prefix: str, entries: Sequence[Tuple[str, str]]) -> List[Component]:
    return [
        Component(f"{prefix}{i:02d}", text, _TAG_MODES[tag])
        for i, (tag, text) in enumerate(entries, start=1)
    ]


# --------------------------------------------------------------------------- #
# VARIABLE POOLS
# --------------------------------------------------------------------------- #

COLORS = [
    "blue", "red", "white", "black", "green", "yellow", "gray", "violet",
    "orange", "silver", "gold", "crimson", "amber", "teal", "pale pink",
]

WORDS = [
    "pendulum", "lantern", "ash", "thread", "wing", "needle", "ember", "tide",
    "cipher", "hollow", "marrow", "vessel", "brine", "cinder", "moth",
    "hourglass", "orchid", "static", "antler", "pavilion", "threshold",
    "ledger", "velvet", "thimble", "carillon", "meridian", "umbra", "spindle",
    "lacuna", "vigil", "sparrow", "loom",
]

OBJECTS = [
    "an unlit candle", "a single coin", "a folded umbrella", "a paper crane",
    "a brass key", "a smooth pebble", "a white feather", "a cup of cold tea",
    "a closed book", "a spool of thread", "a small mirror", "a pair of gloves",
    "an empty envelope", "a blue pen", "a dried flower", "a broken watch",
    "a glass marble", "a sealed letter", "an old photograph", "a silver spoon",
]

LETTERS = ["E", "A", "O", "T", "S", "N", "R", "I"]


def ordinal(n: int) -> str:
    if n == 2:
        return "2nd"
    if n == 3:
        return "3rd"
    return f"{n}th"


def _resolve_var(name: str, rng: secrets.SystemRandom) -> str:
    if name == "m":
        return str(rng.randint(2, 59))  # minutes
    if name in ("n", "n2"):
        return str(rng.randint(2, 9))  # counts
    if name == "nth":
        return ordinal(rng.randint(2, 9))  # 2nd - 9th
    if name == "hours":  # "hour" / "2 hours" ... for "the next {hours}"
        h = rng.randint(1, 4)
        return "hour" if h == 1 else f"{h} hours"
    if name == "h2":
        return str(rng.randint(2, 4))
    if name == "sec":
        return str(rng.randint(10, 59))
    if name == "big":
        return str(rng.choice([20, 30, 40, 50, 60, 70, 80, 90]))
    if name == "color":
        return rng.choice(COLORS)
    if name == "word":
        return rng.choice(WORDS)
    if name == "object":
        return rng.choice(OBJECTS)
    if name == "letter":
        return rng.choice(LETTERS)
    raise KeyError(f"Unknown template variable: {name}")


_VAR_RE = re.compile(r"\{(\w+)\}")


def _fill(template: str, rng: secrets.SystemRandom) -> str:
    """Resolve {variables}. The same variable repeats the same value in one template."""
    cache: Dict[str, str] = {}

    def repl(match: "re.Match[str]") -> str:
        key = match.group(1)
        if key not in cache:
            cache[key] = _resolve_var(key, rng)
        return cache[key]

    return _VAR_RE.sub(repl, template)


# --------------------------------------------------------------------------- #
# SLOT POOLS
# --------------------------------------------------------------------------- #

_TRIGGERS: List[Tuple[str, str]] = [
    # --- both ---------------------------------------------------------------
    ("B", "in {m} minutes"),
    ("B", "within the next {m} minutes"),
    ("B", "before the current hour ends"),
    ("B", "at exactly {m} minutes past the next hour"),
    ("B", "the moment the clock shows a repeated digit"),
    ("B", "once {h2} hours have passed"),
    ("B", "at the stroke of the next hour"),
    ("B", "the next time you hear your own name"),
    ("B", "when the next song you hear ends"),
    ("B", "after you have taken {n} breaths"),
    ("B", "immediately"),
    ("B", "when you finish reading this directive"),
    ("B", "at the next minute that ends in {n}"),
    ("B", "as soon as your next conversation ends"),
    # --- IRL / physical -----------------------------------------------------
    ("I", "upon seeing the color {color}"),
    ("I", "when you hear a door close"),
    ("I", "the {nth} time a bell, siren, or alarm sounds"),
    ("I", "as soon as you step through the next doorway"),
    ("I", "when the next stranger passes you"),
    ("I", "on the {nth} step of the nearest staircase"),
    ("I", "when the sky changes color"),
    ("I", "after the {nth} footstep you hear behind you"),
    ("I", "the next time you blink twice in a row"),
    ("I", "when your shadow touches a wall"),
    ("I", "before you finish your next drink"),
    ("I", "when the light flickers"),
    ("I", "at the {nth} chime of any clock"),
    ("I", "when something falls to the ground nearby"),
    ("I", "at the first sign of dusk or dawn"),
    ("I", "when the next person you see is wearing {color}"),
    ("I", "the next time a stranger meets your eyes"),
    # --- Discord / digital --------------------------------------------------
    ("D", "upon receiving the {nth} notification from now"),
    ("D", "when the {nth} message appears in this conversation"),
    ("D", "the next time your screen dims"),
    ("D", "before you scroll past {n} more messages"),
    ("D", "as soon as someone reacts to a message"),
    ("D", "the next time you see a notification badge"),
    ("D", "when your battery percentage next ends in {n}"),
    ("D", "the moment you open an app you have not used today"),
    ("D", "when the next person starts typing"),
    ("D", "after the {nth} time you unlock your device"),
    ("D", "before anyone else sends a message here"),
    ("D", "the next time a red notification dot appears"),
    ("D", "as soon as your device vibrates"),
    ("D", "when this conversation next goes quiet"),
]

_DIRECTIVES: List[Tuple[str, str]] = [
    # --- IRL / physical -----------------------------------------------------
    ("I", "walk slowly to the nearest window and stand there for {sec} seconds"),
    ("I", "pour a glass of water and leave it untouched"),
    ("I", "count every {color} object within sight"),
    ("I", "walk {n} paces in a straight line, then turn and walk {n} paces back"),
    ("I", "place {object} on the highest surface you can reach"),
    ("I", "face the nearest wall and wait in silence for {sec} seconds"),
    ("I", "write the word '{word}' on a scrap of paper and fold it {n} times"),
    ("I", "turn off every light you are not using"),
    ("I", "walk slowly toward the nearest exit"),
    ("I", "knock {n} times on the nearest wooden surface"),
    ("I", "bow once to the first reflective surface you see"),
    ("I", "hum a single unbroken note for as long as your breath allows"),
    ("I", "stand perfectly still until you can hear your own heartbeat"),
    ("I", "leave one door slightly open"),
    ("I", "step over every crack in the ground you encounter"),
    ("I", "place a single coin on a windowsill and leave it there"),
    ("I", "take the longest route to your next destination"),
    ("I", "recite the alphabet backward under your breath"),
    ("I", "fold a sheet of paper into a bird and set it somewhere high"),
    ("I", "watch the nearest clock until one full minute has passed"),
    ("I", "give the nearest plant a single sip of water"),
    ("I", "draw a small circle on the back of your hand"),
    ("I", "whisper the word '{word}' to the nearest houseplant, pet, or empty chair"),
    ("I", "wear something {color} for the rest of the day"),
    ("I", "carry {object} with you until sundown"),
    ("I", "arrange {n} small objects in a perfectly straight line"),
    ("I", "clap once in an empty room"),
    ("I", "take {n} slow steps in a direction you rarely walk"),
    ("I", "photograph the nearest shadow"),
    ("I", "memorize the pattern of the nearest floor or ceiling tiles"),
    ("I", "wash your hands as though preparing for a ceremony"),
    ("I", "listen for the {nth} loudest sound around you and ignore all the others"),
    ("I", "eat something {color}"),
    ("I", "drink a glass of water in exactly {n} sips"),
    ("I", "offer your seat, or your place in line, to the next person who looks as though they need it"),
    ("I", "rearrange {n} items on the nearest table until they are perfectly symmetrical"),
    ("I", "look up at the ceiling or the sky for {sec} seconds"),
    ("I", "leave a coin, a button, or a pebble where a stranger will find it"),
    ("I", "stack {n} objects into a tower and leave it standing"),
    ("I", "retrace your last {n} steps exactly"),
    ("I", "turn toward the nearest source of light and hold still for {sec} seconds"),
    ("I", "straighten the nearest crooked picture, book, or chair"),
    ("I", "write today's date on your palm in the smallest handwriting you can manage"),
    ("I", "bring {object} to the nearest window and set it facing outward"),
    ("I", "find the oldest object within reach and hold it for {sec} seconds"),
    ("I", "breathe in for {n} seconds, then breathe out for {n} seconds"),
    # --- Discord / digital --------------------------------------------------
    ("D", "send a single period in the current chat"),
    ("D", "refrain from using the letter '{letter}' in every message you send"),
    ("D", "send a message consisting only of the word '{word}'"),
    ("D", "react to the next message you see with an emoji you have never used before"),
    ("D", "set your status to the single word '{word}'"),
    ("D", "rename a file on your device to '{word}'"),
    ("D", "type a message to no one, then delete it unsent"),
    ("D", "send a message of exactly {n} words"),
    ("D", "send a sentence in which every word begins with the letter '{letter}'"),
    ("D", "reply to the oldest unread message you have"),
    ("D", "mute one notification you have been ignoring"),
    ("D", "take a screenshot of whatever is on your screen and never open it again"),
    ("D", "set a timer for {m} minutes and watch it count down"),
    ("D", "send your next message with every word reversed"),
    ("D", "use only lowercase letters in every message you send"),
    ("D", "scroll to the oldest message you can find and read it aloud"),
    ("D", "send a single {color} emoji"),
    ("D", "end every message you send with an ellipsis"),
    ("D", "refrain from sending any message that contains a question mark"),
    ("D", "change your wallpaper to a solid {color} image"),
    ("D", "type '{word}' into a search bar, then erase it without searching"),
    ("D", "send the number {n} in the current chat with no explanation"),
    ("D", "pin a message you consider meaningless"),
    ("D", "leave a reaction on a message that is more than a week old"),
    ("D", "play the last song you listened to at half volume"),
    ("D", "answer the next question you are asked with a single word"),
    ("D", "silence your device for {m} minutes"),
    ("D", "stare at your lock screen for {sec} seconds without touching your device"),
    ("D", "write a single sentence about {object} and send it in the current chat"),
    # --- both ---------------------------------------------------------------
    ("B", "say nothing that is not true"),
    ("B", "answer every question you are asked with a question"),
    ("B", "speak only in whispers"),
    ("B", "memorize the word '{word}' and repeat it once an hour"),
    ("B", "stop what you are doing and take {n} slow breaths"),
    ("B", "find something {color} and look at it for {sec} seconds"),
    ("B", "refer to yourself only in the third person"),
    ("B", "write a single sentence about {object}"),
    ("B", "tell the next person you speak with one true thing about {object}"),
    ("B", "count backward from {big} in your head and begin again if you lose your place"),
]

_CONSTRAINTS: List[Tuple[str, str]] = [
    # --- both ---------------------------------------------------------------
    ("B", "and you must not speak for the next {hours}"),
    ("B", "until someone else speaks first"),
    ("B", "without making a sound louder than a whisper"),
    ("B", "while humming a tune of your own invention"),
    ("B", "and do not tell anyone you were instructed to"),
    ("B", "and do not explain yourself if questioned"),
    ("B", "without using the word 'yes'"),
    ("B", "without using the word 'no'"),
    ("B", "until {m} minutes have passed"),
    ("B", "while smiling as little as possible"),
    ("B", "while whispering the number {n} between each action"),
    ("B", "and keep it secret until sundown"),
    ("B", "while thinking of nothing but the color {color}"),
    ("B", "without touching your face"),
    ("B", "until you hear someone else laugh"),
    ("B", "until the {nth} interruption"),
    ("B", "and tell no one until the next sunrise"),
    ("B", "and do not check the time until it is done"),
    ("B", "using only your non-dominant hand"),
    ("B", "while treating every sound as an instruction"),
    # --- IRL / physical -----------------------------------------------------
    ("I", "while keeping your left hand in your pocket"),
    ("I", "while counting each step under your breath"),
    ("I", "while avoiding anything {color}"),
    ("I", "until the {nth} person you see has passed"),
    ("I", "while pausing at every doorway you pass"),
    ("I", "while leaving every door you pass exactly as you found it"),
    ("I", "and do not look behind you until it is done"),
    ("I", "while pretending the ground is made of glass"),
    ("I", "without looking at the sky"),
    ("I", "while keeping to the left of every path"),
    ("I", "and do not let your shadow fall on anyone else"),
    # --- Discord / digital --------------------------------------------------
    ("D", "while sending nothing else for the next {m} minutes"),
    ("D", "without using any emoji"),
    ("D", "without editing or deleting anything afterward"),
    ("D", "while typing with only one finger"),
    ("D", "and do not open any other app until it is done"),
    ("D", "without looking at the keyboard"),
    ("D", "and do not reply to anyone for the next {m} minutes"),
    ("D", "while keeping your notification sounds off"),
    ("D", "and do not reread anything you send once it is sent"),
    ("D", "using only words of one syllable"),
    ("D", "while using no punctuation but periods"),
]

_CLOSERS: List[Tuple[str, str]] = [
    ("B", "You will know when this condition ends."),
    ("B", "Do not ask why the pendulum swings."),
    ("B", "The Will of the City is absolute."),
    ("B", "The Index does not repeat itself."),
    ("B", "Those who hesitate are not forgotten, only noted."),
    ("B", "The Prescript has already been written."),
    ("B", "What is read cannot be unread."),
    ("B", "Fulfillment is not a reward. It is a rhythm."),
    ("B", "The Loom does not wait for the unready."),
    ("B", "A city of wings has no patience for the slow."),
    ("B", "Whoever carries this will be the one who is carried."),
    ("B", "This was decided long before you were read."),
    ("B", "There are no coincidences, only thread."),
    ("B", "Obey, and the next one will be gentler."),
    ("B", "Even a Proxy does not question the Index."),
    ("B", "The pointing hand does not lie."),
    ("B", "Wings burn brightest at the end."),
    ("B", "Whatever follows is the concern of the City, not you."),
    ("B", "Every Prescript is a small mercy."),
    ("B", "Silence is also an answer."),
    ("B", "The Index will remember either way."),
    ("B", "You were not chosen. You were simply nearest."),
    ("B", "Carry it out, and do not look for meaning."),
    ("B", "The flower blooms for those who comply."),
    ("B", "Do not mistake this for a request."),
    ("B", "The ink is dry. The hour is set."),
]

TRIGGERS = _build("T", _TRIGGERS)
DIRECTIVES = _build("D", _DIRECTIVES)
CONSTRAINTS = _build("C", _CONSTRAINTS)
CLOSERS = _build("K", _CLOSERS)

# --------------------------------------------------------------------------- #
# SENTENCE STRUCTURES
# --------------------------------------------------------------------------- #
# Keys:  T trigger  Tc Capitalized trigger  D directive  Dc Capitalized directive
#        C constraint (joiner included)  K closer (leading space included)
#        N target name

STRUCTURES = [
    "{Tc}, {D}{C}.{K}",
    "{Tc}, {D}{C}.{K}",
    "{Dc} {T}{C}.{K}",
    "{Dc} {T}{C}.{K}",
    "{Tc}: {D}{C}.{K}",
    "By order of the Index, {D} {T}{C}.{K}",
    "It is prescribed that you {D} {T}{C}.{K}",
    "{Tc}, you will {D}{C}.{K}",
]

TARGETED_STRUCTURES = [
    "{N}, {T}, {D}{C}.{K}",
    "{N}: {Dc} {T}{C}.{K}",
    "{Tc}, {N}, {D}{C}.{K}",
    "{N}, you are prescribed the following: {D} {T}{C}.{K}",
]

MAX_CHARS = 190  # keeps the card readable in 3-5 lines
MIN_CHARS = 90  # shorter texts get a closer so the card never looks empty
P_CONSTRAINT = 0.65
P_CLOSER = 0.50


# --------------------------------------------------------------------------- #
# PUBLIC API
# --------------------------------------------------------------------------- #

@dataclass
class GeneratedPrescript:
    text: str
    component_ids: List[str]
    mode: str  # effective mode used for the directive: "irl" or "digital"


def sanitize_name(name: Optional[str]) -> str:
    """Keep only characters a monospace card font can render safely."""
    if not name:
        return "Citizen"
    cleaned = re.sub(r"[^A-Za-z0-9 _.'\-\u00C0-\u017F]", "", name).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)[:20].strip()
    return cleaned or "Citizen"


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def _pick(pool: Sequence[Component], recent: Set[str], rng: secrets.SystemRandom) -> Component:
    fresh = [c for c in pool if c.cid not in recent]
    return rng.choice(fresh or list(pool))


def _pool_for(pool: Sequence[Component], mode: Optional[str]) -> List[Component]:
    if mode is None:
        return list(pool)
    return [c for c in pool if mode in c.modes]


def _compose(structure: str, trig: str, direc: str, cons: str, close: str, name: str) -> str:
    # Constraints follow a comma when the trigger trails the directive, or when
    # they open with "and" (keeps "... and ... and ..." chains readable).
    trailing = "{T}{C}" in structure
    joiner = ", " if cons and (trailing or cons.startswith("and ")) else " "
    text = structure.format(
        T=trig,
        Tc=_cap(trig),
        D=direc,
        Dc=_cap(direc),
        C=f"{joiner}{cons}" if cons else "",
        K=f" {close}" if close else "",
        N=name,
    )
    text = re.sub(r"\s+", " ", text).strip()
    return text.replace(" ,", ",").replace("..", ".")


def _build_once(
    mode: str,
    recent: Set[str],
    name: Optional[str],
    rng: secrets.SystemRandom,
) -> GeneratedPrescript:
    eff_mode = rng.choice([IRL, DIGITAL]) if mode == MIXED else mode

    # Triggers: strictly mode-matched, except Mixed which may cross over freely.
    trigger = _pick(_pool_for(TRIGGERS, None if mode == MIXED else eff_mode), recent, rng)
    directive = _pick(_pool_for(DIRECTIVES, eff_mode), recent, rng)
    constraint = _pick(_pool_for(CONSTRAINTS, eff_mode), recent, rng)
    closer = _pick(CLOSERS, recent, rng)

    use_constraint = rng.random() < P_CONSTRAINT
    use_closer = rng.random() < P_CLOSER

    structure = rng.choice(TARGETED_STRUCTURES if name else STRUCTURES)

    trig_t = _fill(trigger.text, rng)
    dir_t = _fill(directive.text, rng)
    con_t = _fill(constraint.text, rng)
    clo_t = closer.text

    # Avoid doubled connectors ("... until X ... until Y").
    base_text = f"{dir_t} {trig_t}".lower()
    for connector in ("until", "while", "without", "using"):
        if re.search(rf"\b{connector}\b", con_t.lower()) and re.search(rf"\b{connector}\b", base_text):
            use_constraint = False
            break

    def render(with_con: bool, with_clo: bool) -> str:
        return _compose(
            structure, trig_t, dir_t, con_t if with_con else "", clo_t if with_clo else "", name or ""
        )

    text = render(use_constraint, use_closer)
    # Trim to fit the card: drop the closer first, then the constraint.
    if len(text) > MAX_CHARS:
        use_closer = False
        text = render(use_constraint, use_closer)
    if len(text) > MAX_CHARS:
        use_constraint = False
        text = render(use_constraint, use_closer)
    # Pad very short results with a closer, if it still fits.
    if len(text) < MIN_CHARS and not use_closer:
        padded = render(use_constraint, True)
        if len(padded) <= MAX_CHARS:
            use_closer, text = True, padded

    ids = [trigger.cid, directive.cid]
    if use_constraint:
        ids.append(constraint.cid)
    if use_closer:
        ids.append(closer.cid)
    return GeneratedPrescript(text=text, component_ids=ids, mode=eff_mode)


def generate_prescript(
    mode: str = MIXED,
    recent_ids: Optional[Iterable[str]] = None,
    target_name: Optional[str] = None,
    rng: Optional[secrets.SystemRandom] = None,
) -> GeneratedPrescript:
    """
    Generate one Prescript.

    mode        "irl", "digital" or "mixed" (case-insensitive)
    recent_ids  component IDs this user saw recently; they are rerolled away
    target_name optional display name -> produces a vocative, tailored Prescript
    """
    rng = rng or _RNG
    mode = (mode or MIXED).lower()
    if mode not in (IRL, DIGITAL, MIXED):
        mode = MIXED
    recent: Set[str] = set(recent_ids or ())
    name = sanitize_name(target_name) if target_name is not None else None

    best: Optional[GeneratedPrescript] = None
    for _ in range(30):
        candidate = _build_once(mode, recent, name, rng)
        if len(candidate.text) <= MAX_CHARS:
            return candidate
        if best is None or len(candidate.text) < len(best.text):
            best = candidate
    assert best is not None
    return best


def estimate_unique_prescripts() -> int:
    """Rough lower bound of distinct outputs (templates x variable rolls ignored)."""
    return len(TRIGGERS) * len(DIRECTIVES) * (len(CONSTRAINTS) + 1) * (len(CLOSERS) + 1) * len(STRUCTURES)


def pool_report() -> Dict[str, int]:
    return {
        "triggers": len(TRIGGERS),
        "directives": len(DIRECTIVES),
        "constraints": len(CONSTRAINTS),
        "closers": len(CLOSERS),
        "total_entries": len(TRIGGERS) + len(DIRECTIVES) + len(CONSTRAINTS) + len(CLOSERS),
    }


if __name__ == "__main__":  # quick manual smoke test:  python prescript_engine.py
    print(pool_report())
    for m in (IRL, DIGITAL, MIXED):
        print(f"\n[{m}]")
        for _ in range(4):
            print(" -", generate_prescript(m).text)
    print("\n[targeted]")
    print(" -", generate_prescript(MIXED, target_name="Aria").text)
