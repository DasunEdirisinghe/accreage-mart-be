"""Whitelisted endpoints for writing and reading reviews.

Referenced from the frontend as ``accreage_mart.api.reviews.<fn>``.

Guard matrix
------------
=======================  ====================  ================================================
Endpoint                 Caller                Notes
=======================  ====================  ================================================
submit_buyer_review      the order's buyer     completed order, within its review deadline, once
submit_seller_rating     the order's seller    same; private to sellers and staff
add_reply                the review's buyer    public review, conversation not locked
                         or seller
upload_review_photo      active buyer          multipart field ``file``; metadata is removed
discard_review_photo     the uploader          only while the photo is not on a review
list_my_reviews          buyer                 own reviews in any state, and orders waiting for one
get_buyer_reputation     the order's seller,   private ratings other sellers left for this buyer
                         staff
list_listing_reviews     anyone (guest)        public reviews of one listing
list_seller_reviews      anyone (guest)        public reviews of one seller, by public id
list_review_replies      anyone (guest)        every public reply under one public review
=======================  ====================  ================================================

Text that matches the bad-word list is saved as held: only its author and staff see it, it isn't
scored and nobody is notified until staff approve it. Nothing can be edited or deleted.
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Avg, Count
from frappe.utils import cint, flt, get_datetime, now_datetime

from accreage_mart.api import marketplace as mk
from accreage_mart.api import orders as oa
from accreage_mart.utils import listing as lu
from accreage_mart.utils import listing_images as images
from accreage_mart.utils import order as ou
from accreage_mart.utils import review as ru
from accreage_mart.utils import review_notify, review_photos
from accreage_mart.utils.db_conflict import retry_on_conflict
from accreage_mart.utils.review_sentiment import queue_label
from accreage_mart.utils.review_text import find_bad_words
from accreage_mart.utils.seller_stats import refresh_seller_stats

DEFAULT_PAGE_SIZE = 10
MAX_WAITING = 50
REPUTATION_COMMENTS = 5

SORTS = {
	"newest": "submitted_on desc, name desc",
	"highest": "rating desc, submitted_on desc, name desc",
	"lowest": "rating asc, submitted_on desc, name desc",
}


# -- writing ---------------------------------------------------------------------------------------


def _reviewable_order(order: str, role: str, direction: str, refusal: str):
	"""The locked order, once it is certain that the caller may rate it now."""
	ru.require_active_user()
	doc = oa._lock_order(order)
	oa._actor(doc, (role,), refusal)
	if doc.status != ou.COMPLETED:
		frappe.throw(_("You can review an order once it is completed."))
	# The order row is locked, so of two submissions at once the second one sees the first. A
	# locking read, because a plain one could answer from before the wait.
	if frappe.db.get_value(
		"Order Review", {"order": doc.name, "direction": direction}, "name", for_update=True
	):
		frappe.throw(_("You have already reviewed this order."), frappe.DuplicateEntryError)
	if not doc.review_deadline or now_datetime() > get_datetime(doc.review_deadline):
		frappe.throw(_("The time to review this order has passed."))
	return doc


def _save_review(order, direction: str, comment: str | None, **values):
	matched = find_bad_words(comment)
	return frappe.get_doc(
		{
			"doctype": "Order Review",
			"order": order.name,
			"direction": direction,
			"listing": order.listing,
			"seller": order.seller,
			"buyer": order.buyer,
			"comment": comment,
			"status": ru.HELD if matched else ru.PUBLIC,
			"matched_words": "\n".join(matched),
			**values,
		}
	).insert(ignore_permissions=True)


def _stars(value) -> int:
	"""Whole stars only: "4.5" is refused rather than rounded."""
	number = flt(value)
	return cint(number) if number == cint(number) else 0


def _state(order_name: str) -> dict:
	return ru.review_state(frappe.get_doc("Order", order_name), frappe.session.user)


@frappe.whitelist(methods=["POST"])
@retry_on_conflict
def submit_buyer_review(
	order: str, quality: int, communication: int, comment: str, photos: list | str | None = None
) -> dict:
	"""The buyer's public review of the seller. ``photos``: URLs from ``upload_review_photo``.
	Returns the order's new review state."""
	doc = _reviewable_order(
		order, ou.BUYER, ru.BUYER_TO_SELLER, _("Only the buyer can review the seller on this order.")
	)
	urls = [str(url) for url in (frappe.parse_json(photos) if photos else []) or []]
	files = review_photos.own_uploads(urls, frappe.session.user)
	with oa._atomic("submit_buyer_review"):
		review = _save_review(
			doc,
			ru.BUYER_TO_SELLER,
			comment,
			quality=_stars(quality),
			communication=_stars(communication),
			photos=[{"image": file.file_url} for file in files],
		)
		review_photos.attach(files, review.name)
	if review.status == ru.PUBLIC:
		refresh_seller_stats(review.seller)
		review_notify.review_published(review)
	queue_label(review.name)
	return _state(doc.name)


