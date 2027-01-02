"""What staff can do with reviews, and that nobody else can."""

import frappe

from accreage_mart.api import review_moderation as api
from accreage_mart.api import reviews as reviews_api
from accreage_mart.tests.review_fixtures import BAD, BUYER_A, BUYER_B, SELLER_A, STAFF, ReviewTestCase


class TestModeration(ReviewTestCase):
	def moderate(self, doc, action, reason=None):
		return self.as_user(STAFF, api.moderate, doc.doctype, doc.name, action, reason)

	def test_staff_only(self):
		review = self.review()
		calls = (
			(api.get_moderation_counts,),
			(api.list_held,),
			(api.list_reviews,),
			(api.moderate, "Order Review", review.name, "hide", "x"),
			(api.set_conversation_locked, review.name, 1),
			(api.remove_photo, review.name, "x"),
		)
		for user in (BUYER_A, BUYER_B, SELLER_A, "Guest"):
			for fn, *args in calls:
				with self.assertRaises(frappe.PermissionError, msg=(user, fn.__name__)):
					self.as_user(user, fn, *args)

	def test_approving_held_text_publishes_it(self):
		review = self.review(comment=f"What {BAD}")
		before = self.as_user(STAFF, api.get_moderation_counts)["held"]
		row = next(r for r in self.as_user(STAFF, api.list_held)["items"] if r["name"] == review.name)
		self.assertEqual((row["from_name"], row["to_name"]), ("Test Buyers Ltd", "Test Farms"))
		self.assertEqual(row["matched_words"], [BAD])
		self.moderate(review, "approve")
		self.assertEqual(self.stats().review_count, 1)
		self.assertEqual(self.as_user(STAFF, api.get_moderation_counts)["held"], before - 1)
		self.assertEqual(
			self.events(review.order), [("review_approved", BUYER_A), ("review_received", SELLER_A)]
		)
		with self.assertRaisesRegex(frappe.ValidationError, "already changed"):
			self.moderate(review, "approve")

	def test_hiding_needs_a_reason_the_author_sees(self):
		review = self.review()
		for reason in (None, "  ", "x" * 501):
			with self.assertRaises(frappe.ValidationError):
				self.moderate(review, "hide", reason)
		self.moderate(review, "hide", "About a different order")
		mine = self.as_user(BUYER_A, reviews_api.list_my_reviews)["items"][0]
		self.assertEqual((mine["status"], mine["hidden_reason"]), ("Hidden", "About a different order"))
		self.assertEqual(reviews_api.list_listing_reviews(self.listing.name)["total"], 0)
		self.moderate(review, "restore")
		events = [event for event, _user in self.events(review.order)]
		self.assertEqual(events, ["review_received", "review_hidden", "review_restored"])

	def test_keeping_held_text_hidden(self):
		rating = self.rate(comment=f"Total {BAD}")
		self.moderate(rating, "hide", "Rude")
		self.assertEqual(self.events(rating.order), [("review_hidden", SELLER_A)])

	def test_filters(self):
		positive, hidden = self.review(), self.review()
		self.classify.return_value = ("negative", 0.9)
		negative = self.review()
		self.moderate(hidden, "hide", "Wrong order")

		def names(value):
			return {row["name"] for row in self.as_user(STAFF, api.list_reviews, value)["items"]}

		ours = {positive.name, hidden.name, negative.name}
		self.assertEqual(names("all") & ours, ours)
		self.assertEqual(names("negative") & ours, {negative.name})
		self.assertEqual(names("positive") & ours, {positive.name, hidden.name})
		self.assertEqual(names("hidden") & ours, {hidden.name})
		with self.assertRaises(frappe.ValidationError):
			names("angry")
