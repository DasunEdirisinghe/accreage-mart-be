"""The bad-word check that holds a review, private comment or reply for staff.

Words live in ``data/bad_words.txt``, one per line. The check runs while the text is being
submitted, so nothing that matches is ever public, even for a moment. It only looks at whole
words, allowing for the usual disguises (sh1t, sh*t, shiiit).
"""

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

WORDS_FILE = Path(__file__).resolve().parent.parent / "data" / "bad_words.txt"

_LOOKALIKES = {"a": "a@4", "b": "b8", "e": "e3", "i": "i1!", "l": "l1", "o": "o0", "s": "s$5", "t": "t7"}
_INSIDE_WORD = "@$!*"


@lru_cache(maxsize=1)
def bad_words() -> tuple[str, ...]:
	lines = WORDS_FILE.read_text(encoding="utf-8").splitlines()
	return tuple(_normal(line) for line in lines if line.strip() and not line.startswith("#"))


def _normal(text: str) -> str:
	return unicodedata.normalize("NFKC", text).lower().strip()


def _word_pattern(word: str) -> str:
	"""Every letter may be repeated, and swapped for a lookalike or, after the first, a star."""
	parts = []
	for position, letter in enumerate(word):
		choices = _LOOKALIKES.get(letter, letter) + ("*" if position else "")
		parts.append(f"[{re.escape(choices)}]+")
	return "".join(parts)


@lru_cache(maxsize=1)
def _pattern() -> re.Pattern:
	phrases = [r"\s+".join(_word_pattern(word) for word in entry.split()) for entry in bad_words()]
	return re.compile("|".join(sorted(phrases, key=len, reverse=True)))


def _in_word(char: str) -> bool:
	# Sinhala and Tamil vowel signs are marks (M), which \w and \b do not treat as part of a word.
	return unicodedata.category(char)[0] in "LMN" or char in _INSIDE_WORD


def find_bad_words(text: str | None) -> list[str]:
	"""The matching pieces of ``text``, as typed, without repeats."""
	text = unicodedata.normalize("NFKC", text or "")
	lowered = text.lower()
	if len(lowered) != len(text):  # a few letters change length in lower case
		text = lowered
	found = []
	position = 0
	while match := _pattern().search(lowered, position):
		start, end = match.span()
		# "great!" and "good*" end in a mark that is punctuation, not part of the word.
		before_ok = start == 0 or not _in_word(lowered[start - 1])
		after_ok = end == len(lowered) or not _in_word(lowered[end]) or _only_marks_follow(lowered, end)
		if before_ok and after_ok:
			if text[start:end] not in found:
				found.append(text[start:end])
			position = end
		else:
			position = start + 1
	return found


def _only_marks_follow(text: str, position: int) -> bool:
	while position < len(text) and text[position] in _INSIDE_WORD:
		position += 1
	return position == len(text) or not _in_word(text[position])
