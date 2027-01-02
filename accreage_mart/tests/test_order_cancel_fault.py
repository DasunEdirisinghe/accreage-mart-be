"""Who a cancelled order counts against, for every way an order can end."""

import frappe

from accreage_mart.api import orders as api
from accreage_mart.tests.order_fixtures import expire_deadline, make_confirmed_order, make_offer, make_order
from accreage_mart.tests.review_fixtures import BUYER_A, SELLER_A, STAFF, ReviewTestCase
from accreage_mart.utils import order as ou


class TestCancelFault(ReviewTestCase):
	def fault(self, order):
		return frappe.db.get_value("Order", order, "cancel_fault")

	def confirmed(self, **overrides):
		return make_confirmed_order(self.listing, BUYER_A, **overrides).name

	def negotiating(self, party=ou.PARTY_BUYER):
		order = make_order(self.listing, BUYER_A, status=ou.NEGOTIATING, offer_count=1).name
		make_offer(order, BUYER_A if party == ou.PARTY_BUYER else SELLER_A, party, 100)
		return order

	def timed_out(self, order):
		expire_deadline(order)
		api.expire_order(order)
		self.assertEqual(frappe.db.get_value("Order", order, "status"), ou.CANCELLED)
		return self.fault(order)

	def no_bank_details(self):
		frappe.db.set_value("Seller Profile", self.seller, "account_number", "")

	def test_seller_ignored_the_order(self):
		self.assertEqual(self.timed_out(make_order(self.listing, BUYER_A).name), "seller")

	def test_seller_ignored_the_buyers_offer(self):
		self.assertEqual(self.timed_out(self.negotiating()), "seller")

	def test_buyer_ignored_the_sellers_offer(self):
		self.assertEqual(self.timed_out(self.negotiating(ou.PARTY_SELLER)), "buyer")

	def test_buyer_never_paid(self):
		self.assertEqual(self.timed_out(self.confirmed()), "buyer")

	def test_buyer_could_not_pay(self):
		order = self.confirmed()
		self.no_bank_details()
		self.assertEqual(self.timed_out(order), "none")

	def test_seller_cancels_after_confirming(self):
		order = self.confirmed()
		self.as_user(SELLER_A, api.cancel_order, order, "No stock", "buyer")  # their own say is ignored
		self.assertEqual(self.fault(order), "seller")
		self.assertEqual(self.stats().unfulfilled_count, 1)

	def test_seller_cancels_while_the_buyer_is_asking_to(self):
		order = self.confirmed(cancel_requested=1, cancel_request_reason="Changed plans")
		self.as_user(SELLER_A, api.cancel_order, order, "Fine")
		self.assertEqual(self.fault(order), "buyer")

	def test_seller_accepts_the_buyers_request(self):
		order = self.confirmed(cancel_requested=1, cancel_request_reason="Changed plans")
		self.as_user(SELLER_A, api.resolve_cancellation_request, order, "accept")
		self.assertEqual(self.fault(order), "buyer")
		self.assertEqual(self.stats().unfulfilled_count, 0)

	def test_same_without_bank_details_blames_nobody(self):
		first = self.confirmed(cancel_requested=1, cancel_request_reason="Nowhere to pay")
		second = self.confirmed(cancel_requested=1, cancel_request_reason="Nowhere to pay")
		self.no_bank_details()
		self.as_user(SELLER_A, api.resolve_cancellation_request, first, "accept")
		self.as_user(SELLER_A, api.cancel_order, second, "Sorry")
		self.assertEqual((self.fault(first), self.fault(second)), ("none", "none"))

	def test_buyer_cancels_after_a_rejected_slip(self):
		order = self.confirmed(has_submitted_proof=1)
		self.as_user(BUYER_A, api.cancel_order, order)
		self.assertEqual(self.fault(order), "none")

	def test_either_side_before_the_price_is_confirmed(self):
		def fresh():
			return make_order(self.listing, BUYER_A).name

		for user, fn, order, args in (
			(BUYER_A, api.cancel_order, fresh(), ()),
			(SELLER_A, api.cancel_order, fresh(), ("No stock",)),
			(SELLER_A, api.decline_order, fresh(), ()),
			(SELLER_A, api.respond_to_offer, self.negotiating(), ("decline",)),
			(BUYER_A, api.respond_to_offer, self.negotiating(ou.PARTY_SELLER), ("decline",)),
		):
			self.as_user(user, fn, order, *args)
			self.assertEqual(self.fault(order), "none", (user, fn.__name__))

	def test_staff_must_choose(self):
		for choice in ("seller", "buyer", "none"):
			first = self.confirmed()
			second = self.confirmed(has_submitted_proof=1, staff_cancel_requested=1)
			for missing in (None, "", "both"):
				with self.assertRaisesRegex(frappe.ValidationError, "who was at fault"):
					self.as_user(STAFF, api.cancel_order, first, "Checked", missing)
				with self.assertRaisesRegex(frappe.ValidationError, "who was at fault"):
					self.as_user(
						STAFF, api.resolve_staff_cancellation_request, second, "cancel", "x", missing
					)
			self.as_user(STAFF, api.cancel_order, first, "Checked", choice)
			result = self.as_user(
				STAFF, api.resolve_staff_cancellation_request, second, "cancel", "Checked", choice
			)
			self.assertEqual((self.fault(first), result["cancel_fault"]), (choice, choice))
		self.assertEqual(self.stats().unfulfilled_count, 2)
