"""Photos on reviews: cleaned of metadata, tied to their author, removable by staff."""

import io

import frappe
from frappe.utils import add_to_date, now_datetime
from PIL import Image

from accreage_mart.api import review_moderation as staff_api
from accreage_mart.api import reviews as api
from accreage_mart.tests.listing_fixtures import image_bytes
from accreage_mart.tests.review_fixtures import BAD, BUYER_A, BUYER_B, SELLER_A, STAFF, ReviewTestCase
from accreage_mart.tests.test_api_listing_images import multipart_request
from accreage_mart.utils import review_photos

GPS_TAG = 0x8825


def photo_with_location(kind: str) -> bytes:
	"""A real image carrying GPS coordinates, a camera name and a comment."""
	image = Image.open(io.BytesIO(image_bytes("PNG", 16)))
	exif = Image.Exif()
	exif[0x010F] = "SecretCamera"
	exif.get_ifd(GPS_TAG).update({1: "N", 2: (6.0, 58.0, 1.0), 3: "E", 4: (80.0, 46.0, 2.0)})
	output = io.BytesIO()
	image.save(output, kind, exif=exif)
	return output.getvalue()


class TestReviewPhotos(ReviewTestCase):
	def upload(self, user=BUYER_A, content=None) -> str:
		frappe.local.request = multipart_request(content or image_bytes(), "photo.png")
		try:
			return self.as_user(user, api.upload_review_photo)["url"]
		finally:
			frappe.local.request = None

	def stored(self, url) -> bytes:
		return frappe.get_doc("File", {"file_url": url}).get_content()

	def test_location_is_removed_from_every_format(self):
		for kind in ("JPEG", "PNG", "WEBP"):
			original = photo_with_location(kind)
			self.assertTrue(Image.open(io.BytesIO(original)).getexif().get_ifd(GPS_TAG), kind)
			saved = self.stored(self.upload(content=original))
			image = Image.open(io.BytesIO(saved))
			self.assertEqual(image.format, kind)
			self.assertEqual(image.size, (16, 16))
			self.assertFalse(dict(image.getexif()), kind)
			self.assertFalse({"exif", "xmp", "comment", "icc_profile"} & set(image.info), kind)
			self.assertNotIn(b"SecretCamera", saved)

	def test_a_sideways_photo_is_turned_upright(self):
		image, exif, output = Image.new("RGB", (20, 10)), Image.Exif(), io.BytesIO()
		exif[0x0112] = 6
		image.save(output, "JPEG", exif=exif)
		saved = review_photos.without_metadata(output.getvalue(), "jpeg")
		self.assertEqual(Image.open(io.BytesIO(saved)).size, (10, 20))

	def test_files_are_checked(self):
		for content in (b"not an image", b"%PDF-1.4", b"\xff" * (5 * 1024 * 1024 + 1)):
			with self.assertRaises(frappe.ValidationError):
				self.upload(content=content)
		with self.assertRaises(frappe.PermissionError):
			self.upload(SELLER_A)

	def test_shown_with_the_review_and_no_longer_tied_to_the_account(self):
		urls = [self.upload() for _ in range(3)]
		review = self.review(photos=urls)
		shown = api.list_listing_reviews(self.listing.name)["items"][0]["photos"]
		self.assertEqual([photo["url"] for photo in shown], urls)
		owners = frappe.get_all("File", filters={"attached_to_name": review.name}, pluck="owner")
		self.assertEqual(owners, ["Administrator"] * 3)

	def test_three_at_most_and_only_your_own_unused_ones(self):
		mine, theirs = [self.upload() for _ in range(4)], self.upload(BUYER_B)
		order = self.completed()
		for photos in (mine, [theirs], ["/files/other.png"], ["https://example.com/a.png"]):
			with self.assertRaises(frappe.ValidationError):
				self.as_user(BUYER_A, api.submit_buyer_review, order, 5, 5, "Good", photos)
		self.review(order, photos=mine[:1])
		with self.assertRaises(frappe.ValidationError):
			self.review(photos=mine[:1])  # already on the other review

	def test_photos_of_a_held_review_stay_with_its_author_and_staff(self):
		url = self.upload()
		review = self.review(comment=f"All {BAD}", photos=[url])
		self.assertNotIn(url, frappe.as_json(api.list_listing_reviews(self.listing.name)))
		self.assertIn(url, frappe.as_json(self.as_user(BUYER_A, api.list_my_reviews)))
		self.as_user(STAFF, staff_api.moderate, "Order Review", review.name, "hide", "Rude")
		self.assertNotIn(url, frappe.as_json(api.list_listing_reviews(self.listing.name)))

	def test_staff_remove_one_photo(self):
		urls = [self.upload(), self.upload()]
		review = self.review(photos=urls)
		for user in (BUYER_A, SELLER_A):
			with self.assertRaises(frappe.PermissionError):
				self.as_user(user, staff_api.remove_photo, review.name, review.photos[0].name)
		result = self.as_user(STAFF, staff_api.remove_photo, review.name, review.photos[0].name)
		self.assertEqual([photo["url"] for photo in result["photos"]], urls[1:])
		self.assertFalse(frappe.db.exists("File", {"file_url": urls[0]}))
		self.assertEqual(frappe.db.get_value("Order Review", review.name, "status"), "Public")

	def test_discard_and_daily_cleanup(self):
		dropped, forgotten, used = self.upload(), self.upload(), self.upload()
		with self.assertRaises(frappe.DoesNotExistError):
			self.as_user(BUYER_B, api.discard_review_photo, dropped)
		self.as_user(BUYER_A, api.discard_review_photo, dropped)
		self.assertFalse(frappe.db.exists("File", {"file_url": dropped}))
		self.review(photos=[used])
		with self.assertRaises(frappe.DoesNotExistError):
			self.as_user(BUYER_A, api.discard_review_photo, used)
		frappe.db.set_value(
			"File", {"file_name": ["like", "rvw-%"]}, "creation", add_to_date(now_datetime(), days=-2)
		)
		review_photos.delete_orphan_photos()
		self.assertFalse(frappe.db.exists("File", {"file_url": forgotten}))
		self.assertTrue(frappe.db.exists("File", {"file_url": used}))
