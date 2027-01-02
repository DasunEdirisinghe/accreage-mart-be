"""Posting reviews and ratings: who may, when, and who can read them afterwards."""

import threading

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime

from accreage_mart.api import orders as orders_api
from accreage_mart.api import reviews as api
from accreage_mart.patches import backfill_reviews_and_seller_stats as backfill
from accreage_mart.tests.order_fixtures import expire_deadline, make_order
from accreage_mart.tests.review_fixtures import (
	BAD,
	BUYER_A,
	BUYER_B,
	SELLER_A,
	SELLER_B,
	STAFF,
	ReviewTestCase,
)
from accreage_mart.utils import order as ou
from accreage_mart.utils import review as ru


class TestBuyerReview(ReviewTestCase):
	def test_rating_is_the_average_and_it_is_public_at_once(self):
		order = self.completed()
		state = self.as_user(BUYER_A, api.submit_buyer_review, order, 5, 4, "  Good carrots  ")
		self.assertFalse(state["can_review"])
		self.assertEqual(state["mine"]["rating"], 4.5)
		self.assertEqual(state["mine"]["comment"], "Good carrots")
		self.assertEqual(state["mine"]["status"], ru.PUBLIC)

	def test_stars_and_comment_are_checked(self):
		order = self.completed()
		bad = ((0, 4, "x"), (6, 4, "x"), (4, 0, "x"), (4.5, 4, "x"), (4, 4, "  "), (4, 4, "x" * 1001))
		for args in bad:
			with self.assertRaises(frappe.ValidationError, msg=str(args)[:40]):
				self.as_user(BUYER_A, api.submit_buyer_review, order, *args)
		self.assertFalse(frappe.db.exists("Order Review", {"order": order}))

	def test_only_the_buyer(self):
		order = self.completed()
		for user in (BUYER_B, SELLER_A, SELLER_B, STAFF):
			with self.assertRaises(frappe.PermissionError, msg=user):
				self.as_user(user, api.submit_buyer_review, order, 5, 5, "Good")
		with self.assertRaises(frappe.AuthenticationError):
			self.as_user("Guest", api.submit_buyer_review, order, 5, 5, "Good")

	def test_only_a_completed_order(self):
		for status in (s for s in ou.STATUSES if s != ou.COMPLETED):
			order = make_order(self.listing, BUYER_A, status=status).name
			with self.assertRaisesRegex(frappe.ValidationError, "once it is completed"):
				self.as_user(BUYER_A, api.submit_buyer_review, order, 5, 5, "Good")

	def test_refused_after_the_deadline(self):
		order = self.completed(review_deadline=add_to_date(now_datetime(), minutes=-1))
		with self.assertRaisesRegex(frappe.ValidationError, "has passed"):
			self.as_user(BUYER_A, api.submit_buyer_review, order, 5, 5, "Good")
		with self.assertRaisesRegex(frappe.ValidationError, "has passed"):
			self.as_user(SELLER_A, api.submit_seller_rating, order, 5)
		self.assertEqual(
			self.as_user(BUYER_A, orders_api.get_order, order)["review"]["blocked"], "deadline_passed"
		)

	def test_once_only(self):
		review = self.review()
		with self.assertRaisesRegex(frappe.DuplicateEntryError, "already reviewed"):
			self.as_user(BUYER_A, api.submit_buyer_review, review.order, 1, 1, "Changed my mind")
		self.assertEqual(frappe.db.count("Order Review", {"order": review.order}), 1)

	def test_suspended_accounts_cannot_write_but_keep_what_they_wrote(self):
		review, other = self.review(), self.completed()
		for user, call in (
			(BUYER_A, lambda: api.submit_buyer_review(other, 5, 5, "Good")),
			(SELLER_A, lambda: api.submit_seller_rating(other, 5)),
			(BUYER_A, lambda: api.add_reply(review.name, "Hello")),
		):
			self.suspend(user)
			with self.assertRaisesRegex(frappe.PermissionError, "suspended"):
				self.as_user(user, call)
		self.assertEqual(frappe.db.get_value("Order Review", review.name, "status"), ru.PUBLIC)
		self.assertEqual(self.as_user(BUYER_A, orders_api.get_order, other)["review"]["blocked"], "suspended")

	def test_two_at_once_save_one(self):
		order = self.completed()
		frappe.db.commit()
		site, barrier, results = frappe.local.site, threading.Barrier(2), [None, None]

		def run(index):
			frappe.init(site=site)
			frappe.connect()
			frappe.flags.in_test = True
			try:
				frappe.set_user(BUYER_A)
				barrier.wait(timeout=20)
				results[index] = api.submit_buyer_review(order, 5, 5, "Good")["mine"]["rating"]
			except Exception as error:
				results[index] = error
			finally:
				frappe.db.rollback()
				frappe.destroy()

		threads = [threading.Thread(target=run, args=(i,)) for i in range(2)]
		for thread in threads:
			thread.start()
		for thread in threads:
			thread.join(timeout=60)
		frappe.db.rollback()
		self.assertEqual(results.count(5.0), 1, results)
		self.assertEqual(sum("already reviewed" in str(r) for r in results), 1, results)
		self.assertEqual(frappe.db.count("Order Review", {"order": order}), 1)


