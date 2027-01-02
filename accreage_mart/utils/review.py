"""Rules and payloads for order reviews and the conversations under them.

Two kinds of review share one DocType. A buyer's review of the seller is public. A seller's rating
of the buyer is private: only sellers who deal with that buyer, and staff, may see it, never the
buyer. Every platform user also carries the ``System Manager`` role, so the raw documents (which hold
the buyer's email, the sentiment label and moderation details) are readable by staff only, and
everyone else goes through the API payloads built here.
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Avg, Count
from frappe.utils import add_to_date, cint, flt, get_datetime, now_datetime

from accreage_mart.utils import listing as lu
from accreage_mart.utils import order as ou
from accreage_mart.utils.profile import get_account_status

BUYER_TO_SELLER = "buyer_to_seller"
SELLER_TO_BUYER = "seller_to_buyer"

PUBLIC = "Public"
HELD = "Held"
HIDDEN = "Hidden"

SIDE_BUYER = "Buyer"
SIDE_SELLER = "Seller"

COMMENT_MAX = 1000
PRIVATE_COMMENT_MAX = 500
REPLY_MAX = 500
REASON_MAX = 500
MAX_PHOTOS = 3
REVIEW_DAYS = 30
# Replies sent along with each public review; the rest are fetched on request.
PREVIEW_REPLIES = 2

REVIEW_FIELDS = (
	"name",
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
	"status",
	"hidden_reason",
	"conversation_locked",
)
REPLY_FIELDS = (
	"name",
	"review",
	"author",
	"author_side",
	"text",
	"status",
	"hidden_reason",
	"submitted_on",
)


def review_deadline_from(start):
	return add_to_date(get_datetime(start), days=REVIEW_DAYS)


# -- people ----------------------------------------------------------------------------------------


def is_active(user: str) -> bool:
	row = frappe.db.get_value("User", user, ["custom_account_status", "enabled"], as_dict=True)
	return bool(row) and get_account_status(row) == "active"


def require_active_user() -> str:
	"""The caller, who must be signed in with an account in good standing."""
	user = frappe.session.user
	if not user or user == "Guest":
		frappe.throw(_("Not authenticated."), frappe.AuthenticationError)
	if user != "Administrator" and not is_active(user):
		frappe.throw(
			_("Your account is suspended, so you can't review, reply or report."), frappe.PermissionError
		)
	return user


def public_names(buyers) -> dict[str, str]:
	"""``{user: "Hotel, Colombo"}`` - how each buyer is named in public. Never their business."""
	buyers = {b for b in buyers if b}
	if not buyers:
		return {}
	rows = frappe.get_all(
		"Buyer Profile",
		filters={"user": ["in", list(buyers)]},
		fields=["user", "buyer_type", "district"],
		ignore_permissions=True,
	)
	names = {row.user: ", ".join(part for part in (row.buyer_type, row.district) if part) for row in rows}
	return {buyer: names.get(buyer) or "Buyer" for buyer in buyers}


# -- payloads --------------------------------------------------------------------------------------


def _reply_payload(row, viewer: str | None, staff: bool) -> dict:
	data = {
		"name": row.name,
		"author_side": row.author_side,
		"text": row.text,
		"submitted_on": row.submitted_on,
		"status": row.status,
		"is_mine": bool(viewer) and row.author == viewer,
	}
	if data["is_mine"] or staff:
		data["hidden_reason"] = row.hidden_reason or None
	return data


def _visible_replies(viewer: str | None, staff: bool):
	"""The reply table and the condition that keeps held and hidden replies to author and staff."""
	reply = frappe.qb.DocType("Review Reply")
	if staff:
		return reply, None
	condition = reply.status == PUBLIC
	if viewer and viewer != "Guest":
		condition = condition | (reply.author == viewer)
	return reply, condition


def replies_of(review_names, viewer: str | None = None, staff: bool = False) -> dict[str, list[dict]]:
	"""Every reply ``viewer`` may see under each review, oldest first."""
	if not review_names:
		return {}
	reply, condition = _visible_replies(viewer, staff)
	query = (
		frappe.qb.from_(reply)
		.select(*[reply[field] for field in REPLY_FIELDS])
		.where(reply.review.isin(list(review_names)))
		.orderby(reply.submitted_on)
		.orderby(reply.name)
	)
	if condition is not None:
		query = query.where(condition)
	grouped: dict[str, list[dict]] = {}
	for row in query.run(as_dict=True):
		grouped.setdefault(row.review, []).append(_reply_payload(row, viewer, staff))
	return grouped


def _reply_previews(review_names) -> tuple[dict[str, list[dict]], dict[str, int]]:
	"""The first public replies under each review, and how many there are, in one query."""
	if not review_names:
		return {}, {}
	rows = frappe.db.sql(
		"""select * from (
			select name, review, author, author_side, text, status, hidden_reason, submitted_on,
				row_number() over (partition by review order by submitted_on, name) as position,
				count(*) over (partition by review) as total
			from `tabReview Reply`
			where review in %(reviews)s and status = 'Public'
		) numbered
		where position <= %(limit)s
		order by review, position""",
		{"reviews": tuple(review_names), "limit": PREVIEW_REPLIES},
		as_dict=True,
	)
	previews: dict[str, list[dict]] = {}
	totals: dict[str, int] = {}
	for row in rows:
		previews.setdefault(row.review, []).append(_reply_payload(row, None, False))
		totals[row.review] = cint(row.total)
	return previews, totals


def photos_of(review_names) -> dict[str, list[dict]]:
	if not review_names:
		return {}
	rows = frappe.get_all(
		"Order Review Photo",
		filters={"parent": ["in", list(review_names)], "parenttype": "Order Review"},
		fields=["name", "parent", "image"],
		order_by="idx asc",
		ignore_permissions=True,
	)
	grouped: dict[str, list[dict]] = {}
	for row in rows:
		grouped.setdefault(row.parent, []).append({"name": row.name, "url": row.image})
	return grouped


def _rating_payload(row) -> dict:
	return {
		"name": row.name,
		"rating": flt(row.rating, 2),
		"quality": cint(row.quality) or None,
		"communication": cint(row.communication) or None,
		"comment": row.comment or None,
		"submitted_on": row.submitted_on,
	}


def public_payloads(rows) -> list[dict]:
	"""Public buyer reviews as anyone may see them. An explicit list of fields: never the order
	number, the buyer's business or email, or the sentiment label."""
	names = [row.name for row in rows]
	authors = public_names(row.buyer for row in rows)
	photos = photos_of(names)
	previews, totals = _reply_previews(names)
	listings = listing_cards({row.listing for row in rows})
	return [
		{
			**_rating_payload(row),
			"author": authors[row.buyer],
			"photos": photos.get(row.name, []),
			"replies": previews.get(row.name, []),
			"reply_count": totals.get(row.name, 0),
			"conversation_locked": bool(row.conversation_locked),
			"listing": {
				"name": row.listing,
				"title": listings.get(row.listing, {}).get("title"),
				"available": listings.get(row.listing, {}).get("status") == lu.APPROVED,
			},
		}
		for row in rows
	]


