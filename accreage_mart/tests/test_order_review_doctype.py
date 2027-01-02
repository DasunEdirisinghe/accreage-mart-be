"""What the review, reply and report records refuse, whoever asks."""

import frappe

from accreage_mart.tests.review_fixtures import BUYER_A, BUYER_B, SELLER_A, SELLER_B, STAFF, ReviewTestCase
from accreage_mart.utils import listing as lu
from accreage_mart.utils import review as ru

DOCTYPES = ("Order Review", "Review Reply", "Content Report")


class TestOrderReviewDoctype(ReviewTestCase):
	def raw(self, order, **overrides):
		row = frappe.db.get_value("Order", order, ["listing", "seller", "buyer"], as_dict=True)
		values = {
			"doctype": "Order Review",
			"order": order,
			"direction": ru.BUYER_TO_SELLER,
			"quality": 4,
			"communication": 4,
			"comment": "Good",
			**row,
			**overrides,
		}
		return frappe.get_doc(values)

	def test_one_review_per_side_even_past_the_api(self):
		order = self.completed()
		with lu.system_write():
			self.raw(order).insert(ignore_permissions=True)
			self.raw(order, direction=ru.SELLER_TO_BUYER, rating=5).insert(ignore_permissions=True)
			with self.assertRaises(frappe.UniqueValidationError):
				self.raw(order).insert(ignore_permissions=True)

	def test_written_by_the_system_only_and_never_deleted(self):
		review = self.review()
		for user in (BUYER_A, SELLER_A, STAFF):
			frappe.set_user(user)
			self.assertRaises(frappe.PermissionError, self.raw(review.order).insert)
			doc = frappe.get_doc("Order Review", review.name)
			doc.status = ru.HIDDEN
			self.assertRaises(frappe.PermissionError, doc.save)
			self.assertRaises(frappe.PermissionError, frappe.delete_doc, "Order Review", review.name)
		frappe.set_user("Administrator")
		self.assertRaises(frappe.PermissionError, frappe.delete_doc, "Order Review", review.name)

	def test_the_words_and_stars_never_change(self):
		review = self.review()
		for field, value in (("comment", "Changed"), ("quality", 1), ("buyer", BUYER_B)):
			doc = frappe.get_doc("Order Review", review.name)
			doc.set(field, value)
			with lu.system_write():
				self.assertRaises(frappe.ValidationError, doc.save, ignore_permissions=True)

	def test_raw_records_are_for_staff_only(self):
		"""They hold the buyer's email, the sentiment label and private ratings."""
		review, rating = self.review(), self.rate()
		for user in (BUYER_A, BUYER_B, SELLER_A, SELLER_B):
			frappe.set_user(user)
			for doc in (review, rating):
				self.assertFalse(frappe.has_permission("Order Review", "read", doc=doc), user)
			for doctype in DOCTYPES:
				self.assertEqual(frappe.get_list(doctype), [], (user, doctype))
		frappe.set_user(STAFF)
		self.assertTrue(frappe.has_permission("Order Review", "read", doc=rating))
		self.assertEqual(len(frappe.get_list("Order Review", filters={"buyer": BUYER_A})), 2)

	def test_a_seller_cannot_set_their_own_score(self):
		frappe.set_user(SELLER_A)
		doc = frappe.get_doc("Seller Profile", self.seller)
		doc.update({"trust_score": 5, "review_count": 99, "total_sales": 1000000})
		doc.save(ignore_permissions=True)
		stats = self.stats()
		self.assertEqual((stats.trust_score, stats.review_count, stats.total_sales), (0, 0, 0))
