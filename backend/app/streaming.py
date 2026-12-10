"""Streaming transcription state: LocalAgreement-2 over a rolling audio window.

Instead of waiting for a pause, the server keeps a window of the most recent
audio and re-transcribes it whenever ~1 s of new speech arrived. Two consecutive
hypotheses cover the same window, so the words they agree on (their longest
common prefix) are stable: those got **committed**, and whatever comes after them
is the **partial** tail the user sees dimmed, which may still change. A line ends
at a real sentence end (``. ? !``), at a pause, or at the window cap.

The window is trimmed back to the end of the last committed word, so each pass
only ever transcribes the not-yet-final audio plus the current uncovered tail,
and a window can never grow past ``max_window_s`` (it is force-committed there).

Everything here is pure: no audio, no Whisper, no event loop. Timestamps arrive
relative to the audio window that was transcribed and leave as absolute seconds
since the session started.

LocalAgreement only decides what the *live* partial shows and when a line is
closed. What gets committed for good is a second, whole-line pass in the session
(S2); this module also owns the pure part of that decision -- which text wins and
which text is garbage (``pick_text``).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

PUNCTUATION = ".?!"  # a line ends at a real sentence end (not at , ; : …)
PROMPT_WORDS = 30  # committed words kept as ``initial_prompt`` context
MAX_LINE_WORDS = 30  # safety cut for a line that never punctuates
SINGLE_LETTER_RUN = 3  # "A -S -P -L": whisper's spelling-out garbage
ALL_CAPS_MIN_LETTERS = 4  # shorter shouts ("SÍ.") are real language
_EDGES = ".,;:!?¿¡…\"'()[]{}*_/\\-–—"
LOOP_RUN = 4  # the same word this many times in a row is a whisper loop
LOOP_PAIRS = 4  # so is the same 2-word sequence this often
LOOP_TRIPLES = 3  # ... and the same 3-word sequence this often


@dataclass
class Word:
    text: str
    start: float  # seconds from the start of the audio passed in
    end: float

    @property
    def key(self) -> str:
        """Comparison form: agreement must not break on case, spaces or punctuation.

        Whisper repunctuates the same words from window to window ("Americans,"
        then "Americans!"); comparing the bare word keeps those commits on time.
        """
        bare = self.text.strip().strip(_EDGES)
        return (bare or self.text.strip()).casefold()


@dataclass
class Update:
    committed: list[Word] = field(default_factory=list)
    partial: str = ""


@dataclass
class Line:
    """A finished line of transcript: the unit that gets translated."""

    id: int
    text: str
    lang: str | None  # None = unknown, the client renders it as "auto"
    start: float
    end: float


def _common_prefix(previous: list[Word], current: list[Word]) -> int:
    length = 0
    for before, now in zip(previous, current):
        if before.key != now.key:
            break
        length += 1
    return length


class LocalAgreement:
    def __init__(self, *, max_window_s: float = 15.0) -> None:
        self.max_window_s = max_window_s
        self.window_start = 0.0  # absolute time of the first buffered sample
        self.audio_end = 0.0  # absolute time of the last sample fed
        self.language: str | None = None  # detected once, stable until a flush
        self._prev: list[Word] = []  # uncommitted tail of the last hypothesis
        self._recent: deque[str] = deque(maxlen=PROMPT_WORDS)

    # -- buffer bookkeeping ----------------------------------------------

    def add_audio(self, seconds: float) -> None:
        self.audio_end += seconds

    def window_s(self) -> float:
        return max(0.0, self.audio_end - self.window_start)

    def should_force(self) -> bool:
        """The window hit its cap: commit everything so it can start over."""
        return self.window_s() >= self.max_window_s

    def prompt(self) -> str:
        """Committed text, used as ``initial_prompt`` so the context survives a trim."""
        return " ".join(self._recent)[-240:]

    # -- hypotheses -------------------------------------------------------

    def update(self, words: list[Word], *, force: bool = False, language: str | None = None) -> Update:
        """Feed one hypothesis for ``[window_start, audio_end]``; commit what is stable.

        ``force`` commits the whole hypothesis instead of the agreed prefix (used
        at silences, pauses, stops and when the window hits its cap).
        """
        if language and not self.language:
            self.language = language
        base = self.window_start
        current = [Word(text=w.text.strip(), start=base + w.start, end=base + w.end) for w in words if w.text.strip()]
        if not current:
            # No information (silence or a failed pass): keep the tail for the flush.
            return Update(committed=[], partial=self.partial_text())
        if force:
            committed, tail = current, []
        else:
            agreed = _common_prefix(self._prev, current)
            committed, tail = current[:agreed], current[agreed:]
        self._prev = tail
        self._advance(committed)
        return Update(committed=committed, partial=" ".join(w.text for w in tail))

    def flush(self) -> list[Word]:
        """Commit whatever the last hypothesis left uncommitted (pause / stop / silence)."""
        committed, self._prev = self._prev, []
        self._advance(committed)
        self.language = None  # the next utterance detects its language again
        return committed

    def partial_text(self) -> str:
        return " ".join(w.text for w in self._prev)

    @property
    def pending(self) -> list[Word]:
        """Hypothesis tail that is not committed yet: the next line's first words."""
        return list(self._prev)

    # -- internals --------------------------------------------------------

    def _advance(self, committed: list[Word]) -> None:
        if not committed:
            return
        self.window_start = max(self.window_start, min(committed[-1].end, self.audio_end))
        self._recent.extend(w.text for w in committed)


