"""Prepare orders made before reviews existed: completed ones can be reviewed for the usual time
from now, cancelled ones blame nobody, and every seller's figures are worked out from real orders."""

import frappe
from frappe.utils import now_datetime

from accreage_mart.utils.review import review_deadline_from
from accreage_mart.utils.seller_stats import update_seller_stats


def execute():
	order = frappe.qb.DocType("Order")
	(
		frappe.qb.update(order)
		.set(order.review_deadline, review_deadline_from(now_datetime()))
		.where(order.status == "completed")
		.where(order.review_deadline.isnull())
	).run()
	(
		frappe.qb.update(order)
		.set(order.cancel_fault, "none")
		.where(order.status == "cancelled")
		.where(order.cancel_fault.isnull() | (order.cancel_fault == ""))
	).run()
	frappe.db.commit()
	for seller in frappe.get_all("Seller Profile", pluck="name"):
		update_seller_stats(seller)
