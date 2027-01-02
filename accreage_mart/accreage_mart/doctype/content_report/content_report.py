import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from accreage_mart.utils import listing as lu


class ContentReport(Document):
	"""Someone telling staff about a problem with a review, a reply, a listing or an order.
	Written only through the API. Staff add their decision; the report itself never changes."""

	def validate(self):
		if not lu.can_system_write():
			frappe.throw(_("Reports are written by the system only."), frappe.PermissionError)
		self.submitted_on = self.submitted_on or now_datetime()
		before = None if self.is_new() else self.get_doc_before_save()
		if before:
			for field in ("item_type", "item", "reporter", "reason", "details", "submitted_on"):
				if self.get(field) != before.get(field):
					frappe.throw(_("A report cannot be changed once it is sent."))

	def on_trash(self):
		frappe.throw(_("A report cannot be deleted."), frappe.PermissionError)