@frappe.whitelist(methods=["POST"])
@retry_on_conflict
def submit_seller_rating(order: str, rating: int, comment: str | None = None) -> dict:
	"""The seller's private rating of the buyer. Returns the order's new review state."""
	doc = _reviewable_order(
		order, ou.SELLER, ru.SELLER_TO_BUYER, _("Only the seller can rate the buyer on this order.")
	)
	with oa._atomic("submit_seller_rating"):
		_save_review(doc, ru.SELLER_TO_BUYER, comment, rating=_stars(rating))
	return _state(doc.name)


@frappe.whitelist(methods=["POST"])
@retry_on_conflict
def add_reply(review: str, text: str) -> list[dict]:
	"""Reply under a buyer's public review, as its buyer or its seller. Returns the conversation
	as the caller sees it."""
	user = ru.require_active_user()
	if not review or not frappe.db.exists("Order Review", review):
		frappe.throw(_("Review not found."), frappe.DoesNotExistError)
	doc = frappe.get_doc("Order Review", review, for_update=True)
	if doc.direction != ru.BUYER_TO_SELLER or doc.status != ru.PUBLIC:
		frappe.throw(_("Review not found."), frappe.DoesNotExistError)
	if user == doc.buyer:
		side = ru.SIDE_BUYER
	elif lu.owns_listing(doc.seller, user):
		side = ru.SIDE_SELLER
	else:
		frappe.throw(_("Only the buyer and the seller can reply to this review."), frappe.PermissionError)
	if doc.conversation_locked:
		frappe.throw(_("Staff have closed this conversation. No new replies can be added."))
	matched = find_bad_words(text)
	with oa._atomic("add_reply"):
		reply = frappe.get_doc(
			{
				"doctype": "Review Reply",
				"review": doc.name,
				"author": user,
				"author_side": side,
				"text": text,
				"status": ru.HELD if matched else ru.PUBLIC,
				"matched_words": "\n".join(matched),
			}
		).insert(ignore_permissions=True)
	if reply.status == ru.PUBLIC:
		review_notify.reply_published(reply, doc, first=is_first_reply(reply))
	return ru.replies_of([doc.name], user).get(doc.name, [])


def is_first_reply(reply) -> bool:
	return not frappe.db.exists(
		"Review Reply", {"review": reply.review, "status": ru.PUBLIC, "name": ["!=", reply.name]}
	)


# -- photos ----------------------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def upload_review_photo() -> dict:
	ru.require_active_user()
	lu.require_buyer("add review photos")
	upload = (frappe.request.files if frappe.request else {}).get("file")
	if not upload:
		frappe.throw(_("No file was uploaded."))
	# One byte past the limit, so that an oversized file is caught without reading all of it.
	file = review_photos.save_photo(upload.stream.read(images.MAX_IMAGE_BYTES + 1))
	return {"url": file.file_url}


@frappe.whitelist(methods=["POST"])
def discard_review_photo(url: str) -> dict:
	"""Remove an upload the buyer changed their mind about, before posting."""
	user = ru.require_active_user()
	removed = review_photos.delete_files(
		{
			"file_url": url,
			"owner": user,
			"file_name": ["like", f"{review_photos.FILE_PREFIX}%"],
			"attached_to_name": ["is", "not set"],
		}
	)
	if not removed:
		frappe.throw(_("Photo not found."), frappe.DoesNotExistError)
	return {"ok": True}


# -- the buyer's own reviews -----------------------------------------------------------------------


def _waiting_for_review(user: str) -> list[dict]:
	"""The buyer's completed orders they can still review, the most urgent first."""
	order = frappe.qb.DocType("Order")
	review = frappe.qb.DocType("Order Review")
	rows = (
		frappe.qb.from_(order)
		.left_join(review)
		.on((review.order == order.name) & (review.direction == ru.BUYER_TO_SELLER))
		.select(
			order.name,
			order.listing,
			order.seller,
			order.quantity,
			order.unit,
			order.completed_on,
			order.review_deadline,
		)
		.where(order.buyer == user)
		.where(order.status == ou.COMPLETED)
		.where(order.review_deadline > now_datetime())
		.where(review.name.isnull())
		.orderby(order.review_deadline)
		.limit(MAX_WAITING)
	).run(as_dict=True)
	sellers = _seller_names({row.seller for row in rows})
	listings = ru.listing_cards({row.listing for row in rows})
	return [
		{
			"order": row.name,
			"title": listings.get(row.listing, {}).get("title"),
			"cover_image": listings.get(row.listing, {}).get("cover_image"),
			"quantity": row.quantity,
			"unit": row.unit,
			"seller_name": sellers.get(row.seller),
			"completed_on": row.completed_on,
			"deadline": row.review_deadline,
		}
		for row in rows
	]


def _seller_names(profiles) -> dict[str, str]:
	if not profiles:
		return {}
	rows = frappe.get_all(
		"Seller Profile",
		filters={"name": ["in", list(profiles)]},
		fields=["name", "business_name"],
		ignore_permissions=True,
	)
	return {row.name: row.business_name for row in rows}


