"""The trust score and the other figures shown about a seller."""

from unittest.mock import patch

import frappe

from accreage_mart.api import marketplace as mk
from accreage_mart.api import review_moderation as staff_api
from accreage_mart.tests.order_fixtures import make_order
from accreage_mart.tests.review_fixtures import BAD, BUYER_A, STAFF, ReviewTestCase
from accreage_mart.utils import order as ou
from accreage_mart.utils import seller_stats as ss
from accreage_mart.utils.listing import public_seller_id


class TestTrustScore(ReviewTestCase):
	def test_formula(self):
		self.assertEqual(ss.trust_score(5, 2, 2, 0), 0)  # still new
		self.assertEqual(ss.trust_score(5, 3, 3, 0), 5)
		self.assertEqual(ss.trust_score(4, 3, 3, 1), 3.92)  # 2.8 + 1.125
		self.assertEqual(ss.trust_score(4, 3, 0, 3), 2.8)
		self.assertEqual(ss.trust_score(4, 3, 0, 0), 4)  # no orders to judge: reviews alone

	def test_figures_come_from_saved_rows(self):
		for quality in (5, 4, 3):
			self.review(quality=quality, communication=quality)
		make_order(self.listing, BUYER_A, status=ou.CANCELLED, cancel_fault="seller")
		make_order(self.listing, BUYER_A, status=ou.CANCELLED, cancel_fault="buyer")
		make_order(self.listing, BUYER_A, status=ou.PAID)
		ss.update_seller_stats(self.seller)
		stats = self.stats()
		self.assertEqual(stats.average_rating, 4)
		self.assertEqual((stats.review_count, stats.fulfilled_count, stats.unfulfilled_count), (3, 3, 1))
		self.assertEqual(stats.trust_score, 3.92)
		self.assertEqual(stats.total_sales, 7200)
		ss.update_seller_stats(self.seller)  # again: nothing is added twice
		self.assertEqual(self.stats(), stats)

	def test_held_private_and_hidden_ratings_do_not_count(self):
		self.review(comment=f"All {BAD}")
		self.rate(rating=1)
		self.assertEqual(self.stats().review_count, 0)

	def test_undelivered_counts_once_even_after_completion(self):
		order = make_order(self.listing, BUYER_A, status=ou.PAID, undelivered_upheld=1)
		for status in (ou.PAID, ou.COMPLETED):
			frappe.db.set_value("Order", order.name, "status", status)
			ss.update_seller_stats(self.seller)
			self.assertEqual((self.stats().fulfilled_count, self.stats().unfulfilled_count), (0, 1))

	def test_hiding_a_review_can_make_a_seller_new_again(self):
		reviews = [self.review() for _ in range(3)]
		card = mk.get_listing(self.listing.name)["listing"]["seller"]
		self.assertFalse(card["is_new_seller"])
		self.assertEqual(card["trust_score"], 4.65)
		self.assertEqual(card["fulfilled_percent"], 100)
		self.as_user(STAFF, staff_api.moderate, "Order Review", reviews[0].name, "hide", "Wrong order")
		for payload in (
			mk.get_listing(self.listing.name)["listing"]["seller"],
			mk.get_public_seller(public_seller_id(self.seller)),
		):
			self.assertTrue(payload["is_new_seller"])
			self.assertIsNone(payload["trust_score"])
			self.assertIsNone(payload["average_rating"])
			self.assertEqual(payload["review_count"], 2)
		self.as_user(STAFF, staff_api.moderate, "Order Review", reviews[0].name, "restore")
		self.assertEqual(self.stats().trust_score, 4.65)

	def test_a_failure_never_blocks_the_review(self):
		with patch.object(ss, "compute_seller_stats", side_effect=RuntimeError):
			review = self.review()
		self.assertEqual(review.status, "Public")
