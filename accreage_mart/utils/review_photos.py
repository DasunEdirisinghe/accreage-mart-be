"""Photos on a buyer's review: checked like listing images, cleaned of metadata, then stored.

A phone photo can carry the exact place it was taken. Every upload is redrawn from its pixels, so
nothing but the picture itself is ever saved.
"""

import io
import uuid

import frappe
from frappe import _
from frappe.utils import add_to_date, now_datetime

from accreage_mart.utils import listing_images as images
from accreage_mart.utils.review import MAX_PHOTOS

FILE_PREFIX = "rvw-"
ORPHAN_AFTER_HOURS = 24
_MODES = {"jpeg": ("RGB", "L"), "png": ("RGB", "RGBA", "L", "LA"), "webp": ("RGB", "RGBA")}
_SAVE_OPTIONS = {"jpeg": {"quality": 88}, "png": {"optimize": True}, "webp": {"quality": 88}}


def without_metadata(content: bytes, kind: str) -> bytes:
	"""The same picture, upright, with no location, camera, comment or colour-profile data."""
	from PIL import Image, ImageOps

	try:
		with Image.open(io.BytesIO(content)) as source:
			picture = ImageOps.exif_transpose(source)
			if picture.mode not in _MODES[kind]:
				transparent = "transparency" in picture.info or picture.mode in ("LA", "PA")
				picture = picture.convert("RGBA" if transparent and kind != "jpeg" else "RGB")
			clean = Image.new(picture.mode, picture.size)
			clean.paste(picture)
			output = io.BytesIO()
			clean.save(output, kind.upper(), **_SAVE_OPTIONS[kind])
	except Exception:
		frappe.throw(_("This file is not a valid image."))
	return output.getvalue()


def save_photo(content: bytes):
	"""Validate, clean and store an upload, not yet on any review. Returns the File document."""
	kind = images.validate_image(content)
	return frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{FILE_PREFIX}{uuid.uuid4().hex}.{images.EXTENSIONS[kind]}",
			"content": without_metadata(content, kind),
			"is_private": 0,
		}
	).insert(ignore_permissions=True)


def own_uploads(urls: list[str], user: str) -> list:
	"""The unused uploads behind ``urls``; throws unless every one belongs to ``user``."""
	urls = list(dict.fromkeys(urls))
	if len(urls) > MAX_PHOTOS:
		frappe.throw(_("A review can have at most {0} photos.").format(MAX_PHOTOS))
	files = []
	for url in urls:
		file = frappe.db.get_value(
			"File",
			{
				"file_url": url,
				"owner": user,
				"is_private": 0,
				"file_name": ["like", f"{FILE_PREFIX}%"],
				"attached_to_name": ["is", "not set"],
			},
			["name", "file_url"],
			as_dict=True,
		)
		if not file:
			frappe.throw(_("One of the photos was not uploaded by you. Please add it again."))
		files.append(file)
	return files


def attach(files: list, review: str) -> None:
	"""Tie the uploads to their review. The system takes them over, so that the file record no
	longer says which account they came from."""
	for file in files:
		frappe.db.set_value(
			"File",
			file.name,
			{
				"attached_to_doctype": "Order Review",
				"attached_to_name": review,
				"owner": "Administrator",
				"modified_by": "Administrator",
			},
			update_modified=False,
		)


def delete_files(filters: dict) -> int:
	names = frappe.get_all("File", filters=filters, pluck="name")
	for name in names:
		frappe.delete_doc("File", name, ignore_permissions=True, force=True)
	return len(names)


def delete_orphan_photos(older_than_hours: int = ORPHAN_AFTER_HOURS) -> int:
	"""Scheduled daily: remove uploads that never made it onto a review."""
	return delete_files(
		{
			"file_name": ["like", f"{FILE_PREFIX}%"],
			"attached_to_name": ["is", "not set"],
			"creation": ["<", add_to_date(now_datetime(), hours=-older_than_hours)],
		}
	)
