"""Whitelisted endpoints for reporting a problem, and for staff to answer reports.

Referenced from the frontend as ``accreage_mart.api.reports.<fn>``.

Guard matrix
------------
=====================  ======================  ================================================
Endpoint               Caller                  Notes
=====================  ======================  ================================================
submit_report          any active account      a public review or reply, or a published listing;
                                                an order only by its own buyer or seller
list_reports           staff, admin            by status, paginated, with counts
get_report             staff, admin            one report with what it is about
decide_report          staff, admin            uphold or dismiss, with a note
reverse_report         staff, admin            take back an upheld "never arrived" decision
=====================  ======================  ================================================

Nobody outside staff is ever told who made a report. Staff decisions never move money or change
an order's status: upholding "never arrived" only counts against the seller's fulfilled orders.
"""

import frappe
from frappe import _
from frappe.utils import cint, date_diff, flt, now_datetime

from accreage_mart.api import marketplace as mk
from accreage_mart.api import orders as oa
from accreage_mart.api.review_moderation import moderate
from accreage_mart.api.reviews import _page_info, _seller_names
from accreage_mart.utils import listing as lu
from accreage_mart.utils import order as ou
from accreage_mart.utils import review as ru
from accreage_mart.utils import review_notify
from accreage_mart.utils.db_conflict import retry_on_conflict
from accreage_mart.utils.registration import require_staff
from accreage_mart.utils.seller_stats import STAT_FIELDS, refresh_seller_stats, seller_score

REVIEW = "Order Review"
REPLY = "Review Reply"
LISTING = "Listing"
ORDER = "Order"

OPEN = "Open"
RESOLVED = "Resolved"
DISMISSED = "Dismissed"
STATUSES = (OPEN, RESOLVED, DISMISSED)

DETAILS_MAX = 500
NOTE_MAX = 1000

NOT_DELIVERED = "Goods never arrived"
OTHER = "Something else"
_TEXT_REASONS = ("Abusive or offensive", "False or misleading", "Shares private details", OTHER)
REASONS = {
	REVIEW: _TEXT_REASONS,
	REPLY: _TEXT_REASONS,
	LISTING: ("Wrong or misleading details", "Possible scam", "Shouldn't be sold here", OTHER),
	ORDER: (
		NOT_DELIVERED,
		"Goods weren't as agreed",
		"Payment problem",
		"No answer from the other side",
		OTHER,
	),
}


# -- making a report -------------------------------------------------------------------------------


def _check_reportable(item_type: str, item: str, reason: str, user: str) -> None:
	"""Throw unless ``user`` can see the item and may report it. What they can't see is "not
	found", so a report can't be used to learn that held or hidden text exists."""
	missing = _("This is no longer available to report.")
	if item_type == REVIEW:
		row = frappe.db.get_value(REVIEW, item, ["status", "direction", "buyer"], as_dict=True)
		if not row or row.status != ru.PUBLIC or row.direction != ru.BUYER_TO_SELLER:
			frappe.throw(missing, frappe.DoesNotExistError)
		own = row.buyer == user
	elif item_type == REPLY:
		row = frappe.db.get_value(REPLY, item, ["status", "author", "review"], as_dict=True)
		if (
			not row
			or row.status != ru.PUBLIC
			or frappe.db.get_value(REVIEW, row.review, "status") != ru.PUBLIC
		):
			frappe.throw(missing, frappe.DoesNotExistError)
		own = row.author == user
	elif item_type == LISTING:
		row = frappe.db.get_value(LISTING, item, ["status", "seller"], as_dict=True)
		if not row or row.status != lu.APPROVED:
			frappe.throw(missing, frappe.DoesNotExistError)
		own = lu.owns_listing(row.seller, user)
	else:
		order = oa._get_order_doc(item)
		role = ou.viewer_role(order, user)
		if role not in (ou.BUYER, ou.SELLER):
			frappe.throw(_("Only the buyer and the seller can report this order."), frappe.PermissionError)
		if reason == NOT_DELIVERED:
			if role != ou.BUYER:
				frappe.throw(_("Only the buyer can report that the goods never arrived."))
			if order.status not in ou.STOCK_DEDUCTED_STATUSES:
				frappe.throw(_("You can report this once the payment has been approved."))
		own = False
	if own:
		frappe.throw(_("You can't report your own content."))


