import frappe
import frappe.client
from frappe.tests.utils import FrappeTestCase

from accreage_mart.api.auth import create_staff, register_buyer, register_seller


class TestRegistration(FrappeTestCase):
	def _cleanup(self, *emails):
		for email in emails:
			for doctype in ("Buyer Profile", "Seller Profile"):
				if frappe.db.exists(doctype, {"user": email}):
					frappe.delete_doc(doctype, email, force=True, ignore_permissions=True)
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=True, ignore_permissions=True)

	def test_register_buyer_creates_invited_user_and_profile(self):
		email = "reg.buyer@x.lk"
		self._cleanup(email)
		self.addCleanup(self._cleanup, email)

		res = register_buyer(
			full_name="Reg Buyer",
			business_name="Reg Hotels",
			email=email,
			mobile="0770000201",
			nic="198534000937",
			district="Colombo",
			buyer_type="Hotel",
		)
		self.assertTrue(res["ok"])

		user = frappe.get_doc("User", email)
		self.assertEqual(user.enabled, 0)
		self.assertEqual(user.custom_account_status, "invited")
		roles = frappe.get_roles(email)
		self.assertIn("Buyer", roles)
		self.assertIn("System Manager", roles)

		self.assertEqual(user.mobile_no, "+94770000201")
		self.assertEqual(user.phone, "+94770000201")

		profile = frappe.get_doc("Buyer Profile", {"user": email})
		self.assertEqual(profile.buyer_type, "Hotel")
		self.assertEqual(profile.verified, 0)

	def test_register_buyer_rejects_bad_buyer_type(self):
		email = "reg.buyer2@x.lk"
		self._cleanup(email)
		self.addCleanup(self._cleanup, email)
		with self.assertRaises(frappe.ValidationError):
			register_buyer(
				full_name="X",
				business_name="Y",
				email=email,
				mobile="0770000202",
				nic="198534000937",
				district="Colombo",
				buyer_type="Airline",
			)

	def test_register_rejects_invalid_phone_numbers(self):
		email = "reg.phone@x.lk"
		self._cleanup(email)
		self.addCleanup(self._cleanup, email)
		fields = {
			"full_name": "P",
			"business_name": "P Co",
			"email": email,
			"district": "Colombo",
			"nic": "198534000937",
		}

		for mobile in ("", "077 111 2222", "077-111-2222", "771112222", "94771112222", "0000000000"):
			with self.subTest(mobile=mobile):
				with self.assertRaises(frappe.ValidationError):
					register_buyer(**fields, mobile=mobile, buyer_type="Hotel")
				with self.assertRaises(frappe.ValidationError):
					register_seller(**fields, mobile=mobile)
		self.assertFalse(frappe.db.exists("User", email))

	def test_register_accepts_the_plus_94_form(self):
		email = "reg.phone94@x.lk"
		self._cleanup(email)
		self.addCleanup(self._cleanup, email)

		register_seller(
			full_name="P", business_name="P Co", email=email, mobile="+94110000206", nic="198534000937", district="Colombo"
		)
		self.assertEqual(frappe.db.get_value("User", email, "mobile_no"), "+94110000206")

	def test_register_rejects_a_missing_or_badly_shaped_nic(self):
		email = "reg.nic@x.lk"
		self._cleanup(email)
		self.addCleanup(self._cleanup, email)
		fields = {
			"full_name": "N",
			"business_name": "N Co",
			"email": email,
			"mobile": "0770000207",
			"district": "Colombo",
		}

		for nic in ("", "853400937", "85340093V", "853400937A", "19853400093", "1985340009370", "85340 0937V"):
			with self.subTest(nic=nic):
				with self.assertRaises(frappe.ValidationError):
					register_buyer(**fields, nic=nic, buyer_type="Hotel")
				with self.assertRaises(frappe.ValidationError):
					register_seller(**fields, nic=nic)
		self.assertFalse(frappe.db.exists("User", email))

	def test_register_saves_both_nic_formats(self):
		buyer, seller = "reg.nicold@x.lk", "reg.nicnew@x.lk"
		self._cleanup(buyer, seller)
		self.addCleanup(self._cleanup, buyer, seller)
		fields = {"full_name": "N", "business_name": "N Co", "district": "Colombo"}

		register_buyer(**fields, email=buyer, mobile="0770000208", buyer_type="Hotel", nic="853400937v")
		register_seller(**fields, email=seller, mobile="0770000209", nic="198534000937")

		self.assertEqual(frappe.db.get_value("Buyer Profile", buyer, "nic"), "853400937V")
		self.assertEqual(frappe.db.get_value("Seller Profile", seller, "nic"), "198534000937")

	def test_nic_is_readable_by_staff_only(self):
		buyer, seller, staff = "reg.nicpb@x.lk", "reg.nicps@x.lk", "reg.nicstaff@x.lk"
		self._cleanup(buyer, seller, staff)
		self.addCleanup(self._cleanup, buyer, seller, staff)
		self.addCleanup(frappe.set_user, "Administrator")
		fields = {"full_name": "N", "business_name": "N Co", "district": "Colombo", "nic": "198534000937"}
		register_buyer(**fields, email=buyer, mobile="0770000210", buyer_type="Hotel")
		register_seller(**fields, email=seller, mobile="0770000211")
		create_staff(full_name="Nic Staff", email=staff, role="Staff")

		for member, doctype in ((buyer, "Buyer Profile"), (seller, "Seller Profile")):
			with self.subTest(doctype=doctype):
				frappe.set_user(member)
				self.assertIsNone(frappe.client.get(doctype, member).get("nic"))
				rows = frappe.get_list(doctype, filters={"name": member}, fields=["name", "nic"])
				self.assertIsNone(rows[0].get("nic"))

				frappe.set_user(staff)
				self.assertEqual(frappe.client.get(doctype, member).get("nic"), "198534000937")

	def test_register_rejects_a_number_another_account_uses(self):
		first, second = "reg.taken@x.lk", "reg.taken2@x.lk"
		self._cleanup(first, second)
		self.addCleanup(self._cleanup, first, second)
		fields = {"full_name": "T", "business_name": "T Co", "district": "Colombo", "nic": "200012345678"}

		register_seller(**fields, email=first, mobile="0770000207")
		with self.assertRaisesRegex(frappe.ValidationError, "already used"):
			register_seller(**fields, email=second, mobile="+94770000207")
		self.assertFalse(frappe.db.exists("User", second))

	def test_duplicate_active_email_rejected(self):
		email = "reg.dup@x.lk"
		self._cleanup(email)
		self.addCleanup(self._cleanup, email)

		register_buyer(
			full_name="Dup",
			business_name="Dup Co",
			email=email,
			mobile="0770000203",
			nic="198534000937",
			district="Colombo",
			buyer_type="Hotel",
		)
		frappe.db.set_value("User", email, {"enabled": 1, "custom_account_status": "active"})

		with self.assertRaises(frappe.DuplicateEntryError):
			register_seller(
				full_name="Dup", business_name="Dup Co", email=email, mobile="0770000203", nic="198534000937", district="Colombo"
			)

	def test_duplicate_invited_email_resends_without_error(self):
		email = "reg.inv@x.lk"
		self._cleanup(email)
		self.addCleanup(self._cleanup, email)

		register_buyer(
			full_name="Inv",
			business_name="Inv Co",
			email=email,
			mobile="0770000204",
			nic="198534000937",
			district="Colombo",
			buyer_type="Hotel",
		)
		res = register_buyer(
			full_name="Inv",
			business_name="Inv Co",
			email=email,
			mobile="0770000204",
			nic="198534000937",
			district="Colombo",
			buyer_type="Hotel",
		)
		self.assertTrue(res["ok"])

	def test_register_seller_profile_defaults(self):
		email = "reg.seller@x.lk"
		self._cleanup(email)
		self.addCleanup(self._cleanup, email)

		register_seller(
			full_name="Reg Seller",
			business_name="Reg Farms",
			email=email,
			mobile="0770000205",
			nic="198534000937",
			district="Kandy",
			description="A demo farm.",
		)
		profile = frappe.get_doc("Seller Profile", {"user": email})
		self.assertEqual(profile.verified, 0)
		self.assertEqual(profile.trust_score, 0)

	def test_create_staff_requires_admin(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				create_staff(full_name="S", email="staff.x@x.lk", role="Staff")
		finally:
			frappe.set_user("Administrator")

	def test_create_staff_as_admin(self):
		email = "new.staff@x.lk"
		self._cleanup(email)
		self.addCleanup(self._cleanup, email)
		frappe.set_user("Administrator")

		res = create_staff(full_name="New Staff", email=email, role="Staff")
		self.assertEqual(res["email"], email)
		self.assertIn("Staff", frappe.get_roles(email))
		self.assertEqual(frappe.db.get_value("User", email, "custom_account_status"), "invited")
