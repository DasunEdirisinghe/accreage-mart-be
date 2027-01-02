import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, now_datetime

from accreage_mart.utils import listing as lu
from accreage_mart.utils import review as ru

FIXED_FIELDS = (
	"order",
	"direction",
	"listing",
	"seller",
	"buyer",
	"submitted_on",
	"quality",
	"communication",
	"rating",
	"comment",
)


class OrderReview(Document):
	"""One side's rating of a completed order: the buyer's public review of the seller, or the
	seller's private rating of the buyer. Written only through the API. What was said never
	changes afterwards; only its moderation state does."""

	def validate(self):
		if not lu.can_system_write():
			frappe.throw(_("Reviews are written by the system only."), frappe.PermissionError)
		self.submitted_on = self.submitted_on or now_datetime()
		self._check_rating()
		self._check_comment()
		if len(self.photos) > ru.MAX_PHOTOS:
			frappe.throw(_("A review can have at most {0} photos.").format(ru.MAX_PHOTOS))
		before = None if self.is_new() else self.get_doc_before_save()
		if before:
			for field in FIXED_FIELDS:
				if self.get(field) != before.get(field):
					frappe.throw(_("A review cannot be changed once it is posted."))

	def _check_rating(self):
		if self.direction == ru.BUYER_TO_SELLER:
			for field, label in (("quality", _("product quality")), ("communication", _("communication"))):
				if not 1 <= cint(self.get(field)) <= 5:
					frappe.throw(_("Rate {0} from 1 to 5 stars.").format(label))
			self.rating = (cint(self.quality) + cint(self.communication)) / 2
			return
		if not 1 <= flt(self.rating) <= 5 or flt(self.rating) != cint(self.rating):
			frappe.throw(_("Rate the buyer from 1 to 5 stars."))

	def _check_comment(self):
		self.comment = (self.comment or "").strip()
		limit = ru.COMMENT_MAX if self.direction == ru.BUYER_TO_SELLER else ru.PRIVATE_COMMENT_MAX
		if self.direction == ru.BUYER_TO_SELLER and not self.comment:
			frappe.throw(_("Please write a few words about the order."))
		if len(self.comment) > limit:
			frappe.throw(_("Please keep it under {0} characters.").format(limit))

	def on_trash(self):
		frappe.throw(_("A review cannot be deleted. Hide it instead."), frappe.PermissionError)


def on_doctype_update():
	# "order" is a reserved word in SQL and add_unique doesn't quote the columns itself.
	frappe.db.add_unique("Order Review", ["`order`", "direction"], constraint_name="unique_order_direction")
