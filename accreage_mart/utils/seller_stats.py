"""The figures shown about a seller: trust score, reviews, fulfilled orders and sales.

They are always recalculated from the saved reviews and orders, never added to, so running the
calculation twice (or after a missed run) still gives the right answer.
"""

import frappe
from frappe.query_builder import Case
from frappe.query_builder.functions import Avg, Count, Sum
from frappe.utils import cint, flt

from accreage_mart.utils.db_conflict import retry_on_conflict

REVIEW_WEIGHT = 0.7
FULFILMENT_WEIGHT = 0.3
MAX_SCORE = 5
# Below this many public reviews a seller is shown as new, without a score.
MIN_REVIEWS_FOR_SCORE = 3

STAT_FIELDS = (
	"trust_score",
	"average_rating",
	"review_count",
	"fulfilled_count",
	"unfulfilled_count",
	"total_sales",
)


def trust_score(average_rating: float, review_count: int, fulfilled: int, unfulfilled: int) -> float:
	"""70% average review and 30% share of orders fulfilled, out of 5. 0 while the seller is new."""
	if review_count < MIN_REVIEWS_FOR_SCORE:
		return 0.0
	total = fulfilled + unfulfilled
	if not total:
		return flt(average_rating, 2)
	return flt(REVIEW_WEIGHT * average_rating + FULFILMENT_WEIGHT * MAX_SCORE * fulfilled / total, 2)


def compute_seller_stats(seller: str) -> dict:
	"""An order staff found was never delivered counts as not fulfilled, once, even if it was
	completed later."""
	review = frappe.qb.DocType("Order Review")
	reviews = (
		frappe.qb.from_(review)
		.select(Count(review.name).as_("total"), Avg(review.rating).as_("average"))
		.where(review.seller == seller)
		.where(review.direction == "buyer_to_seller")
		.where(review.status == "Public")
	).run(as_dict=True)[0]

	order = frappe.qb.DocType("Order")
	completed = order.status == "completed"
	undelivered = order.undelivered_upheld == 1
	seller_cancelled = (order.status == "cancelled") & (order.cancel_fault == "seller")
	orders = (
		frappe.qb.from_(order)
		.select(
			Sum(Case().when(completed & (order.undelivered_upheld == 0), 1).else_(0)).as_("fulfilled"),
			Sum(Case().when(undelivered | seller_cancelled, 1).else_(0)).as_("unfulfilled"),
			Sum(Case().when(completed, order.total_price).else_(0)).as_("sales"),
		)
		.where(order.seller == seller)
	).run(as_dict=True)[0]

	review_count = cint(reviews.total)
	average = flt(reviews.average)
	fulfilled, unfulfilled = cint(orders.fulfilled), cint(orders.unfulfilled)
	return {
		"trust_score": trust_score(average, review_count, fulfilled, unfulfilled),
		"average_rating": flt(average, 2),
		"review_count": review_count,
		"fulfilled_count": fulfilled,
		"unfulfilled_count": unfulfilled,
		"total_sales": flt(orders.sales),
	}


@retry_on_conflict
def update_seller_stats(seller: str) -> None:
	"""Recalculate and save one seller's figures. Commits.

	Must start its own transaction: the profile row is locked before anything is read, so of two
	runs at once the second one sees everything the first one saw."""
	if not frappe.db.get_value("Seller Profile", seller, "name", for_update=True):
		frappe.db.commit()
		return
	frappe.db.set_value("Seller Profile", seller, compute_seller_stats(seller), update_modified=False)
	frappe.db.commit()


def refresh_seller_stats(seller: str) -> None:
	"""``update_seller_stats`` for use after an order or review was saved and committed. A failure
	is logged, never raised: the order or review stands either way."""
	try:
		update_seller_stats(seller)
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="Seller figures could not be updated")


def keep_saved_stats(doc) -> None:
	"""Put the saved figures back on a Seller Profile that is being saved."""
	saved = None
	if not doc.is_new():
		saved = frappe.db.get_value("Seller Profile", doc.name, STAT_FIELDS, as_dict=True)
	for field in STAT_FIELDS:
		doc.set(field, (saved or {}).get(field) or 0)


def seller_score(row) -> dict:
	"""What everyone may see of a seller's score, from a Seller Profile row with STAT_FIELDS."""
	count = cint(row.get("review_count"))
	is_new = count < MIN_REVIEWS_FOR_SCORE
	fulfilled, unfulfilled = cint(row.get("fulfilled_count")), cint(row.get("unfulfilled_count"))
	total = fulfilled + unfulfilled
	return {
		"is_new_seller": is_new,
		"trust_score": None if is_new else flt(row.get("trust_score"), 2),
		"average_rating": None if is_new else flt(row.get("average_rating"), 2),
		"review_count": count,
		"fulfilled_count": fulfilled,
		"unfulfilled_count": unfulfilled,
		"fulfilled_percent": round(100 * fulfilled / total) if total else None,
	}
