"""Remove rows the backend tests left in a site's data.

The tests should run on the dedicated test site; earlier runs against the dev site left their
fixtures behind (``ZZ Test`` listings, orders by ``@x.lk`` users, ``Test ...`` commodities).
This removes exactly those and nothing else:

- users the tests create: every ``@x.lk`` address plus a few named test addresses
  (``TEST_EMAILS``); demo accounts (``@demo.accreagemart.lk``) and Administrator are never touched;
- their seller/buyer profiles, bids and notifications;
- listings titled ``ZZ ...`` or owned by a test seller, their reviews, images and auctions;
- orders on those listings or by/for a test user, with offers, payment slips and invoices;
- categories titled ``ZZ ...`` / ``Test ...`` and commodities named ``Test ...`` with their
  price records, forecasts and accuracy logs.

Settings (e.g. Price Suggestion Settings) are never changed.

Dry run by default — it only reports what it would delete::

    bench --site acm.localhost execute accreage_mart.setup.cleanup_test_data.run
    bench --site acm.localhost execute accreage_mart.setup.cleanup_test_data.run --kwargs "{'apply': True}"
"""

import frappe

TEST_EMAIL_DOMAIN = "@x.lk"
TEST_EMAILS = (
	"roleless.test@accreagemart.lk",
	"precedence.test@accreagemart.lk",
	"credflow.test@accreagemart.lk",
	"buyer.model.test@accreagemart.lk",
	"nobody@nowhere.lk",
	"someone@example.com",
)
PROTECTED_USERS = ("Administrator", "Guest")
PROTECTED_DOMAIN = "@demo.accreagemart.lk"


def run(apply: bool = False) -> dict:
	"""Find the test rows and, with ``apply``, delete them. Returns counts per DocType."""
	frappe.set_user("Administrator")
	found = find_test_data()
	counts = {doctype: len(names) for doctype, names in found.items() if names}

	print(("Deleting" if apply else "DRY RUN — would delete") + " test data:")
	if not counts:
		print("  nothing found — the site is clean.")
	for doctype, count in counts.items():
		sample = ", ".join(str(n) for n in found[doctype][:3])
		print(f"  {doctype}: {count}  (e.g. {sample})")

	if apply and counts:
		_delete(found)
		frappe.db.commit()
		print("Done.")
	elif counts:
		print("Nothing was deleted. Run again with --kwargs \"{'apply': True}\" to delete.")
	return counts


def test_users() -> list[str]:
	users = frappe.get_all(
		"User",
		or_filters=[["name", "like", f"%{TEST_EMAIL_DOMAIN}"], ["name", "in", list(TEST_EMAILS)]],
		pluck="name",
	)
	return sorted(u for u in users if u not in PROTECTED_USERS and not u.endswith(PROTECTED_DOMAIN))


