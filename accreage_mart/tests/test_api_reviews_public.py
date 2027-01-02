"""What visitors can read."""

import frappe

from accreage_mart.api import marketplace as mk
from accreage_mart.api import review_moderation as staff_api
from accreage_mart.api import reviews as api
from accreage_mart.tests.order_fixtures import approved_listing, set_status
from accreage_mart.tests.review_fixtures import BAD, BUYER_A, BUYER_B, SELLER_A, STAFF, ReviewTestCase
from accreage_mart.utils.listing import public_seller_id


class TestPublicReviews(ReviewTestCase):
	def guest(self, fn, *args, **kwargs):
		return self.as_user("Guest", fn, *args, **kwargs)

	def test_nothing_private_in_any_public_payload(self):
		review = self.review()
		self.as_user(SELLER_A, api.add_reply, review.name, "Thank you")
		for payload in (
			self.guest(api.list_listing_reviews, self.listing.name),
			self.guest(api.list_seller_reviews, public_seller_id(self.seller)),
			self.guest(api.list_review_replies, review.name),
		):
			text = frappe.as_json(payload)
			for secret in (
				BUYER_A,
				SELLER_A,
				"Test Buyer",
				review.order,
				"sentiment",
				"hidden_reason",
				"matched",
			):
				self.assertNotIn(secret, text)
		item = self.guest(api.list_listing_reviews, self.listing.name)["items"][0]
		self.assertEqual(item["author"], "Hotel, Colombo")

	def test_averages_order_and_pages(self):
		for buyer, stars in ((BUYER_A, (5, 4)), (BUYER_B, (3, 2)), (BUYER_A, (4, 4))):
			self.review(buyer=buyer, quality=stars[0], communication=stars[1])
		self.review(comment=f"All {BAD}", quality=1, communication=1)
		data = self.guest(api.list_listing_reviews, self.listing.name)
		self.assertEqual(data["summary"], {"count": 3, "rating": 3.67, "quality": 4.0, "communication": 3.33})
		self.assertEqual(data["total"], 3)
		seller = public_seller_id(self.seller)
		for sort, expected in (("highest", [4.5, 4, 2.5]), ("lowest", [2.5, 4, 4.5])):
			rows = self.guest(api.list_seller_reviews, seller, sort)["items"]
			self.assertEqual([row["rating"] for row in rows], expected)
		page = self.guest(api.list_seller_reviews, seller, "newest", 2, 2)
		self.assertEqual((len(page["items"]), page["has_more"]), (1, False))
		with self.assertRaises(frappe.ValidationError):
			self.guest(api.list_seller_reviews, seller, "comment; drop table")

	def test_queries_do_not_grow_with_reviews(self):
		def queries():
			seen, original = [], frappe.db.sql

			def count(query, *args, **kwargs):
				seen.append(query)
				return original(query, *args, **kwargs)

			frappe.db.sql = count
			try:
				api.list_seller_reviews(public_seller_id(self.seller))
			finally:
				frappe.db.sql = original
			return len(seen)

		first = self.review()
		self.as_user(SELLER_A, api.add_reply, first.name, "Thanks")
		queries()  # warm the caches
		one = queries()
		for _ in range(3):
			self.as_user(SELLER_A, api.add_reply, self.review().name, "Thanks")
		self.assertEqual(queries(), one)

	def test_only_the_listings_own_reviews_and_only_while_it_is_shown(self):
		other = approved_listing(self.seller, self.category)
		self.review(self.completed(listing=other))
		self.assertEqual(self.guest(api.list_listing_reviews, self.listing.name)["total"], 0)
		set_status(other.name, "Hidden")
		with self.assertRaises(frappe.DoesNotExistError):
			self.guest(api.list_listing_reviews, other.name)
		row = self.guest(api.list_seller_reviews, public_seller_id(self.seller))["items"][0]
		self.assertFalse(row["listing"]["available"])

	def test_rating_filter_leaves_out_low_and_new_sellers(self):
		def listed(**filters):
			rows = mk.list_marketplace(seller=public_seller_id(self.seller), **filters)["items"]
			return self.listing.name in [row["name"] for row in rows]

		for _ in range(2):
			self.review(quality=4, communication=2)
		self.assertTrue(listed())
		self.assertFalse(listed(min_rating=3))  # new
		third = self.review(quality=4, communication=2)  # 0.7 x 3 + 1.5 = 3.6
		self.assertTrue(listed(min_rating=3))
		self.assertFalse(listed(min_rating=4))
		for value in (6, -1):
			with self.assertRaises(frappe.ValidationError):
				listed(min_rating=value)
		self.as_user(STAFF, staff_api.moderate, "Order Review", third.name, "hide", "Wrong order")
		self.assertFalse(listed(min_rating=3))