def party_payload(row, viewer: str, photos=None, replies=None) -> dict:
	"""A review as the buyer or seller on its order sees it, with the whole conversation.
	Callers decide whether ``viewer`` may see it at all."""
	mine = viewer == (row.buyer if row.direction == BUYER_TO_SELLER else lu.seller_user_of(row.seller))
	photos = photos_of([row.name]) if photos is None else photos
	if replies is None:
		replies = replies_of([row.name], viewer) if row.direction == BUYER_TO_SELLER else {}
	return {
		**_rating_payload(row),
		"status": row.status,
		"hidden_reason": (row.hidden_reason or None) if mine else None,
		"photos": photos.get(row.name, []),
		"replies": replies.get(row.name, []),
		"conversation_locked": bool(row.conversation_locked),
		"is_mine": mine,
	}


def listing_cards(names) -> dict[str, dict]:
	"""``{listing: {"name", "title", "unit", "status", "cover_image"}}`` in two queries."""
	names = [name for name in names if name]
	if not names:
		return {}
	cards = {
		row.name: {**row, "cover_image": None}
		for row in frappe.get_all(
			"Listing",
			filters={"name": ["in", names]},
			fields=["name", "title", "unit", "status"],
			ignore_permissions=True,
		)
	}
	for row in frappe.get_all(
		"Listing Image",
		filters={"parent": ["in", names], "parenttype": "Listing"},
		fields=["parent", "image"],
		order_by="is_cover desc, idx asc",
		ignore_permissions=True,
	):
		if row.parent in cards and not cards[row.parent]["cover_image"]:
			cards[row.parent]["cover_image"] = row.image
	return cards


