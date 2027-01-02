"""The bad-word check: whole words and their disguises, without catching farming talk."""

from frappe.tests.utils import FrappeTestCase

from accreage_mart.utils.review_text import bad_words, find_bad_words


class TestFindBadWords(FrappeTestCase):
	def test_words_and_disguises(self):
		for text, found in (
			("This is bullshit.", ["bullshit"]),
			("SHIT carrots", ["SHIT"]),
			("sh1t, sh*t and shiiiit", ["sh1t", "sh*t", "shiiiit"]),
			("What a $hit lot!", ["$hit"]),
			("son  of a\nbitch", ["son  of a\nbitch"]),
			("shit! shit!", ["shit"]),
			("මේක හුත්ත වැඩක්", ["හුත්ත"]),
		):
			self.assertEqual(find_bad_words(text), found, text)

	def test_ordinary_text_passes(self):
		for text in (
			"",
			None,
			"Good size and colour across the whole lot. About ten crates arrived late.",
			"The cock and the hens, the ass, hoes, dung, weeds and nuts were all fine",
			"Scunthorpe shiitake mushrooms, good**, great!",
			"Assorted grass and bass, 4.5 kg @ Rs. 120 each!!",
			"හොඳ කැරට්, ඉක්මනින් ලැබුණා",
			"நல்ல தரமான காய்கறிகள்",
			"**** five stars",
		):
			self.assertEqual(find_bad_words(text), [], text)

	def test_every_listed_word_is_caught(self):
		self.assertGreater(len(bad_words()), 40)
		for word in bad_words():
			self.assertTrue(find_bad_words(f"so {word}, yes"), word)
