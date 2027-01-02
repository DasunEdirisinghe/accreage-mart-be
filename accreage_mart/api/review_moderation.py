"""Whitelisted staff endpoints for reviews, private ratings and replies.

Referenced from the frontend as ``accreage_mart.api.review_moderation.<fn>``. Staff and admins only.

Staff approve or keep back held text, hide and restore anything, lock a conversation and remove
a single photo. Nothing is ever deleted except that photo. These are also the only payloads that
carry the sentiment label.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime

from accreage_mart.api import marketplace as mk
from accreage_mart.api import orders as oa
from accreage_mart.api.reviews import _page_info, _seller_names, is_first_reply
from accreage_mart.utils import listing as lu
from accreage_mart.utils import review as ru
from accreage_mart.utils import review_notify, review_photos
from accreage_mart.utils.db_conflict import retry_on_conflict
from accreage_mart.utils.registration import require_staff
from accreage_mart.utils.seller_stats import refresh_seller_stats

REVIEW = "Order Review"
REPLY = "Review Reply"

# action -> (statuses it applies to, status it leads to)
ACTIONS = {
	"approve": ((ru.HELD,), ru.PUBLIC),
	"hide": ((ru.PUBLIC, ru.HELD), ru.HIDDEN),
	"restore": ((ru.HIDDEN,), ru.PUBLIC),
}
_PAST = {"approve": "approved", "hide": "hidden", "restore": "restored"}

FILTERS = {
	"all": {},
	"negative": {"sentiment": "negative"},
	"neutral": {"sentiment": "neutral"},
	"positive": {"sentiment": "positive"},
	"hidden": {"status": ru.HIDDEN},
}
STAFF_FIELDS = (*ru.REVIEW_FIELDS, "matched_words", "moderated_on", "sentiment")


def _words(value: str | None) -> list[str]:
	return [word for word in (value or "").split("\n") if word]


def _buyer_names(users) -> dict[str, str]:
	users = [user for user in users if user]
	if not users:
		return {}
	names = {
		row.name: row.full_name or row.name
		for row in frappe.get_all("User", filters={"name": ["in", users]}, fields=["name", "full_name"])
	}
	for row in frappe.get_all(
		"Buyer Profile",
		filters={"user": ["in", users]},
		fields=["user", "business_name"],
		ignore_permissions=True,
	):
		names[row.user] = row.business_name or names.get(row.user)
	return names


def _staff_payloads(rows) -> list[dict]:
	names = [row.name for row in rows]
	photos = ru.photos_of(names)
	replies = ru.replies_of(names, staff=True)
	buyers = _buyer_names({row.buyer for row in rows})
	sellers = _seller_names({row.seller for row in rows})
	return [
		{
			"name": row.name,
			"order": row.order,
			"direction": row.direction,
			"buyer_name": buyers.get(row.buyer),
			"seller_name": sellers.get(row.seller),
			"rating": flt(row.rating, 2),
			"quality": cint(row.quality) or None,
			"communication": cint(row.communication) or None,
			"comment": row.comment or None,
			"submitted_on": row.submitted_on,
			"status": row.status,
			"hidden_reason": row.hidden_reason or None,
			"moderated_on": row.moderated_on,
			"matched_words": _words(row.matched_words),
			"sentiment": row.sentiment or None,
			"conversation_locked": bool(row.conversation_locked),
			"photos": photos.get(row.name, []),
			"replies": replies.get(row.name, []),
		}
		for row in rows
	]


@frappe.whitelist()
def get_moderation_counts() -> dict:
	"""How much is waiting for staff, for the page's tabs and the admin dashboard."""
	require_staff()
	return {
		"held": frappe.db.count(REVIEW, {"status": ru.HELD}) + frappe.db.count(REPLY, {"status": ru.HELD}),
		"open_reports": frappe.db.count("Content Report", {"status": "Open"}),
	}


@frappe.whitelist()
def list_held(page: int = 1, page_size: int = mk.DEFAULT_PAGE_SIZE) -> dict:
	"""Held reviews, private ratings and replies together, the longest waiting first."""
	require_staff()
	page, page_size = mk.page_args(page, page_size)
	rows = frappe.db.sql(
		"""select * from (
			select 'Order Review' as kind, name, submitted_on from `tabOrder Review` where status = 'Held'
			union all
			select 'Review Reply' as kind, name, submitted_on from `tabReview Reply` where status = 'Held'
		) held order by submitted_on, name limit %(limit)s offset %(offset)s""",
		{"limit": page_size, "offset": (page - 1) * page_size},
		as_dict=True,
	)
	replies = {
		row.name: row
		for row in frappe.get_all(
			REPLY,
			filters={"name": ["in", [row.name for row in rows if row.kind == REPLY] or [""]]},
			fields=["name", "review", "author_side", "text", "submitted_on", "matched_words"],
			ignore_permissions=True,
		)
	}
	review_names = {row.name for row in rows if row.kind == REVIEW} | {r.review for r in replies.values()}
	reviews = {
		row.name: row
		for row in frappe.get_all(
			REVIEW,
			filters={"name": ["in", list(review_names) or [""]]},
			fields=list(STAFF_FIELDS),
			ignore_permissions=True,
		)
	}
	buyers = _buyer_names({row.buyer for row in reviews.values()})
	sellers = _seller_names({row.seller for row in reviews.values()})
	items = []
	for row in rows:
		reply = replies.get(row.name) if row.kind == REPLY else None
		review = reviews[reply.review if reply else row.name]
		by_buyer = reply.author_side == ru.SIDE_BUYER if reply else review.direction == ru.BUYER_TO_SELLER
		buyer, seller = buyers.get(review.buyer), sellers.get(review.seller)
		items.append(
			{
				"kind": row.kind,
				"name": row.name,
				"is_private": review.direction == ru.SELLER_TO_BUYER,
				"from_name": buyer if by_buyer else seller,
				"to_name": seller if by_buyer else buyer,
				"order": review.order,
				"rating": None if reply else flt(review.rating, 2),
				"text": reply.text if reply else review.comment,
				"matched_words": _words(reply.matched_words if reply else review.matched_words),
				"submitted_on": row.submitted_on,
			}
		)
	return {"items": items, **_page_info(get_moderation_counts()["held"], page, page_size)}


