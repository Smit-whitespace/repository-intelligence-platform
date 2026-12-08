"""Notice when a streamed answer keeps repeating a sentence.

With citations requested, ``qwen3:8b`` fell into a loop in about 1 of 150
answers: the same one to three sentences, up to 2,900 words, until the token
limit. Over 806 saved answers a sentence of 30 characters or more appeared at
most twice in 802 of them and 38 to 139 times in the 4 loops, so stopping at
the fourth copy never touches a normal answer.

A list of different items can still repeat a line in every item (a
``File:`` line, a closing sentence), so copies are only counted while
nothing new is said: a sentence that has not come up before in the answer
starts the counting over. A real loop brings nothing new.
"""

from collections import Counter

from app.citations.claims import FENCE_MARK, LABELS

MAX_SENTENCE_REPEATS = 3
"""How many times the same sentence may appear; the next copy stops the answer."""

MIN_SENTENCE_LENGTH = 30
"""Shorter sentences ("Yes, it is.") repeat in normal answers and don't count."""

_FENCE = FENCE_MARK

_LABEL_CHARACTERS = frozenset("[E0123456789,-– \t")

_LONGEST_LABEL = 40

_TERMINATORS = ".!?"

# Where the scan is within the current sentence.
_TEXT = 0
"""Inside a sentence, no terminator just before."""

_ENDED = 1
"""Just after ``.``, ``!`` or ``?``, perhaps with whitespace after it."""

_LABEL = 2
"""Reading what may be a citation label such as ``[E3]`` after a terminator."""