@frappe.whitelist(methods=["POST"])
@retry_on_conflict
def submit_report(item_type: str, item: str, reason: str, details: str | None = None) -> dict:
	"""Tell staff about a problem. One open report per person and item."""
	user = ru.require_active_user()
	if item_type not in REASONS:
		frappe.throw(_("This can't be reported."))
	if reason not in REASONS[item_type]:
		frappe.throw(_("Choose what is wrong."))
	details = (details or "").strip()
	if len(details) > DETAILS_MAX:
		frappe.throw(_("Please keep the details under {0} characters.").format(DETAILS_MAX))
	if reason == OTHER and not details:
		frappe.throw(_("Please tell us what is wrong."))
	_check_reportable(item_type, item, reason, user)
	# Locking the reporter's own user row makes a double click wait its turn.
	frappe.db.get_value("User", user, "name", for_update=True)
	if frappe.db.get_value(
		"Content Report",
		{"item_type": item_type, "item": item, "reporter": user, "status": OPEN},
		"name",
		for_update=True,
	):
		frappe.throw(_("You have already reported this. Our staff will check it."))
	with oa._atomic("submit_report"):
		report = frappe.get_doc(
			{
				"doctype": "Content Report",
				"item_type": item_type,
				"item": item,
				"reporter": user,
				"reason": reason,
				"details": details,
				"status": OPEN,
			}
		).insert(ignore_permissions=True)
	review_notify.report_received(report, _what(item_type, item))
	return {"ok": True}


def _what(item_type: str, item: str) -> str:
	if item_type == ORDER:
		return f"order {item}"
	if item_type == LISTING:
		return f"the listing {frappe.db.get_value(LISTING, item, 'title')}"
	return "a review" if item_type == REVIEW else "a reply"


# -- staff: reading --------------------------------------------------------------------------------


def _people(users) -> dict[str, dict]:
	"""``{user: {"name", "role"}}`` with the business name where there is one."""
	users = [user for user in set(users) if user]
	if not users:
		return {}
	people = {
		row.name: {"name": row.full_name or row.name, "role": None}
		for row in frappe.get_all("User", filters={"name": ["in", users]}, fields=["name", "full_name"])
	}
	for doctype, role in (("Buyer Profile", "buyer"), ("Seller Profile", "seller")):
		for row in frappe.get_all(
			doctype,
			filters={"user": ["in", users]},
			fields=["user", "business_name"],
			ignore_permissions=True,
		):
			if row.user in people:
				people[row.user] = {"name": row.business_name or people[row.user]["name"], "role": role}
	return people


@frappe.whitelist()
def list_reports(status: str = OPEN, page: int = 1, page_size: int = mk.DEFAULT_PAGE_SIZE) -> dict:
	"""Reports with one status: open ones oldest first, decided ones newest first."""
	require_staff()
	if status not in STATUSES:
		frappe.throw(_("Unknown report status."))
	page, page_size = mk.page_args(page, page_size)
	rows = frappe.get_all(
		"Content Report",
		filters={"status": status},
		fields=["name", "item_type", "item", "reporter", "reason", "submitted_on", "status", "decided_on"],
		order_by="submitted_on asc, name asc" if status == OPEN else "decided_on desc, name desc",
		limit_start=(page - 1) * page_size,
		limit_page_length=page_size,
		ignore_permissions=True,
	)
	people = _people(row.reporter for row in rows)
	titles = ru.listing_cards({row.item for row in rows if row.item_type == LISTING})
	counts = {
		row.status: row.total
		for row in frappe.get_all(
			"Content Report",
			fields=["status", "count(name) as total"],
			group_by="status",
			ignore_permissions=True,
		)
	}
	return {
		"items": [
			{
				"name": row.name,
				"item_type": row.item_type,
				"item": row.item,
				"item_title": titles.get(row.item, {}).get("title") if row.item_type == LISTING else None,
				"reason": row.reason,
				"status": row.status,
				"submitted_on": row.submitted_on,
				"decided_on": row.decided_on,
				"reporter": people.get(row.reporter),
			}
			for row in rows
		],
		"counts": {value: cint(counts.get(value)) for value in STATUSES},
		**_page_info(cint(counts.get(status)), page, page_size),
	}


