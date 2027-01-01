"""Handling for two requests that write the same rows at the same moment.

MariaDB answers the slower request with a deadlock error, or with "Record has changed since last
read" when snapshot isolation is on. Either way it has already thrown away that request's whole
transaction, so nothing was saved and running the request again from the start is safe.
"""

import random
import time
from contextlib import contextmanager
from functools import wraps

import frappe
from frappe import _

MAX_ATTEMPTS = 8
BASE_DELAY_SECONDS = 0.02
MAX_DELAY_SECONDS = 0.3


def retry_on_conflict(fn):
	"""Run ``fn`` again from the start when the database drops its transaction because another
	request changed the same rows first. Everything ``fn`` reads and checks is read and checked
	again, so the second person to act gets the normal message (e.g. "Already reviewed").

	``fn`` must begin its own unit of work: the retry rolls back everything uncommitted. Once ``fn``
	has committed something it is never run again, so nothing can be saved twice."""

	@wraps(fn)
	def wrapper(*args, **kwargs):
		for attempt in range(1, MAX_ATTEMPTS + 1):
			committed = []
			frappe.db.after_commit.add(lambda committed=committed: committed.append(True))
			try:
				return fn(*args, **kwargs)
			except frappe.QueryDeadlockError:
				frappe.db.rollback()
				if committed:
					raise
				if attempt == MAX_ATTEMPTS:
					frappe.log_error(title=f"{fn.__name__} gave up after {MAX_ATTEMPTS} attempts")
					frappe.throw(_("Someone else was updating this at the same moment. Please try again."))
				frappe.clear_messages()
				# A random wait, so the requests that collided don't collide again.
				time.sleep(random.uniform(0, min(BASE_DELAY_SECONDS * 2**attempt, MAX_DELAY_SECONDS)))

	return wrapper


@contextmanager
def savepoint(name: str):
	"""Undo the wrapped writes on any error. After a write conflict the database has already
	dropped the transaction and the savepoint with it; rolling back to it would only replace the
	real error with "SAVEPOINT does not exist"."""
	frappe.db.savepoint(name)
	try:
		yield
	except frappe.QueryDeadlockError:
		raise
	except Exception:
		frappe.db.rollback(save_point=name)
		raise