class RepetitionGuard:
    """Notices when a streamed answer keeps repeating a sentence.

    The text is read one character at a time with a small state machine, so
    the answer is the same however it is cut into pieces and the work stays
    linear: only the unfinished sentence and the counts are kept.

    A sentence is over at a newline, or at ``.``, ``!`` or ``?`` followed by
    whitespace, even when a citation label stands between the two
    (``. [E3] ``). Whether a label follows is only known once the next
    character arrives, so a sentence is counted when the next one starts.
    """

    def __init__(self) -> None:
        self._counts: Counter[str] = Counter()

        self._seen: set[str] = set()
        """Every sentence and line of code read so far."""

        self._code_line: list[str] = []
        """The current line inside a fenced code block."""

        self._sentence: list[str] = []

        # Where the unfinished sentence starts inside the piece being read;
        # 0 once that piece is over, which is what "an earlier piece" means.
        self._start = 0

        self._state = _TEXT

        self._gap = False
        """Whitespace was seen after the terminator."""

        self._label = ""

        self._label_start = 0

        self._in_fence = False

        self._line_head = ""
        """The first three non-blank characters of the current line."""

        self._stopped = False

    def add(
        self,
        text: str,
    ) -> int | None:
        """Take the next piece of the answer.

        Returns None to go on. Once a sentence comes up for the fourth time,
        returns how many characters of ``text`` to keep: where that fourth
        copy starts, or 0 if it started in an earlier piece (what was
        already streamed cannot be taken back).
        """

        if self._stopped:
            return 0

        stop = self._scan(
            text,
        )

        self._start = 0

        self._label_start = 0

        if stop is not None:
            self._stopped = True

        return stop

    def _scan(
        self,
        text: str,
    ) -> int | None:
        for index, character in enumerate(
            text,
        ):
            if character == "\n":
                stop = self._end_of_line()

            else:
                stop = self._character(
                    character,
                    index,
                )

            if stop is not None:
                return stop

        return None

    def _end_of_line(self) -> int | None:
        stop = self._label_failed() if self._state == _LABEL else None

        if stop is None:
            stop = self._finish()

        if self._in_fence and self._line_head != _FENCE:
            self._code_line_ended()

        self._code_line = []

        if self._line_head == _FENCE:
            self._in_fence = not self._in_fence

        self._line_head = ""

        self._state = _TEXT

        self._gap = False

        return stop

    def _character(
        self,
        character: str,
        index: int,
    ) -> int | None:
        if len(self._line_head) < len(_FENCE) and not character.isspace():
            self._line_head += character

            if self._line_head == _FENCE and not self._in_fence:
                # An opening fence line is not text; drop what is read of it.
                self._reset_sentence()

        # Code repeats lines for good reasons, so none of it counts; only a
        # line not seen before matters, because it is something new.
        if self._in_fence or self._line_head == _FENCE:
            if self._in_fence:
                self._code_line.append(
                    character,
                )

            return None

        if self._state == _LABEL:
            consumed, stop = self._label_character(
                character,
            )

            if consumed or stop is not None:
                return stop

        return self._text_character(
            character,
            index,
        )

    def _label_character(
        self,
        character: str,
    ) -> tuple[bool, int | None]:
        """Read on in a possible label.

        Returns whether the character was used up, and where to cut if
        giving up on the label ended a sentence that was one copy too many.
        """

        if character == "]":
            candidate = self._label + character

            if LABELS.fullmatch(
                candidate,
            ):
                if self._gap:
                    self._sentence.append(" ")

                self._sentence.append(
                    candidate,
                )

                self._label = ""

                self._state = _ENDED

                self._gap = False

                return True, None

        elif (
            character in _LABEL_CHARACTERS
            and len(self._label) < _LONGEST_LABEL
        ):
            self._label += character

            return True, None

        return False, self._label_failed()

    def _label_failed(self) -> int | None:
        """What was read after the terminator turned out not to be a label."""

        label, self._label = self._label, ""

        self._state = _TEXT

        stop = None

        if self._gap:
            # Whitespace after the terminator: the sentence was over, and
            # the bracket starts the next one.
            stop = self._finish()

            self._sentence = [label]

            self._start = self._label_start

        else:
            self._sentence.append(
                label,
            )

        self._gap = False

        return stop

    def _text_character(
        self,
        character: str,
        index: int,
    ) -> int | None:
        if character.isspace():
            if self._state == _ENDED:
                self._gap = True

            elif self._sentence:
                self._sentence.append(
                    character,
                )

            return None

        stop = None

        if self._state == _ENDED and self._gap and character != "[":
            stop = self._finish()

            self._state = _TEXT

            self._gap = False

        if character == "[" and self._state == _ENDED:
            self._state = _LABEL

            self._label = character

            self._label_start = index

            return stop

        if not self._sentence:
            self._start = index

        self._sentence.append(
            character,
        )

        self._state = _ENDED if character in _TERMINATORS else _TEXT

        self._gap = False

        return stop

    def _reset_sentence(self) -> None:
        self._sentence = []

        self._state = _TEXT

        self._gap = False

        self._label = ""

    def _code_line_ended(self) -> None:
        """A line of fenced code is new, or it is not; it is never counted."""

        line = " ".join(
            "".join(
                self._code_line,
            ).split(),
        )

        if line and line not in self._seen:
            self._seen.add(
                line,
            )

            self._counts.clear()

    def _finish(self) -> int | None:
        """Count the sentence just ended; say where to cut if it is too many."""

        sentence = " ".join(
            "".join(
                self._sentence,
            ).split(),
        )

        start = self._start

        self._sentence = []

        if not sentence:
            return None

        if len(sentence) < MIN_SENTENCE_LENGTH:
            # Never counted. One not said before is something new, like a
            # long one; one said before changes nothing, so a loop cannot
            # hide behind a repeated "Done.".
            if sentence not in self._seen:
                self._seen.add(sentence)

                self._counts.clear()

            return None

        if sentence in self._seen:
            # A clear forgets copies, not that the sentence was said once.
            self._counts[sentence] = self._counts.get(sentence, 1) + 1

        else:
            self._seen.add(
                sentence,
            )

            self._counts.clear()

            self._counts[sentence] = 1

        if self._counts[sentence] > MAX_SENTENCE_REPEATS:
            return start

        return None
