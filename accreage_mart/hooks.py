app_name = "accreage_mart"
app_title = "Accreage Mart"
app_publisher = "DasunEdirisinghe"
app_description = "Frappe backend for accreage mart platform"
app_email = "edirisinghe954@gmail.com"
app_license = "mit"

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "accreage_mart",
# 		"logo": "/assets/accreage_mart/logo.png",
# 		"title": "Accreage Mart",
# 		"route": "/accreage_mart",
# 		"has_permission": "accreage_mart.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/accreage_mart/css/accreage_mart.css"
# app_include_js = "/assets/accreage_mart/js/accreage_mart.js"

# include js, css files in header of web template
# web_include_css = "/assets/accreage_mart/css/accreage_mart.css"
# web_include_js = "/assets/accreage_mart/js/accreage_mart.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "accreage_mart/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "accreage_mart/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
jinja = {
	"methods": ["accreage_mart.utils.invoice.invoice_context"],
}
# jinja = {
# 	"methods": "accreage_mart.utils.jinja_methods",
# 	"filters": "accreage_mart.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "accreage_mart.install.before_install"
after_install = "accreage_mart.setup.install.after_install"
after_migrate = "accreage_mart.setup.install.after_migrate"

# Uninstallation
# ------------

# before_uninstall = "accreage_mart.uninstall.before_uninstall"
# after_uninstall = "accreage_mart.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "accreage_mart.utils.before_app_install"
# after_app_install = "accreage_mart.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "accreage_mart.utils.before_app_uninstall"
# after_app_uninstall = "accreage_mart.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "accreage_mart.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"accreage_mart.tasks.all"
# 	],
# 	"daily": [
# 		"accreage_mart.tasks.daily"
# 	],
# 	"hourly": [
# 		"accreage_mart.tasks.hourly"
# 	],
# 	"weekly": [
# 		"accreage_mart.tasks.weekly"
# 	],
# 	"monthly": [
# 		"accreage_mart.tasks.monthly"
# 	],
# }

scheduler_events = {
	"daily": [
		"accreage_mart.pricing.tasks.ingest_daily_prices",
		"accreage_mart.utils.listing_images.delete_orphan_images",
		"accreage_mart.utils.review_photos.delete_orphan_photos",
	],
	"cron": {
		"* * * * *": [
			"accreage_mart.api.auctions.close_expired_auctions",
		],
		"*/5 * * * *": [
			"accreage_mart.api.orders.enforce_order_timers",
		],
	},
}

# Testing
# -------

before_tests = "accreage_mart.setup.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "accreage_mart.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "accreage_mart.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["accreage_mart.utils.before_request"]
# after_request = ["accreage_mart.utils.after_request"]

# Job Events
# ----------
# before_job = ["accreage_mart.utils.before_job"]
# after_job = ["accreage_mart.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"accreage_mart.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

# Every platform user also carries System Manager, so ownership and system-field rules for the
# listing DocTypes are enforced here and in the controllers (see accreage_mart/utils/listing.py);
# the order DocTypes likewise (see accreage_mart/utils/order.py).
has_permission = {
	"Listing": "accreage_mart.utils.listing.listing_has_permission",
	"Auction": "accreage_mart.utils.listing.auction_has_permission",
	"Listing Review": "accreage_mart.utils.listing.review_has_permission",
	"Order": "accreage_mart.utils.order.order_has_permission",
	"Order Offer": "accreage_mart.utils.order.order_child_has_permission",
	"Payment Proof": "accreage_mart.utils.order.order_child_has_permission",
	"Order Review": "accreage_mart.utils.review.staff_only_has_permission",
	"Review Reply": "accreage_mart.utils.review.staff_only_has_permission",
	"Content Report": "accreage_mart.utils.review.staff_only_has_permission",
}

permission_query_conditions = {
	"Listing": "accreage_mart.utils.listing.listing_query_conditions",
	"Auction": "accreage_mart.utils.listing.auction_query_conditions",
	"Listing Review": "accreage_mart.utils.listing.review_query_conditions",
	"Order": "accreage_mart.utils.order.order_query_conditions",
	"Order Offer": "accreage_mart.utils.order.order_offer_query_conditions",
	"Payment Proof": "accreage_mart.utils.order.payment_proof_query_conditions",
	"Order Review": "accreage_mart.utils.review.staff_only_query_conditions",
	"Review Reply": "accreage_mart.utils.review.staff_only_query_conditions",
	"Content Report": "accreage_mart.utils.review.staff_only_query_conditions",
}