def find_test_data() -> dict[str, list[str]]:
	"""Every test row, grouped by DocType, in a safe delete order (children before parents)."""
	users = test_users()
	sellers = frappe.get_all("Seller Profile", filters={"user": ["in", users or [""]]}, pluck="name")
	buyers = frappe.get_all("Buyer Profile", filters={"user": ["in", users or [""]]}, pluck="name")

	listings = sorted(
		set(frappe.get_all("Listing", filters={"title": ["like", "ZZ %"]}, pluck="name"))
		| set(frappe.get_all("Listing", filters={"seller": ["in", sellers or [""]]}, pluck="name"))
	)
	auctions = [
		a
		for a in frappe.get_all(
			"Listing", filters={"name": ["in", listings or [""]], "auction": ["is", "set"]}, pluck="auction"
		)
		if a
	]
	orders = sorted(
		set(frappe.get_all("Order", filters={"listing": ["in", listings or [""]]}, pluck="name"))
		| set(frappe.get_all("Order", filters={"buyer": ["in", users or [""]]}, pluck="name"))
		| set(frappe.get_all("Order", filters={"seller": ["in", sellers or [""]]}, pluck="name"))
	)

	commodities = frappe.get_all("Commodity", filters={"name": ["like", "Test %"]}, pluck="name")
	categories = sorted(
		set(frappe.get_all("Category", filters={"title": ["like", "ZZ %"]}, pluck="name"))
		| set(frappe.get_all("Category", filters={"title": ["like", "Test %"]}, pluck="name"))
		| set(frappe.get_all("Category", filters={"commodity": ["in", commodities or [""]]}, pluck="name"))
	)
	# A category still used by a real (kept) listing stays.
	used = set(
		frappe.get_all(
			"Listing",
			filters={"category": ["in", categories or [""]], "name": ["not in", listings or [""]]},
			pluck="category",
		)
	)
	categories = [c for c in categories if c not in used]
	# ...and so does a commodity still linked from a category we keep.
	kept_links = set(
		frappe.get_all(
			"Category",
			filters={"commodity": ["in", commodities or [""]], "name": ["not in", categories or [""]]},
			pluck="commodity",
		)
	)
	commodities = [c for c in commodities if c not in kept_links]

	in_ = lambda names: ["in", names or [""]]  # noqa: E731
	return {
		"Payment Proof": frappe.get_all("Payment Proof", filters={"order": in_(orders)}, pluck="name"),
		"Order Offer": frappe.get_all("Order Offer", filters={"order": in_(orders)}, pluck="name"),
		"Order": orders,
		"Bid": sorted(
			set(frappe.get_all("Bid", filters={"auction": in_(auctions)}, pluck="name"))
			| set(frappe.get_all("Bid", filters={"bidder": in_(users)}, pluck="name"))
		),
		"Listing Review": frappe.get_all("Listing Review", filters={"listing": in_(listings)}, pluck="name"),
		"Listing": listings,
		"Auction": auctions,
		"Notification Log": sorted(
			set(frappe.get_all("Notification Log", filters={"for_user": in_(users)}, pluck="name"))
			| set(
				frappe.get_all(
					"Notification Log",
					filters={"document_type": "Order", "document_name": in_(orders)},
					pluck="name",
				)
			)
			| set(
				frappe.get_all(
					"Notification Log",
					filters={"document_type": "Listing", "document_name": in_(listings)},
					pluck="name",
				)
			)
		),
		"Seller Profile": sellers,
		"Buyer Profile": buyers,
		"User": users,
		"Category": categories,
		"Commodity Price Record": frappe.get_all(
			"Commodity Price Record", filters={"commodity": in_(commodities)}, pluck="name"
		),
		"Price Forecast": frappe.get_all("Price Forecast", filters={"commodity": in_(commodities)}, pluck="name"),
		"Forecast Accuracy Log": frappe.get_all(
			"Forecast Accuracy Log", filters={"commodity": in_(commodities)}, pluck="name"
		),
		"Commodity": commodities,
	}


# Deleted with delete_doc so Frappe also removes their child rows, roles and settings.
_FULL_DELETE = {"Listing", "User", "Price Forecast", "Seller Profile", "Buyer Profile", "Category", "Commodity"}


def _delete(found: dict[str, list[str]]) -> None:
	for doctype, names in found.items():
		if not names:
			continue
		_delete_files_and_comments(doctype, names)
		if doctype in _FULL_DELETE:
			for name in names:
				if frappe.db.exists(doctype, name):
					frappe.delete_doc(
						doctype, name, force=True, ignore_permissions=True, delete_permanently=True
					)
		else:
			frappe.db.delete(doctype, {"name": ["in", names]})


def _delete_files_and_comments(doctype: str, names: list[str]) -> None:
	for file_name in frappe.get_all(
		"File", filters={"attached_to_doctype": doctype, "attached_to_name": ["in", names]}, pluck="name"
	):
		try:
			frappe.delete_doc("File", file_name, force=True, ignore_permissions=True, delete_permanently=True)
		except Exception:
			frappe.db.delete("File", {"name": file_name})
	frappe.db.delete("Comment", {"reference_doctype": doctype, "reference_name": ["in", names]})
