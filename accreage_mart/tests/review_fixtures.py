"""Shared fixtures for the review, report and seller-score tests."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import now_datetime

from accreage_mart.api import reviews as api
from accreage_mart.tests.order_fixtures import (
	BUYER_A,
	BUYER_B,
	SELLER_A,
	SELLER_B,
	STAFF,
	USERS,
	make_order,
	make_seller,
	purge_orders,
	set_bank_details,
	setup_world,
)
from accreage_mart.utils import order as ou
from accreage_mart.utils import review as ru

BAD = "bullshit"


class ReviewTestCase(FrappeTestCase):
	def setUp(self):
		# The language model is never needed: every review gets a fixed, confident guess.
		classify = patch("accreage_mart.utils.review_sentiment.classify", return_value=("positive", 0.99))
		self.classify = classify.start()
		self.addCleanup(classify.stop)
		setup_world(self)
		make_seller(SELLER_B)
		set_bank_details(self.seller)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.response = frappe._dict()
		purge_orders(*USERS)

	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def completed(self, buyer=BUYER_A, listing=None, **overrides) -> str:
		values = {
			"status": ou.COMPLETED,
			"status_deadline": None,
			"completed_on": now_datetime(),
			"review_deadline": ru.review_deadline_from(now_datetime()),
			"agreed_unit_price": 120,
			"total_price": 2400,
			**overrides,
		}
		return make_order(listing or self.listing, buyer, **values).name

	def review(
		self, order=None, buyer=BUYER_A, quality=5, communication=4, comment="Fresh and on time", **kw
	):
		"""The buyer's review, posted through the API. Returns the Order Review document."""
		order = order or self.completed(buyer)
		self.as_user(buyer, api.submit_buyer_review, order, quality, communication, comment, **kw)
		return frappe.get_doc("Order Review", {"order": order, "direction": ru.BUYER_TO_SELLER})

	def rate(self, order=None, rating=4, comment="Paid on time"):
		order = order or self.completed()
		self.as_user(SELLER_A, api.submit_seller_rating, order, rating, comment)
		return frappe.get_doc("Order Review", {"order": order, "direction": ru.SELLER_TO_BUYER})

	def suspend(self, user):
		frappe.db.set_value("User", user, "custom_account_status", "suspended")

	def stats(self, seller=None):
		from accreage_mart.utils.seller_stats import STAT_FIELDS

		return frappe.db.get_value("Seller Profile", seller or self.seller, STAT_FIELDS, as_dict=True)

	def events(self, document, doctype="Order") -> list[tuple[str, str]]:
		"""``(event, recipient)`` of every notification about a document."""
		rows = frappe.get_all(
			"Notification Log",
			filters={"document_type": doctype, "document_name": document},
			fields=["custom_event_type", "for_user"],
			order_by="creation asc",
		)
		return [(row.custom_event_type, row.for_user) for row in rows]


__all__ = ["BAD", "BUYER_A", "BUYER_B", "SELLER_A", "SELLER_B", "STAFF", "ReviewTestCase"]
