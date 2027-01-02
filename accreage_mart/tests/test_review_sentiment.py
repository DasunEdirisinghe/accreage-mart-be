"""The sentiment label. The model itself is replaced: these tests need no download."""

from unittest.mock import patch

import frappe

from accreage_mart.api import orders as orders_api
from accreage_mart.api import review_moderation as staff_api
from accreage_mart.api import reviews as api
from accreage_mart.tests.review_fixtures import BAD, BUYER_A, SELLER_A, STAFF, ReviewTestCase
from accreage_mart.utils import review_sentiment


class TestSentiment(ReviewTestCase):
	def label(self, review):
		return frappe.db.get_value("Order Review", review.name, "sentiment")

	def test_low_confidence_is_neutral(self):
		for guess, confidence, expected in (
			("positive", 0.75, "positive"),
			("negative", 0.98, "negative"),
			("negative", 0.74, "neutral"),
			("positive", 0.5, "neutral"),
		):
			self.classify.return_value = (guess, confidence)
			self.assertEqual(self.label(self.review()), expected)

	def test_held_reviews_are_labelled_and_private_ratings_are_not(self):
		self.assertEqual(self.label(self.review(comment=f"All {BAD}")), "positive")
		self.classify.reset_mock()
		self.assertFalse(self.label(self.rate()))
		self.classify.assert_not_called()

	def test_a_failure_leaves_the_review_as_it_was(self):
		self.classify.side_effect = RuntimeError("Secret words")
		with patch.object(frappe, "log_error") as log:
			review = self.review(comment="Secret words")
		self.assertEqual(review.status, "Public")
		self.assertFalse(self.label(review))
		logged = [call for call in log.call_args_list if "label" in str(call)]
		self.assertTrue(logged)
		self.assertNotIn("Secret", str(logged))

	def test_only_staff_ever_get_the_label(self):
		review = self.review()
		for payload in (
			self.as_user(BUYER_A, api.list_my_reviews),
			self.as_user(BUYER_A, orders_api.get_order, review.order),
			self.as_user(SELLER_A, orders_api.get_order, review.order),
			self.as_user("Guest", api.list_listing_reviews, self.listing.name),
		):
			self.assertNotIn("sentiment", frappe.as_json(payload))
		rows = self.as_user(STAFF, staff_api.list_reviews)["items"]
		self.assertEqual(next(r for r in rows if r["name"] == review.name)["sentiment"], "positive")

	def test_the_wrong_model_file_is_refused(self):
		self.assertFalse(review_sentiment._is_expected_model(b"something else"))