@frappe.whitelist()
def list_reviews(filter: str = "all", page: int = 1, page_size: int = mk.DEFAULT_PAGE_SIZE) -> dict:
	"""Every review and private rating, newest first. ``filter``: all, negative, neutral, positive
	or hidden."""
	require_staff()
	if filter not in FILTERS:
		frappe.throw(_("Unknown filter."))
	page, page_size = mk.page_args(page, page_size)
	rows = frappe.get_all(
		REVIEW,
		filters=FILTERS[filter],
		fields=list(STAFF_FIELDS),
		order_by="submitted_on desc, name desc",
		limit_start=(page - 1) * page_size,
		limit_page_length=page_size,
		ignore_permissions=True,
	)
	return {
		"items": _staff_payloads(rows),
		**_page_info(frappe.db.count(REVIEW, FILTERS[filter]), page, page_size),
	}


def _lock(doctype: str, name: str):
	if not name or not frappe.db.exists(doctype, name):
		frappe.throw(_("Not found."), frappe.DoesNotExistError)
	return frappe.get_doc(doctype, name, for_update=True)


@frappe.whitelist(methods=["POST"])
@retry_on_conflict
def moderate(kind: str, name: str, action: str, reason: str | None = None) -> dict:
	"""``approve`` held text, ``hide`` (with a reason the author will see) or ``restore``.
	``kind`` is ``Order Review`` or ``Review Reply``."""
	require_staff()
	if kind not in (REVIEW, REPLY):
		frappe.throw(_("Choose a review or a reply."))
	if action not in ACTIONS:
		frappe.throw(_("Choose approve, hide or restore."))
	reason = (reason or "").strip()
	if action == "hide" and not reason:
		frappe.throw(_("Please give a reason. The author will see it."))
	if len(reason) > ru.REASON_MAX:
		frappe.throw(_("Please keep the reason under {0} characters.").format(ru.REASON_MAX))
	doc = _lock(kind, name)
	allowed, status = ACTIONS[action]
	if doc.status not in allowed:
		frappe.throw(_("This was already changed by someone else. Reload the page."))
	was_public_before = action == "restore" and not doc.matched_words
	with oa._atomic("moderate"):
		doc.status = status
		doc.hidden_reason = reason if action == "hide" else None
		doc.moderated_by = frappe.session.user
		doc.moderated_on = now_datetime()
		doc.save(ignore_permissions=True)
	if kind == REVIEW:
		if doc.direction == ru.BUYER_TO_SELLER:
			refresh_seller_stats(doc.seller)
		review_notify.review_moderated(doc, _PAST[action], doc.hidden_reason)
		if status == ru.PUBLIC and not was_public_before:
			review_notify.review_published(doc)
	else:
		review = frappe.get_doc(REVIEW, doc.review)
		review_notify.reply_moderated(doc, review.order, _PAST[action], doc.hidden_reason)
		if status == ru.PUBLIC and not was_public_before and review.status == ru.PUBLIC:
			review_notify.reply_published(doc, review, first=is_first_reply(doc))
	return {"name": doc.name, "status": doc.status}


@frappe.whitelist(methods=["POST"])
@retry_on_conflict
def set_conversation_locked(review: str, locked: int) -> dict:
	"""Stop, or allow again, new replies under a review. What is there stays visible."""
	require_staff()
	doc = _lock(REVIEW, review)
	if doc.direction != ru.BUYER_TO_SELLER:
		frappe.throw(_("A private rating has no conversation."))
	with oa._atomic("set_conversation_locked"):
		doc.conversation_locked = 1 if cint(locked) else 0
		doc.save(ignore_permissions=True)
	return {"name": doc.name, "conversation_locked": bool(doc.conversation_locked)}


@frappe.whitelist(methods=["POST"])
@retry_on_conflict
def remove_photo(review: str, photo: str) -> dict:
	"""Delete one photo for good, leaving the rest of the review as it is."""
	require_staff()
	doc = _lock(REVIEW, review)
	row = next((row for row in doc.photos if row.name == photo), None)
	if not row:
		frappe.throw(_("Photo not found."), frappe.DoesNotExistError)
	url = row.image
	with oa._atomic("remove_photo"):
		doc.remove(row)
		doc.save(ignore_permissions=True)
	review_photos.delete_files({"file_url": url, "attached_to_doctype": REVIEW, "attached_to_name": doc.name})
	return {"name": doc.name, "photos": ru.photos_of([doc.name]).get(doc.name, [])}
