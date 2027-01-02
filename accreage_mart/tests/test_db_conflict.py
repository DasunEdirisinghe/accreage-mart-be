"""Two requests writing the same rows at once: the write is run again, never lost or doubled."""

import threading
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from accreage_mart.api import orders as api
from accreage_mart.tests.order_fixtures import (
	BUYER_A,
	BUYER_B,
	SELLER_A,
	STAFF,
	USERS,
	make_confirmed_order,
	purge_orders,
	set_bank_details,
	setup_world,
)
from accreage_mart.utils import db_conflict
from accreage_mart.utils.db_conflict import retry_on_conflict, savepoint


class TestRetryOnConflict(FrappeTestCase):
	def setUp(self):
		sleep = patch.object(db_conflict.time, "sleep")
		sleep.start()
		self.addCleanup(sleep.stop)

	def test_runs_again_until_it_succeeds(self):
		calls = []

		@retry_on_conflict
		def write(value):
			calls.append(value)
			if len(calls) < 3:
				raise frappe.QueryDeadlockError
			return value * 2

		self.assertEqual(write(4), 8)
		self.assertEqual(calls, [4, 4, 4])

	def test_other_errors_are_not_retried(self):
		calls = []

		@retry_on_conflict
		def write():
			calls.append(1)
			frappe.throw("No")

		self.assertRaises(frappe.ValidationError, write)
		self.assertEqual(len(calls), 1)

	def test_gives_up_with_a_plain_message(self):
		calls = []

		@retry_on_conflict
		def write():
			calls.append(1)
			raise frappe.QueryDeadlockError

		with patch.object(frappe, "log_error"):
			self.assertRaisesRegex(frappe.ValidationError, "Please try again", write)
		self.assertEqual(len(calls), db_conflict.MAX_ATTEMPTS)

	def test_never_runs_again_after_something_was_saved(self):
		calls = []

		@retry_on_conflict
		def write():
			calls.append(1)
			frappe.db.commit()
			raise frappe.QueryDeadlockError

		self.assertRaises(frappe.QueryDeadlockError, write)
		self.assertEqual(len(calls), 1)

	def test_savepoint_keeps_the_conflict_error(self):
		with self.assertRaises(frappe.QueryDeadlockError):
			with savepoint("conflict_test"):
				frappe.db.rollback()  # the database drops the transaction and its savepoints
				raise frappe.QueryDeadlockError


class TestSimultaneousOrders(FrappeTestCase):
	def setUp(self):
		setup_world(self)
		set_bank_details(self.seller)
		frappe.db.commit()

	def tearDown(self):
		frappe.set_user("Administrator")
		purge_orders(*USERS)
		frappe.db.commit()

	def at_once(self, *jobs) -> list:
		"""Run each ``(user, function)`` in its own thread and database connection, all released
		together. Returns each result, or the error it raised."""
		site = frappe.local.site
		barrier = threading.Barrier(len(jobs))
		results = [None] * len(jobs)

		def run(index, user, job):
			frappe.init(site=site)
			frappe.connect()
			frappe.flags.in_test = True
			try:
				frappe.set_user(user)
				barrier.wait(timeout=20)
				results[index] = job()
			except Exception as error:
				results[index] = error
			finally:
				frappe.db.rollback()
				frappe.destroy()

		threads = [threading.Thread(target=run, args=(i, *job)) for i, job in enumerate(jobs)]
		for thread in threads:
			thread.start()
		for thread in threads:
			thread.join(timeout=60)
		frappe.db.rollback()  # a fresh snapshot, so this connection sees what the threads saved
		return results

	def test_every_buyer_gets_an_order(self):
		listing = self.listing.name
		buyers = [BUYER_A, BUYER_B] * 3
		results = self.at_once(*[(buyer, lambda: api.place_order(listing, 10)["name"]) for buyer in buyers])
		self.assertFalse([r for r in results if isinstance(r, Exception)], results)
		self.assertEqual(len(set(results)), 6)
		self.assertEqual(frappe.db.count("Order", {"listing": listing}), 6)

	def test_only_one_of_two_cancellations_wins_and_the_other_is_told_why(self):
		order = make_confirmed_order(self.listing, BUYER_A).name
		frappe.db.commit()
		results = self.at_once(
			(SELLER_A, lambda: api.cancel_order(order, "No stock")["status"]),
			(STAFF, lambda: api.cancel_order(order, "Asked by phone", "none")["status"]),
		)
		errors = [r for r in results if isinstance(r, Exception)]
		self.assertEqual(results.count("cancelled"), 1, results)
		self.assertEqual(len(errors), 1)
		self.assertIsInstance(errors[0], frappe.ValidationError)
