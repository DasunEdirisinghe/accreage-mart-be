"""Notifications about reviews, replies and reports. Sending never blocks or undoes the action
that triggered it, and never says who made a report."""

import frappe

from accreage_mart.utils import listing as lu
from accreage_mart.utils import order as ou
from accreage_mart.utils import review as ru
from accreage_mart.utils.credentials import frontend_url
from accreage_mart.utils.notify import notify

TEMPLATE = "feedback_update"


def send(
	event: str,
	user: str | None,
	title: str,
	message: str,
	*,
	document_type: str,
	document_name: str,
	path: str,
	label: str,
	email: bool = True,
) -> None:
	if not user:
		return
	try:
		notify(
			event,
			user,
			title,
			message,
			["email"] if email else [],
			document_type=document_type,
			document_name=document_name,
			email_template=TEMPLATE,
			email_context={
				"full_name": frappe.db.get_value("User", user, "full_name") or "there",
				"title": title,
				"message": message,
			},
			email_cta_label=label,
			email_cta_url=f"{frontend_url()}{path}",
		)
	except Exception:
		frappe.log_error(title=f"Feedback notification failed: {event}")


def _about_order(event: str, user: str | None, order: str, side: str, title: str, message: str, email=True):
	send(
		event,
		user,
		title,
		message,
		document_type="Order",
		document_name=order,
		path=f"/{side}/orders/{order}",
		label="View order",
		email=email,
	)


def _sentence(text: str) -> str:
	text = text.strip()
	return text if text[-1:] in ".!?" else f"{text}."


def review_published(review) -> None:
	"""Tell the seller about a new public review. A private rating of a buyer tells nobody."""
	if review.direction != ru.BUYER_TO_SELLER:
		return
	_about_order(
		"review_received",
		lu.seller_user_of(review.seller),
		review.order,
		ou.SELLER,
		"You have a new review",
		f"The buyer on order {review.order} gave you {review.rating:.1f} out of 5. You can reply to it in "
		"public from the order page.",
	)


def review_moderated(review, action: str, reason: str | None) -> None:
	"""Tell the author what staff decided about their review or rating."""
	by_buyer = review.direction == ru.BUYER_TO_SELLER
	what = "review" if by_buyer else "private rating"
	_moderated(
		f"review_{action}",
		review.buyer if by_buyer else lu.seller_user_of(review.seller),
		review.order,
		ou.BUYER if by_buyer else ou.SELLER,
		what,
		action,
		reason,
	)


def reply_moderated(reply, order: str, action: str, reason: str | None) -> None:
	side = ou.BUYER if reply.author_side == ru.SIDE_BUYER else ou.SELLER
	_moderated(f"reply_{action}", reply.author, order, side, "reply", action, reason)


def _moderated(event, user, order, side, what, action, reason) -> None:
	title, message = {
		"approved": (
			f"Your {what} was approved",
			f"Staff checked your {what} on order {order} and approved it.",
		),
		"hidden": (f"Your {what} was hidden", f"Staff hid your {what} on order {order}."),
		"restored": (f"Your {what} is back", f"Staff restored your {what} on order {order}."),
	}[action]
	if reason:
		message += f" Reason: {_sentence(reason)}"
	_about_order(event, user, order, side, title, message)


def reply_published(reply, review, *, first: bool) -> None:
	"""Tell the other side. Only the first reply in a conversation is also emailed."""
	to_seller = reply.author_side == ru.SIDE_BUYER
	_about_order(
		"review_reply",
		lu.seller_user_of(review.seller) if to_seller else review.buyer,
		review.order,
		ou.SELLER if to_seller else ou.BUYER,
		"New reply on a review",
		f"The {'buyer' if to_seller else 'seller'} replied to the review of order {review.order}.",
		email=first,
	)


def report_received(report, what: str) -> None:
	for user in ou.staff_users():
		send(
			"report_received",
			user,
			"New report to check",
			f"Someone reported {what}: {report.reason}.",
			document_type="Content Report",
			document_name=report.name,
			path=f"/admin/reviews?tab=reports&report={report.name}",
			label="Open report",
		)


def report_reversed(order, note: str) -> None:
	message = (
		f"Staff took back their decision that order {order.name} never arrived. It no longer counts against "
		f"the seller. {_sentence(note)}"
	)
	for user, side in ((order.buyer, ou.BUYER), (lu.seller_user_of(order.seller), ou.SELLER)):
		_about_order("report_reversed", user, order.name, side, "Report decision changed", message)


def report_decided(report, what: str, outcome: str, note: str, order=None) -> None:
	"""Tell the reporter; for an order, tell the other side too."""
	title = f"Report {outcome}"
	if order:
		message = f"Staff checked a report about order {order.name} and {outcome} it. {_sentence(note)}"
		for user, side in ((order.buyer, ou.BUYER), (lu.seller_user_of(order.seller), ou.SELLER)):
			_about_order("report_decided", user, order.name, side, title, message)
		return
	send(
		"report_decided",
		report.reporter,
		title,
		f"Staff checked your report about {what} and {outcome} it. {_sentence(note)}",
		document_type="Content Report",
		document_name=report.name,
		path="/marketplace",
		label="Open Accreage Mart",
	)
