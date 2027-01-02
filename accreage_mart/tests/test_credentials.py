import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils.password import check_password

from accreage_mart.api.auth import (
	account_hint,
	check_reset_key,
	request_password_reset,
	resend_activation,
	set_account_status,
	set_password,
)
from accreage_mart.utils.credentials import consume_key, validate_password_policy
from accreage_mart.utils.profile import create_platform_user

INVITEE = "credflow.test@accreagemart.lk"


class TestCredentials(FrappeTestCase):
	def setUp(self):
		for email in (INVITEE,):
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=True, ignore_permissions=True)
		create_platform_user(email=INVITEE, full_name="Cred Flow", role="Buyer")

	def tearDown(self):
		if frappe.db.exists("User", INVITEE):
			frappe.delete_doc("User", INVITEE, force=True, ignore_permissions=True)

	def _issue_key(self) -> str:
		res = request_password_reset(INVITEE)
		self.assertTrue(res["ok"])
		# Delivery mechanism (email vs dev_link) depends on site SMTP config; the
		# key itself always lands on the User doc.
		key = frappe.db.get_value("User", INVITEE, "reset_password_key")
		self.assertTrue(key)
		return key

	def test_request_reset_is_generic_for_unknown_email(self):
		res = request_password_reset("nobody@nowhere.lk")
		self.assertEqual(res, {"ok": True})

	def test_set_password_activates_the_account(self):
		key = self._issue_key()
		out = set_password(key, "Harvest2026")
		self.assertEqual(out["email"], INVITEE)

		user = frappe.get_doc("User", INVITEE)
		self.assertEqual(user.enabled, 1)
		self.assertEqual(user.custom_account_status, "active")
		self.assertFalse(user.reset_password_key)

	def test_key_is_single_use(self):
		key = self._issue_key()
		set_password(key, "Harvest2026")
		with self.assertRaises(frappe.ValidationError):
			set_password(key, "Harvest2026")

	def test_password_policy(self):
		with self.assertRaises(frappe.ValidationError):
			validate_password_policy("Har2", INVITEE)  # too short
		with self.assertRaises(frappe.ValidationError):
			validate_password_policy("abcdefgh", INVITEE)  # no number
		with self.assertRaises(frappe.ValidationError):
			validate_password_policy("12345678", INVITEE)  # no letter
		with self.assertRaises(frappe.ValidationError):
			validate_password_policy("credflow.test", INVITEE)  # equals local part
		validate_password_policy("Harvest2026", INVITEE)  # fine

	def test_resend_activation_only_for_invited(self):
		res = resend_activation(INVITEE)
		self.assertTrue(res["ok"])
		key = frappe.db.get_value("User", INVITEE, "reset_password_key")
		self.assertTrue(key)

		# Activate, then resend should be a no-op that issues no new key.
		set_password(key, "Harvest2026")
		frappe.db.set_value("User", INVITEE, "reset_password_key", "")
		resend_activation(INVITEE)
		self.assertFalse(frappe.db.get_value("User", INVITEE, "reset_password_key"))

	def test_consume_key_rejects_unknown_key(self):
		with self.assertRaises(frappe.ValidationError):
			consume_key("not-a-real-key", "Harvest2026")

	def test_check_reset_key(self):
		key = self._issue_key()
		self.assertTrue(check_reset_key(key)["valid"])
		self.assertFalse(check_reset_key("garbage")["valid"])
		set_password(key, "Harvest2026")
		self.assertFalse(check_reset_key(key)["valid"])  # consumed

	def test_account_hint_only_flags_invited(self):
		self.assertEqual(account_hint(INVITEE), {"invited": True})
		self.assertEqual(account_hint("nobody@nowhere.lk"), {})

		key = frappe.db.get_value("User", INVITEE, "reset_password_key") or self._issue_key()
		set_password(key, "Harvest2026")
		self.assertEqual(account_hint(INVITEE), {})  # now active

	def _activate(self):
		set_password(self._issue_key(), "Harvest2026")

	def _account(self):
		return frappe.db.get_value(
			"User", INVITEE, ["enabled", "custom_account_status", "reset_password_key"], as_dict=True
		)

	def test_an_active_account_can_reset_its_password(self):
		self._activate()
		set_password(self._issue_key(), "Monsoon2027")
		check_password(INVITEE, "Monsoon2027")
		account = self._account()
		self.assertEqual((account.enabled, account.custom_account_status), (1, "active"))
		self.assertFalse(account.reset_password_key)

	def test_a_blocked_account_gets_no_reset_link(self):
		self._activate()
		for status in ("suspended", "deactivated"):
			with self.subTest(status=status):
				set_account_status(INVITEE, status)
				# Same answer as for an unknown address, so the status is not revealed.
				self.assertEqual(request_password_reset(INVITEE), {"ok": True})
				self.assertFalse(self._account().reset_password_key)

	def test_blocking_an_account_cancels_a_link_already_sent(self):
		self._activate()
		for status in ("suspended", "deactivated"):
			with self.subTest(status=status):
				set_account_status(INVITEE, "active")
				key = self._issue_key()
				set_account_status(INVITEE, status)
				self.assertFalse(check_reset_key(key)["valid"])
				with self.assertRaises(frappe.ValidationError):
					set_password(key, "Monsoon2027")
				account = self._account()
				self.assertEqual((account.enabled, account.custom_account_status), (0, status))

	def test_a_key_still_stored_on_a_blocked_account_does_not_work(self):
		"""Accounts blocked before keys were cleared, or edited directly, may still hold one."""
		self._activate()
		for status, enabled in (("suspended", 0), ("deactivated", 0), ("suspended", 1), ("active", 0)):
			with self.subTest(status=status, enabled=enabled):
				frappe.db.set_value("User", INVITEE, {"custom_account_status": "active", "enabled": 1})
				key = self._issue_key()
				frappe.db.set_value("User", INVITEE, {"custom_account_status": status, "enabled": enabled})
				self.assertFalse(check_reset_key(key)["valid"])
				with self.assertRaises(frappe.ValidationError):
					set_password(key, "Monsoon2027")
				check_password(INVITEE, "Harvest2026")  # the old password is untouched
				account = self._account()
				self.assertEqual((account.enabled, account.custom_account_status), (enabled, status))