def _get_report(name: str, *, lock: bool = False):
	if not name or not frappe.db.exists("Content Report", name):
		frappe.throw(_("Report not found."), frappe.DoesNotExistError)
	return frappe.get_doc("Content Report", name, for_update=lock)


def _order_context(name: str) -> dict:
	order = frappe.get_doc(ORDER, name)
	seller = frappe.db.get_value(
		"Seller Profile", order.seller, ["business_name", *STAT_FIELDS], as_dict=True
	)
	score = seller_score(seller)
	done, missed = score["fulfilled_count"], score["unfulfilled_count"]
	# What upholding "never arrived" would do: an open order is added as not fulfilled, a
	# completed one moves from fulfilled to not fulfilled.
	if order.undelivered_upheld:
		after = (done, done + missed)
	elif order.status == ou.COMPLETED:
		after = (done - 1, done + missed)
	else:
		after = (done, done + missed + 1)
	return {
		"name": order.name,
		"status": order.status,
		"title": frappe.db.get_value(LISTING, order.listing, "title"),
		"quantity": flt(order.quantity),
		"unit": order.unit,
		"total_price": flt(order.total_price),
		"paid_on": order.paid_on,
		"delivered_on": order.delivered_on,
		"completed_on": order.completed_on,
		"days_since_paid": date_diff(order.delivered_on or now_datetime(), order.paid_on)
		if order.paid_on
		else None,
		"buyer_name": oa._buyer_display_name(order.buyer),
		"seller_name": seller.business_name,
		"undelivered_upheld": bool(order.undelivered_upheld),
		"fulfilled": done,
		"fulfilled_total": done + missed,
		"fulfilled_if_upheld": after[0],
		"fulfilled_total_if_upheld": after[1],
	}


def _review_context(name: str) -> dict:
	row = frappe.db.get_value(REVIEW, name, list(ru.REVIEW_FIELDS), as_dict=True)
	return {
		"name": row.name,
		"order": row.order,
		"rating": flt(row.rating, 2),
		"comment": row.comment,
		"status": row.status,
		"buyer_name": oa._buyer_display_name(row.buyer),
		"seller_name": _seller_names({row.seller}).get(row.seller),
	}


@frappe.whitelist()
def get_report(name: str) -> dict:
	"""One report with what staff need to judge it."""
	require_staff()
	report = _get_report(name)
	people = _people([report.reporter])
	data = {
		"name": report.name,
		"item_type": report.item_type,
		"item": report.item,
		"reason": report.reason,
		"details": report.details or None,
		"status": report.status,
		"submitted_on": report.submitted_on,
		"staff_note": report.staff_note or None,
		"decided_on": report.decided_on,
		"decided_by_name": frappe.db.get_value("User", report.decided_by, "full_name")
		if report.decided_by
		else None,
		"reporter": people.get(report.reporter),
		"counts_against_seller": report.item_type == ORDER and report.reason == NOT_DELIVERED,
		"order": None,
		"review": None,
		"reply": None,
		"listing": None,
	}
	if report.item_type == ORDER:
		data["order"] = _order_context(report.item)
		if report.reporter == frappe.db.get_value(ORDER, report.item, "buyer"):
			data["reporter"] = {**(data["reporter"] or {}), "role": "buyer"}
		else:
			data["reporter"] = {**(data["reporter"] or {}), "role": "seller"}
	elif report.item_type == REVIEW:
		data["review"] = _review_context(report.item)
	elif report.item_type == REPLY:
		reply = frappe.db.get_value(
			REPLY, report.item, ["name", "review", "author_side", "text", "status"], as_dict=True
		)
		data["reply"] = {key: reply[key] for key in ("name", "author_side", "text", "status")}
		data["review"] = _review_context(reply.review)
	else:
		row = frappe.db.get_value(LISTING, report.item, ["name", "title", "status", "seller"], as_dict=True)
		data["listing"] = {
			"name": row.name,
			"title": row.title,
			"status": row.status,
			"seller_name": _seller_names({row.seller}).get(row.seller),
		}
	return data