def rating_summary(filters: dict) -> dict:
	"""Averages over the public buyer reviews matching ``filters`` (listing or seller)."""
	review = frappe.qb.DocType("Order Review")
	query = (
		frappe.qb.from_(review)
		.select(
			Count(review.name).as_("total"),
			Avg(review.rating).as_("rating"),
			Avg(review.quality).as_("quality"),
			Avg(review.communication).as_("communication"),
		)
		.where(review.direction == BUYER_TO_SELLER)
		.where(review.status == PUBLIC)
	)
	for field, value in filters.items():
		query = query.where(review[field] == value)
	row = query.run(as_dict=True)[0]
	count = cint(row.total)
	return {
		"count": count,
		"rating": flt(row.rating, 2) if count else None,
		"quality": flt(row.quality, 2) if count else None,
		"communication": flt(row.communication, 2) if count else None,
	}


# -- the review box on an order page ---------------------------------------------------------------


def review_state(order, viewer: str) -> dict | None:
	"""What the buyer or seller on ``order`` can do about reviewing it, or None for staff and
	while the order isn't completed.

	``blocked``: why they can't (``suspended`` / ``deadline_passed``), or None. ``mine`` is what they
	already wrote. The seller also gets ``buyer_review`` once it is public; the buyer is never told
	that the seller rated them."""
	role = ou.viewer_role(order, viewer)
	if role not in (ou.BUYER, ou.SELLER) or order.get("status") != ou.COMPLETED:
		return None
	rows = {
		row.direction: row
		for row in frappe.get_all(
			"Order Review",
			filters={"order": order.get("name")},
			fields=list(REVIEW_FIELDS),
			ignore_permissions=True,
		)
	}
	own = rows.get(BUYER_TO_SELLER if role == ou.BUYER else SELLER_TO_BUYER)
	deadline = order.get("review_deadline")
	blocked = None
	if not is_active(viewer):
		blocked = "suspended"
	elif not deadline or now_datetime() > get_datetime(deadline):
		blocked = "deadline_passed"
	state = {
		"can_review": not own and not blocked,
		"blocked": None if own else blocked,
		"can_reply": is_active(viewer),
		"deadline": deadline,
		"mine": party_payload(own, viewer) if own else None,
		"public_name": public_names([viewer])[viewer] if role == ou.BUYER else None,
	}
	if role == ou.SELLER:
		theirs = rows.get(BUYER_TO_SELLER)
		shown = theirs and theirs.status == PUBLIC
		state["buyer_review"] = party_payload(theirs, viewer) if shown else None
	return state


# -- access hooks (see hooks.py) -------------------------------------------------------------------


def staff_only_has_permission(doc, ptype=None, user=None, debug=False):
	"""Order Review, Review Reply and Content Report: staff read, only the system writes."""
	user = user or frappe.session.user
	if ptype in ou.WRITE_PTYPES:
		return None if lu.can_system_write(user) else False
	return None if lu.is_staff_or_admin(user) else False


def staff_only_query_conditions(user=None, doctype=None):
	return "" if lu.is_staff_or_admin(user or frappe.session.user) else "1=0"
