import frappe
from frappe.tests.utils import FrappeTestCase

from accreage_mart.setup import cleanup_test_data as cleanup
from accreage_mart.tests.listing_fixtures import make_buyer, make_category, make_listing, make_seller
from accreage_mart.tests.order_fixtures import (
	BUYER_A,
	SELLER_A,
	USERS,
	approved_listing,
	make_offer,
	make_order,
	purge_orders,
)

# Rows that look like real data: the cleanup must leave them alone.
KEEP_SELLER = "keep.farmer@realfarm.lk"
KEEP_BUYER = "keep.buyer@demo.accreagemart.lk"
KEEP_CATEGORY = "Keep Cleanup Category"
KEEP_TITLE = "Keep Cleanup Carrots"


class TestCleanupTestData(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self._purge_all()
		# Test rows, shaped like what the suite leaves behind.
		self.test_seller = make_seller(SELLER_A)
		self.test_buyer = make_buyer(BUYER_A)
		self.test_listing = approved_listing(self.test_seller, make_category())
		self.test_order = make_order(self.test_listing, BUYER_A)
		make_offer(self.test_order.name, BUYER_A, "Buyer", 100)
		self.test_commodity = (
			frappe.get_doc({"doctype": "Commodity", "commodity_name": "Test Cleanup Commodity", "unit": "kg"})
			.insert(ignore_permissions=True)
			.name
		)
		# Real-looking rows that must survive.
		self.keep_seller = make_seller(KEEP_SELLER)
		self.keep_buyer = make_buyer(KEEP_BUYER)
		self.keep_category = make_category(KEEP_CATEGORY)
		self.keep_listing = make_listing(self.keep_seller, self.keep_category, title=KEEP_TITLE).name
		self.keep_order = make_order(frappe.get_doc("Listing", self.keep_listing), KEEP_BUYER).name

	def tearDown(self):
		frappe.set_user("Administrator")
		self._purge_all()

	def _purge_all(self):
		for order in frappe.get_all("Order", filters={"buyer": KEEP_BUYER}, pluck="name"):
			frappe.db.delete("Order Offer", {"order": order})
			frappe.db.delete("Notification Log", {"document_type": "Order", "document_name": order})
			frappe.db.delete("Order", {"name": order})
		for name in frappe.get_all("Listing", filters={"title": KEEP_TITLE}, pluck="name"):
			frappe.delete_doc("Listing", name, force=True, ignore_permissions=True)
		for name in frappe.get_all("Category", filters={"title": KEEP_CATEGORY}, pluck="name"):
			frappe.delete_doc("Category", name, force=True, ignore_permissions=True)
		for email in (KEEP_SELLER, KEEP_BUYER):
			for doctype in ("Seller Profile", "Buyer Profile", "User"):
				if frappe.db.exists(doctype, email):
					frappe.delete_doc(doctype, email, force=True, ignore_permissions=True)
		if frappe.db.exists("Commodity", "Test Cleanup Commodity"):
			frappe.delete_doc("Commodity", "Test Cleanup Commodity", force=True, ignore_permissions=True)
		purge_orders(*USERS)

	def test_dry_run_reports_the_test_rows_and_deletes_nothing(self):
		counts = cleanup.run()

		for doctype in ("Order", "Order Offer", "Listing", "Seller Profile", "Buyer Profile", "User", "Commodity"):
			self.assertGreaterEqual(counts.get(doctype, 0), 1, doctype)
		self.assertTrue(frappe.db.exists("Order", self.test_order.name))
		self.assertTrue(frappe.db.exists("Listing", self.test_listing.name))
		self.assertTrue(frappe.db.exists("User", SELLER_A))
		self.assertTrue(frappe.db.exists("Commodity", self.test_commodity))

	def test_never_picks_real_or_demo_rows(self):
		found = cleanup.find_test_data()

		self.assertNotIn(self.keep_order, found["Order"])
		self.assertNotIn(self.keep_listing, found["Listing"])
		self.assertNotIn(self.keep_category, found["Category"])
		for email in (KEEP_SELLER, KEEP_BUYER, "Administrator"):
			self.assertNotIn(email, found["User"])
		self.assertTrue(all(not u.endswith("@demo.accreagemart.lk") for u in found["User"]))

	def test_apply_removes_the_test_rows_and_keeps_the_rest(self):
		cleanup.run(apply=True)

		self.assertFalse(frappe.db.exists("Order", self.test_order.name))
		self.assertFalse(frappe.db.exists("Order Offer", {"order": self.test_order.name}))
		self.assertFalse(frappe.db.exists("Listing", self.test_listing.name))
		self.assertFalse(frappe.db.exists("Seller Profile", SELLER_A))
		self.assertFalse(frappe.db.exists("User", SELLER_A))
		self.assertFalse(frappe.db.exists("User", BUYER_A))
		self.assertFalse(frappe.db.exists("Commodity", self.test_commodity))

		self.assertTrue(frappe.db.exists("Order", self.keep_order))
		self.assertTrue(frappe.db.exists("Listing", self.keep_listing))
		self.assertTrue(frappe.db.exists("Category", self.keep_category))
		self.assertTrue(frappe.db.exists("User", KEEP_SELLER))
		self.assertTrue(frappe.db.exists("User", KEEP_BUYER))

		# A second run finds nothing left.
		self.assertEqual(cleanup.find_test_data()["Order"], [])
		self.assertEqual(cleanup.find_test_data()["User"], [])
