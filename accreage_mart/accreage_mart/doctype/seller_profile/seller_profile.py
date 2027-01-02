from frappe.model.document import Document

from accreage_mart.utils.seller_stats import keep_saved_stats


class SellerProfile(Document):
	def validate(self):
		# Every platform user can write profiles through the desk API, so the score is never
		# taken from what was sent in.
		keep_saved_stats(self)