# -- staff: deciding -------------------------------------------------------------------------------

UPHOLD = "uphold"
DISMISS = "dismiss"


def _note(note: str | None) -> str:
	value = (note or "").strip()
	if not value:
		frappe.throw(_("Explain what you checked and why."))
	if len(value) > NOTE_MAX:
		frappe.throw(_("Please keep the note under {0} characters.").format(NOTE_MAX))
	return value


def _close(report, status: str, note: str) -> None:
	report.status = status
	report.staff_note = note
	report.decided_by = frappe.session.user
	report.decided_on = now_datetime()
	report.save(ignore_permissions=True)


def _set_undelivered(order, report) -> None:
	"""The order counts as never delivered while any upheld report says so."""
	order.undelivered_upheld = int(
		bool(
			frappe.db.exists(
				"Content Report",
				{"item_type": ORDER, "item": order.name, "reason": NOT_DELIVERED, "status": RESOLVED},
			)
		)
	)
	order.save(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
@retry_on_conflict
def decide_report(name: str, decision: str, note: str) -> dict:
	"""``uphold`` or ``dismiss`` an open report. The note goes to the reporter and, for an order,
	to the other side too.

	Upholding hides a reported review or reply, and counts a "never arrived" order once against the
	seller's fulfilled orders. For anything else it only records the decision."""
	require_staff()
	if decision not in (UPHOLD, DISMISS):
		frappe.throw(_("Choose to uphold or dismiss the report."))
	note = _note(note)
	report = _get_report(name, lock=True)
	if report.status != OPEN:
		frappe.throw(_("This report has already been answered."))
	upheld = decision == UPHOLD
	order = oa._lock_order(report.item) if report.item_type == ORDER else None
	with oa._atomic("decide_report"):
		_close(report, RESOLVED if upheld else DISMISSED, note)
		if upheld and report.reason == NOT_DELIVERED:
			_set_undelivered(order, report)
	if order and upheld and report.reason == NOT_DELIVERED:
		refresh_seller_stats(order.seller)
	if upheld and report.item_type in (REVIEW, REPLY):
		doctype_status = frappe.db.get_value(report.item_type, report.item, "status")
		if doctype_status != ru.HIDDEN:
			moderate(report.item_type, report.item, "hide", f"It was reported: {report.reason.lower()}")
	review_notify.report_decided(
		report,
		_what(report.item_type, report.item),
		"upheld" if upheld else "dismissed",
		note,
		order=order,
	)
	return get_report(name)


@frappe.whitelist(methods=["POST"])
@retry_on_conflict
def reverse_report(name: str, note: str) -> dict:
	"""Take back an upheld "never arrived" decision: the order no longer counts against the
	seller. A hidden review is put back with Restore instead."""
	require_staff()
	note = _note(note)
	report = _get_report(name, lock=True)
	if report.status != RESOLVED or report.item_type != ORDER or report.reason != NOT_DELIVERED:
		frappe.throw(_("There is no decision to reverse on this report."))
	order = oa._lock_order(report.item)
	with oa._atomic("reverse_report"):
		_close(report, DISMISSED, note)
		_set_undelivered(order, report)
	refresh_seller_stats(order.seller)
	review_notify.report_reversed(order, note)
	return get_report(name)
