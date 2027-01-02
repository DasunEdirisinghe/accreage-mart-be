"""Reporting a problem, and what a staff decision does."""

import frappe

from accreage_mart.api import orders as orders_api
from accreage_mart.api import reports as api
from accreage_mart.api import reviews as reviews_api
from accreage_mart.tests.order_fixtures import make_order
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

ABUSE = "Abusive or offensive"


class TestReports(ReviewTestCase):
	def report(self, user, kind, item, reason=ABUSE, details=None):
		self.as_user(user, api.submit_report, kind, item, reason, details)
		return frappe.get_last_doc("Content Report", {"item": item, "reporter": user})

	def paid(self):
		return make_order(self.listing, BUYER_A, status=ou.PAID, paid_on=frappe.utils.now_datetime()).name

	def undelivered(self, order=None):
		return self.report(BUYER_A, "Order", order or self.paid(), api.NOT_DELIVERED)

	def decide(self, report, decision, note="We checked"):
		return self.as_user(STAFF, api.decide_report, report.name, decision, note)

	def test_who_can_report_what(self):
		review = self.review()
		self.as_user(SELLER_A, reviews_api.add_reply, review.name, "Thank you")
		reply = frappe.get_last_doc("Review Reply", {"review": review.name}).name
		for user, kind, item, reason in (
			(SELLER_A, "Order Review", review.name, ABUSE),
			(BUYER_B, "Order Review", review.name, ABUSE),
			(BUYER_A, "Review Reply", reply, ABUSE),
			(BUYER_B, "Listing", self.listing.name, "Possible scam"),
			(SELLER_A, "Order", review.order, "Payment problem"),
		):
			self.report(user, kind, item, reason)
		for user, kind, item, reason in (
			(BUYER_A, "Order Review", review.name, ABUSE),  # their own
			(SELLER_A, "Review Reply", reply, ABUSE),
			(SELLER_A, "Listing", self.listing.name, "Possible scam"),
			(BUYER_B, "Order", review.order, "Payment problem"),  # not their order
			(STAFF, "Order", review.order, "Payment problem"),
			(SELLER_A, "Order", review.order, api.NOT_DELIVERED),  # the buyer's to say
			(BUYER_B, "Order Review", review.name, "Possible scam"),  # a listing reason
			(BUYER_B, "User", BUYER_A, ABUSE),
			("Guest", "Order Review", review.name, ABUSE),
		):
			with self.assertRaises(Exception, msg=(user, kind, reason)):
				self.report(user, kind, item, reason)

	def test_what_cannot_be_seen_cannot_be_reported(self):
		for review in (self.review(comment=f"All {BAD}"), self.rate()):
			with self.assertRaises(frappe.DoesNotExistError):
				self.report(BUYER_B, "Order Review", review.name)

	def test_one_open_report_each_and_details_rules(self):
		review = self.review()
		first = self.report(SELLER_A, "Order Review", review.name)
		with self.assertRaisesRegex(frappe.ValidationError, "already reported"):
			self.report(SELLER_A, "Order Review", review.name)
		self.report(BUYER_B, "Order Review", review.name)
		self.decide(first, "dismiss")
		self.report(SELLER_A, "Order Review", review.name)  # answered, so they may ask again
		for reason, details in ((api.OTHER, None), (ABUSE, "x" * 501)):
			with self.assertRaises(frappe.ValidationError):
				self.report(SELLER_B, "Order Review", review.name, reason, details)
		self.suspend(SELLER_B)
		with self.assertRaisesRegex(frappe.PermissionError, "suspended"):
			self.report(SELLER_B, "Order Review", review.name)

	def test_staff_are_told_and_the_reported_person_never_learns_who(self):
		review = self.review()
		report = self.report(SELLER_A, "Order Review", review.name)
		self.assertIn(("report_received", STAFF), self.events(report.name, "Content Report"))
		self.decide(report, "uphold", "It breaks the rules")
		self.assertIn(("report_decided", SELLER_A), self.events(report.name, "Content Report"))
		self.assertEqual(frappe.db.get_value("Order Review", review.name, "status"), "Hidden")
		logs = frappe.get_all(
			"Notification Log", filters={"for_user": BUYER_A}, fields=["subject", "email_content"]
		)
		text = frappe.as_json(logs) + frappe.as_json(self.as_user(BUYER_A, reviews_api.list_my_reviews))
		self.assertIn("It was reported", text)
		for secret in (SELLER_A, "It breaks the rules"):
			self.assertNotIn(secret, text)

	def test_upholding_undelivered_counts_once_and_keeps_the_order_paid(self):
		self.completed()
		order = self.paid()
		report = self.undelivered(order)
		context = self.as_user(STAFF, api.get_report, report.name)
		self.assertTrue(context["counts_against_seller"])
		self.assertEqual(
			(context["order"]["fulfilled_if_upheld"], context["order"]["fulfilled_total_if_upheld"]),
			(context["order"]["fulfilled"], context["order"]["fulfilled_total"] + 1),
		)
		self.decide(report, "uphold")
		row = frappe.db.get_value("Order", order, ["status", "undelivered_upheld"], as_dict=True)
		self.assertEqual((row.status, row.undelivered_upheld), (ou.PAID, 1))
		self.assertEqual((self.stats().fulfilled_count, self.stats().unfulfilled_count), (1, 1))
		for user in (BUYER_A, SELLER_A):
			self.assertIn(("report_decided", user), self.events(order))
		# Delivered after all: it still counts once.
		self.as_user(SELLER_A, orders_api.mark_delivered, order)
		self.as_user(BUYER_A, orders_api.confirm_received, order)
		self.assertEqual((self.stats().fulfilled_count, self.stats().unfulfilled_count), (1, 1))
		with self.assertRaises(frappe.ValidationError):
			self.decide(report, "dismiss")
		self.as_user(STAFF, api.reverse_report, report.name, "The delivery note turned up")
		self.assertEqual((self.stats().fulfilled_count, self.stats().unfulfilled_count), (2, 0))
		with self.assertRaises(frappe.ValidationError):
			self.as_user(STAFF, api.reverse_report, report.name, "Again")

	def test_dismissing_changes_nothing_for_the_seller(self):
		order = self.paid()
		self.decide(self.undelivered(order), "dismiss")
		self.assertEqual(frappe.db.get_value("Order", order, "undelivered_upheld"), 0)
		self.assertEqual(self.stats().unfulfilled_count, 0)

	def test_undelivered_needs_an_approved_payment(self):
		with self.assertRaisesRegex(frappe.ValidationError, "payment has been approved"):
			self.undelivered(make_order(self.listing, BUYER_A).name)

	def test_a_note_is_required(self):
		report = self.undelivered()
		for decision, note in (("uphold", " "), ("dismiss", None), ("maybe", "x")):
			with self.assertRaises(frappe.ValidationError):
				self.decide(report, decision, note)

	def test_lists_and_context_for_every_kind(self):
		review = self.review()
		reports = [
			self.report(SELLER_A, "Order Review", review.name),
			self.report(BUYER_B, "Listing", self.listing.name, "Possible scam"),
			self.undelivered(),
		]
		data = self.as_user(STAFF, api.list_reports)
		ours = [row["name"] for row in data["items"] if row["name"] in {r.name for r in reports}]
		self.assertEqual(ours, [r.name for r in reports])
		self.assertEqual(data["counts"]["Open"], data["total"])
		for report, key in zip(reports, ("review", "listing", "order"), strict=True):
			self.assertTrue(self.as_user(STAFF, api.get_report, report.name)[key])

	def test_staff_only(self):
		report = self.undelivered()
		for user in (BUYER_A, SELLER_A, "Guest"):
			for fn, *args in (
				(api.list_reports,),
				(api.get_report, report.name),
				(api.decide_report, report.name, "uphold", "x"),
				(api.reverse_report, report.name, "x"),
			):
				with self.assertRaises(frappe.PermissionError, msg=(user, fn.__name__)):
					self.as_user(user, fn, *args)
