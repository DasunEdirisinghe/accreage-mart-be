import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from accreage_mart.utils import listing as lu
from accreage_mart.utils import review as ru


class ReviewReply(Document):
	"""One message in the public conversation under a buyer's review. Written only through the
	API; the words never change afterwards, only whether staff show them."""

	def validate(self):
		if not lu.can_system_write():
			frappe.throw(_("Replies are written by the system only."), frappe.PermissionError)
		self.submitted_on = self.submitted_on or now_datetime()
		self.text = (self.text or "").strip()
		if not self.text:
			frappe.throw(_("Please write a reply."))
		if len(self.text) > ru.REPLY_MAX:
			frappe.throw(_("Please keep it under {0} characters.").format(ru.REPLY_MAX))
		before = None if self.is_new() else self.get_doc_before_save()
		if before:
			for field in ("review", "author", "author_side", "text", "submitted_on"):
				if self.get(field) != before.get(field):
					frappe.throw(_("A reply cannot be changed once it is posted."))

	def on_trash(self):
		frappe.throw(_("A reply cannot be deleted. Hide it instead."), frappe.PermissionError)
