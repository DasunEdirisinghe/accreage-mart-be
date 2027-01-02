"""The public conversation between a review's buyer and seller."""

import frappe

from accreage_mart.api import review_moderation as staff_api
from accreage_mart.api import reviews as api
from accreage_mart.tests.order_fixtures import delivery_channels, order_notifications
from accreage_mart.tests.review_fixtures import (
	BAD,
	BUYER_A,
	BUYER_B,
	SELLER_A,
	SELLER_B,
	STAFF,
	ReviewTestCase,
)


class TestReplies(ReviewTestCase):
	def reply(self, user, review, text="Thank you"):
		return self.as_user(user, api.add_reply, review.name, text)

	def public(self, review):
		return [row["text"] for row in self.as_user("Guest", api.list_review_replies, review.name)]

	def test_either_side_as_often_as_they_like_oldest_first(self):
		review = self.review()
		for user, text in ((BUYER_A, "one"), (BUYER_A, "two"), (SELLER_A, "three"), (BUYER_A, "four")):
			replies = self.reply(user, review, text)
		self.assertEqual([r["text"] for r in replies], ["one", "two", "three", "four"])
		self.assertEqual([r["author_side"] for r in replies], ["Buyer", "Buyer", "Seller", "Buyer"])
		shown = api.list_listing_reviews(self.listing.name)["items"][0]
		self.assertEqual([r["text"] for r in shown["replies"]], ["one", "two"])
		self.assertEqual(shown["reply_count"], 4)
		self.assertEqual(self.public(review), ["one", "two", "three", "four"])

	def test_nobody_else_and_no_empty_or_long_text(self):
		review = self.review()
		for user in (BUYER_B, SELLER_B, STAFF):
			with self.assertRaises(frappe.PermissionError, msg=user):
				self.reply(user, review)
		for text in ("  ", "x" * 501):
			with self.assertRaises(frappe.ValidationError):
				self.reply(SELLER_A, review, text)

	def test_no_replies_to_private_held_or_hidden_reviews(self):
		for review in (self.rate(), self.review(comment=f"All {BAD}")):
			for user in (BUYER_A, SELLER_A):
				with self.assertRaises(frappe.DoesNotExistError):
					self.reply(user, review)

	def test_a_held_reply_is_seen_by_its_author_only(self):
		review = self.review()
		mine = self.reply(SELLER_A, review, f"That is {BAD}")
		self.assertEqual(mine[0]["status"], "Held")
		self.assertEqual(self.reply(BUYER_A, review, "Hello?"), self.reply_view(BUYER_A, review))
		self.assertEqual(self.public(review), ["Hello?"])
		held = self.as_user(STAFF, staff_api.list_held)["items"]
		row = next(r for r in held if r["name"] == mine[0]["name"])
		self.assertEqual((row["kind"], row["matched_words"]), ("Review Reply", [BAD]))
		self.as_user(STAFF, staff_api.moderate, "Review Reply", row["name"], "approve")
		self.assertEqual(len(self.public(review)), 2)

	def reply_view(self, user, review):
		data = self.as_user(user, api.list_my_reviews)
		return next(r for r in data["items"] if r["name"] == review.name)["replies"]

	def test_every_reply_notifies_but_only_the_first_is_emailed(self):
		review = self.review()
		self.reply(SELLER_A, review)
		self.reply(BUYER_A, review)
		logs = order_notifications(review.order, "review_reply")
		self.assertEqual([log.for_user for log in logs], [BUYER_A, SELLER_A])
		self.assertEqual([delivery_channels(log.name) for log in logs], [{"Email"}, set()])

	def test_staff_lock_hide_and_restore(self):
		review = self.review()
		name = self.reply(SELLER_A, review)[0]["name"]
		for user in (BUYER_A, SELLER_A):
			with self.assertRaises(frappe.PermissionError):
				self.as_user(user, staff_api.set_conversation_locked, review.name, 1)
		self.as_user(STAFF, staff_api.set_conversation_locked, review.name, 1)
		with self.assertRaisesRegex(frappe.ValidationError, "closed this conversation"):
			self.reply(BUYER_A, review)
		self.assertEqual(len(self.public(review)), 1)
		self.as_user(STAFF, staff_api.set_conversation_locked, review.name, 0)
		self.as_user(STAFF, staff_api.moderate, "Review Reply", name, "hide", "Off topic")
		self.assertEqual(self.public(review), [])
		self.as_user(STAFF, staff_api.moderate, "Review Reply", name, "restore")
		self.assertEqual(len(self.public(review)), 1)
		before = self.stats()
		self.as_user(STAFF, staff_api.moderate, "Order Review", review.name, "hide", "Wrong order")
		with self.assertRaises(frappe.DoesNotExistError):
			self.public(review)
		self.assertEqual(before.review_count - 1, self.stats().review_count)