class TestSellerRating(ReviewTestCase):
	def test_comment_is_optional_and_stars_are_whole(self):
		order = self.completed()
		for rating in (0, 6, 3.5):
			with self.assertRaises(frappe.ValidationError, msg=rating):
				self.as_user(SELLER_A, api.submit_seller_rating, order, rating)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(SELLER_A, api.submit_seller_rating, order, 4, "x" * 501)
		state = self.as_user(SELLER_A, api.submit_seller_rating, order, 4)
		self.assertEqual(state["mine"]["rating"], 4)

	def test_only_the_orders_seller(self):
		order = self.completed()
		for user in (BUYER_A, BUYER_B, SELLER_B, STAFF):
			with self.assertRaises(frappe.PermissionError, msg=user):
				self.as_user(user, api.submit_seller_rating, order, 5)

	def test_the_buyer_never_learns_of_it(self):
		rating = self.rate(rating=1, comment="Zebra remark")
		review = self.review(rating.order)
		seen = [
			self.as_user(BUYER_A, orders_api.get_order, rating.order),
			self.as_user(BUYER_A, api.list_my_reviews),
			api.list_listing_reviews(self.listing.name),
			api.list_seller_reviews(self.public_id()),
		]
		for payload in seen:
			text = frappe.as_json(payload)
			self.assertNotIn("Zebra", text)
			self.assertNotIn(rating.name, text)
		self.assertNotIn(BUYER_A, [user for event, user in self.events(review.order) if "rating" in event])
		for user in (BUYER_A, BUYER_B, SELLER_B):
			with self.assertRaises(frappe.PermissionError, msg=user):
				self.as_user(user, api.get_buyer_reputation, rating.order)

	def public_id(self):
		from accreage_mart.utils.listing import public_seller_id

		return public_seller_id(self.seller)

	def test_sellers_see_what_others_said_without_names(self):
		first = self.rate(rating=5, comment="Paid the same day")
		self.rate(rating=4, comment="")
		self.rate(rating=1, comment=f"This is {BAD}")  # held: not counted
		for user in (SELLER_A, STAFF):
			data = self.as_user(user, api.get_buyer_reputation, first.order)
			self.assertEqual(data, {"average": 4.5, "seller_count": 1, "comments": ["Paid the same day"]})


class TestReviewState(ReviewTestCase):
	def test_order_page_says_what_each_side_can_do(self):
		order = self.completed()
		buyer = self.as_user(BUYER_A, orders_api.get_order, order)["review"]
		self.assertTrue(buyer["can_review"])
		self.assertEqual(buyer["public_name"], "Hotel, Colombo")
		self.assertNotIn("buyer_review", buyer)
		seller = self.as_user(SELLER_A, orders_api.get_order, order)["review"]
		self.assertTrue(seller["can_review"])
		self.assertIsNone(seller["buyer_review"])
		self.assertIsNone(self.as_user(STAFF, orders_api.get_order, order)["review"])
		unfinished = make_order(self.listing, BUYER_A).name
		self.assertIsNone(self.as_user(BUYER_A, orders_api.get_order, unfinished)["review"])

	def test_a_held_review_is_seen_by_its_author_only(self):
		review = self.review(comment=f"Total {BAD}")
		self.assertEqual(review.status, ru.HELD)
		mine = self.as_user(BUYER_A, orders_api.get_order, review.order)["review"]["mine"]
		self.assertEqual(mine["status"], ru.HELD)
		self.assertIsNone(
			self.as_user(SELLER_A, orders_api.get_order, review.order)["review"]["buyer_review"]
		)
		self.assertEqual(api.list_listing_reviews(self.listing.name)["total"], 0)
		self.assertEqual(self.events(review.order), [])

	def test_both_ways_of_completing_set_the_deadline(self):
		def delivered():
			return make_order(
				self.listing, BUYER_A, status=ou.DELIVERED, status_deadline=ou.deadline_for(ou.DELIVERED)
			).name

		confirmed, timed_out = delivered(), delivered()
		self.as_user(BUYER_A, orders_api.confirm_received, confirmed)
		expire_deadline(timed_out)
		orders_api.expire_order(timed_out)
		for name in (confirmed, timed_out):
			row = frappe.db.get_value("Order", name, ["completed_on", "review_deadline"], as_dict=True)
			self.assertEqual((get_datetime(row.review_deadline) - get_datetime(row.completed_on)).days, 30)

	def test_orders_from_before_reviews_get_time_from_now(self):
		old = add_to_date(now_datetime(), days=-90)
		done = self.completed(completed_on=old, review_deadline=None)
		cancelled = make_order(self.listing, BUYER_A, status=ou.CANCELLED).name
		recent = self.completed()
		before = frappe.db.get_value("Order", recent, "review_deadline")
		backfill.execute()
		self.assertGreater(
			get_datetime(frappe.db.get_value("Order", done, "review_deadline")),
			add_to_date(now_datetime(), days=29),
		)
		self.assertEqual(frappe.db.get_value("Order", recent, "review_deadline"), before)
		self.assertEqual(frappe.db.get_value("Order", cancelled, "cancel_fault"), "none")
		self.assertEqual(self.stats().fulfilled_count, 2)


class TestMyReviews(ReviewTestCase):
	def test_waiting_orders_and_reviews_in_every_state(self):
		public, held = self.review(), self.review(comment=f"Such {BAD}")
		waiting = self.completed()
		self.completed(review_deadline=add_to_date(now_datetime(), days=-1))  # too late
		self.completed(BUYER_B)  # somebody else's
		data = self.as_user(BUYER_A, api.list_my_reviews)
		self.assertEqual([row["order"] for row in data["waiting"]], [waiting])
		self.assertEqual(
			{row["name"]: row["status"] for row in data["items"]}, {public.name: "Public", held.name: "Held"}
		)
		self.assertEqual(data["total"], 2)
		self.assertNotIn("sentiment", frappe.as_json(data))
		with self.assertRaises(frappe.PermissionError):
			self.as_user(SELLER_A, api.list_my_reviews)