class LineBuilder:
    """Groups committed words into lines that end at punctuation (or at a cap)."""

    def __init__(self, *, max_words: int = MAX_LINE_WORDS) -> None:
        self.max_words = max_words
        self._next_id = 1
        self._words: list[Word] = []

    @property
    def id(self) -> int:
        """Id of the line being built (the id the partial messages carry)."""
        return self._next_id

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self._words)

    @property
    def start(self) -> float:
        return self._words[0].start if self._words else 0.0

    @property
    def end(self) -> float:
        return self._words[-1].end if self._words else 0.0

    def add(self, words: list[Word], *, lang: str | None = None) -> list[Line]:
        """Append committed words; return every line that just became complete."""
        done: list[Line] = []
        for word in words:
            self._words.append(word)
            if _ends_line(word.text) or len(self._words) >= self.max_words:
                done.append(self._take(lang))
        return done

    def take(self, *, lang: str | None = None) -> Line | None:
        """Close the open line even without punctuation (silence / pause / stop)."""
        return self._take(lang) if self._words else None

    def reset(self) -> None:
        """Drop the open line, keep ids monotonic so the UI never reuses a row."""
        self._words = []

    def _take(self, lang: str | None) -> Line:
        line = Line(id=self._next_id, text=self.text, lang=lang, start=self.start, end=self.end)
        self._next_id += 1
        self._words = []
        return line


def _ends_line(text: str) -> bool:
    stripped = text.rstrip()
    return bool(stripped) and stripped[-1] in PUNCTUATION


# -- garbage detection (S4) ---------------------------------------------------
# The first pass transcribes short windows, so it sometimes spells out a word
# letter by letter ("A -S -P -L -A -T -Y") or shouts a whole line the final pass
# never heard. Both are invisible to a word-level agreement, so they are caught
# here: at the line, before anything is committed or translated.

_TRIM = "-–—.,;:!?¿¡()[]{}…'\"`*_/\\"


def is_single_letter_run(text: str) -> bool:
    """A contiguous run of one-letter tokens: whisper spelling a word out."""
    run = 0
    for token in text.split():
        core = token.strip(_TRIM)
        if len(core) == 1 and core.isalpha():
            run += 1
            if run >= SINGLE_LETTER_RUN:
                return True
        else:
            run = 0
    return False


def is_all_caps(text: str) -> bool:
    """A line with no lowercase letter at all (too short to tell is not enough)."""
    letters = [char for char in text if char.isalpha()]
    return len(letters) >= ALL_CAPS_MIN_LETTERS and all(char.isupper() for char in letters)


def is_loop(text: str) -> bool:
    """Whisper's repetition loop: the same phrase over and over in one line."""
    tokens = [token.strip(_EDGES).casefold() for token in text.split()]
    tokens = [token for token in tokens if token]
    run = 1
    for before, now in zip(tokens, tokens[1:]):
        run = run + 1 if before == now else 1
        if run >= LOOP_RUN:
            return True
    for size, limit in ((2, LOOP_PAIRS), (3, LOOP_TRIPLES)):
        seen: dict[tuple[str, ...], int] = {}
        for start in range(len(tokens) - size + 1):
            gram = tuple(tokens[start : start + size])
            seen[gram] = seen.get(gram, 0) + 1
            if seen[gram] >= limit:
                return True
    return False


def pick_text(*, final: str | None, first: str) -> str:
    """Second pass wins (S2/S3); the first pass is the fallback, minus garbage (S4).

    An empty string means "do not commit this line": the final pass could not
    confirm anything and what the first pass produced is not words.
    """
    final_text = (final or "").strip()
    if final_text and not is_single_letter_run(final_text) and not is_loop(final_text):
        return final_text
    first_text = (first or "").strip()
    if not first_text or is_single_letter_run(first_text) or is_loop(first_text):
        return ""
    if is_all_caps(first_text):
        return ""  # a shouted line the final pass did not confirm
    return first_text


def synth_words(text: str, duration_s: float) -> list[Word]:
    """Estimate word timings for providers that only return plain text.

    Local agreement works on the words themselves, so a provider without word
    timestamps still streams; only the trimming gets approximate.
    """
    parts = [part for part in text.split() if part]
    if not parts:
        return []
    weights = [len(part) + 1 for part in parts]
    total = float(sum(weights))
    words: list[Word] = []
    at = 0.0
    for part, weight in zip(parts, weights):
        span = duration_s * weight / total
        words.append(Word(text=part, start=at, end=at + span))
        at += span
    return words