@frappe.whitelist()
def list_my_reviews(page: int = 1, page_size: int = DEFAULT_PAGE_SIZE) -> dict:
	"""The caller's reviews of sellers in every state, newest first, and the orders still
	waiting for one. Open to suspended buyers too: what they wrote stays theirs to read."""
	user = oa._require_login()
	if "Buyer" not in frappe.get_roles(user):
		frappe.throw(_("Only buyers have reviews here."), frappe.PermissionError)
	page, page_size = mk.page_args(page, page_size)
	filters = {"buyer": user, "direction": ru.BUYER_TO_SELLER}
	total = frappe.db.count("Order Review", filters)
	rows = _review_rows(filters, SORTS["newest"], page, page_size)
	names = [row.name for row in rows]
	photos, replies = ru.photos_of(names), ru.replies_of(names, user)
	sellers = _seller_names({row.seller for row in rows})
	active = ru.is_active(user)
	return {
		"waiting": _waiting_for_review(user) if active else [],
		"can_write": active,
		"items": [
			{
				**ru.party_payload(row, user, photos, replies),
				"order": row.order,
				"seller_name": sellers.get(row.seller),
			}
			for row in rows
		],
		**_page_info(total, page, page_size),
	}


# -- what sellers know about a buyer ---------------------------------------------------------------


@frappe.whitelist()
def get_buyer_reputation(order: str) -> dict:
	"""What sellers said about the buyer on ``order``, for its seller and staff. Comments carry
	no seller name."""
	doc = oa._get_order_doc(order)
	oa._actor(doc, (ou.SELLER, ou.STAFF), _("Only sellers and staff can see buyer ratings."))
	review = frappe.qb.DocType("Order Review")
	scope = (
		(review.buyer == doc.buyer) & (review.direction == ru.SELLER_TO_BUYER) & (review.status == ru.PUBLIC)
	)
	row = (
		frappe.qb.from_(review)
		.select(Avg(review.rating).as_("average"), Count(review.seller).distinct().as_("sellers"))
		.where(scope)
	).run(as_dict=True)[0]
	comments = (
		frappe.qb.from_(review)
		.select(review.comment)
		.where(scope)
		.where(review.comment != "")
		.orderby(review.submitted_on, order=frappe.qb.desc)
		.limit(REPUTATION_COMMENTS)
	).run(pluck=True)
	return {
		"average": flt(row.average, 2) if row.sellers else None,
		"seller_count": cint(row.sellers),
		"comments": comments,
	}


# -- public reading --------------------------------------------------------------------------------


def _review_rows(filters: dict, order_by: str, page: int, page_size: int) -> list:
	return frappe.get_all(
		"Order Review",
		filters=filters,
		fields=list(ru.REVIEW_FIELDS),
		order_by=order_by,
		limit_start=(page - 1) * page_size,
		limit_page_length=page_size,
		ignore_permissions=True,
	)


def _page_info(total: int, page: int, page_size: int) -> dict:
	return {"total": total, "page": page, "page_size": page_size, "has_more": page * page_size < total}


def _public_reviews(scope: dict, sort: str, page, page_size) -> dict:
	if sort not in SORTS:
		frappe.throw(_("Unknown sort order."))
	page, page_size = mk.page_args(page, page_size or DEFAULT_PAGE_SIZE)
	summary = ru.rating_summary(scope)
	rows = _review_rows(
		{**scope, "direction": ru.BUYER_TO_SELLER, "status": ru.PUBLIC}, SORTS[sort], page, page_size
	)
	return {
		"summary": summary,
		"items": ru.public_payloads(rows),
		**_page_info(summary["count"], page, page_size),
	}


@frappe.whitelist(allow_guest=True)
def list_listing_reviews(
	listing: str, sort: str = "newest", page: int = 1, page_size: int = DEFAULT_PAGE_SIZE
) -> dict:
	"""Public reviews of orders on one listing, for anyone who can open that listing."""
	if not mk.get_listing(listing)["listing"]:
		frappe.throw(_("Listing not found."), frappe.DoesNotExistError)
	return _public_reviews({"listing": listing}, sort, page, page_size)


@frappe.whitelist(allow_guest=True)
def list_seller_reviews(
	public_id: str, sort: str = "newest", page: int = 1, page_size: int = DEFAULT_PAGE_SIZE
) -> dict:
	"""Public reviews of a seller across all their listings."""
	profile = lu.seller_profile_from_public_id(public_id)
	if not profile or not mk.seller_is_active(profile):
		frappe.throw(_("Seller not found."), frappe.DoesNotExistError)
	return _public_reviews({"seller": profile}, sort, page, page_size)


@frappe.whitelist(allow_guest=True)
def list_review_replies(review: str) -> list[dict]:
	"""Every public reply under a public review, oldest first."""
	public = frappe.db.exists(
		"Order Review", {"name": review, "direction": ru.BUYER_TO_SELLER, "status": ru.PUBLIC}
	)
	if not public:
		frappe.throw(_("Review not found."), frappe.DoesNotExistError)
	return ru.replies_of([review]).get(review, [])
