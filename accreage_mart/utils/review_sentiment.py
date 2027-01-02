"""Labels a buyer review positive, neutral or negative, as a hint for staff.

Uses MediaPipe's ready-made English text classifier (MobileBERT) on this server. The label is a
guess: it is shown to staff only, and never hides a review or changes a score. It is made in a
background job, and a review is saved and shown exactly the same if that job fails or the model
isn't installed.
"""

import base64
import hashlib
import os
from functools import lru_cache

import frappe
from frappe import _

from accreage_mart.utils import review as ru

# A guess below this confidence is called neutral (the model itself only knows positive/negative).
CONFIDENCE_THRESHOLD = 0.75

MODEL_URL = (
	"https://storage.googleapis.com/mediapipe-models/text_classifier/bert_classifier/float32/1/"
	"bert_classifier.tflite"
)
MODEL_BYTES = 25_707_538
# As published by the download server in its x-goog-hash header.
MODEL_MD5 = "WkG3zhWU5H2mhVO7hpL9LQ=="


def model_path() -> str:
	return os.path.join(frappe.get_site_path("private", "models"), "bert_classifier.tflite")


def _is_expected_model(content: bytes) -> bool:
	digest = hashlib.md5(content, usedforsecurity=False).digest()
	return len(content) == MODEL_BYTES and base64.b64encode(digest).decode() == MODEL_MD5


def download_model() -> str:
	"""Fetch the model once (``bench --site <site> execute
	accreage_mart.utils.review_sentiment.download_model``). Refuses a file that isn't the expected one."""
	import requests

	path = model_path()
	if os.path.exists(path):
		with open(path, "rb") as file:
			if _is_expected_model(file.read()):
				return path
	response = requests.get(MODEL_URL, timeout=120)
	response.raise_for_status()
	if not _is_expected_model(response.content):
		frappe.throw(_("The downloaded language model is not the expected file."))
	os.makedirs(os.path.dirname(path), exist_ok=True)
	partial = f"{path}.part"
	with open(partial, "wb") as file:
		file.write(response.content)
	os.replace(partial, path)
	return path


@lru_cache(maxsize=1)
def _classifier(path: str):
	from mediapipe.tasks import python as tasks
	from mediapipe.tasks.python import text

	options = text.TextClassifierOptions(base_options=tasks.BaseOptions(model_asset_path=path))
	return text.TextClassifier.create_from_options(options)


def classify(comment: str) -> tuple[str, float]:
	"""The model's own answer: ``("positive" | "negative", confidence 0-1)``."""
	result = _classifier(os.path.abspath(model_path())).classify(comment)
	best = max(result.classifications[0].categories, key=lambda category: category.score)
	return best.category_name.lower(), float(best.score)


def label_for(guess: str, confidence: float) -> str:
	return guess if confidence >= CONFIDENCE_THRESHOLD else "neutral"


def queue_label(review: str) -> None:
	"""Label the review in the background, once it is committed. Never raises."""
	try:
		frappe.enqueue(
			"accreage_mart.utils.review_sentiment.label_review",
			queue="short",
			now=bool(frappe.flags.in_test),
			enqueue_after_commit=not frappe.flags.in_test,
			review=review,
		)
		if not frappe.flags.in_test:
			frappe.db.commit()  # the job is only queued on commit
	except Exception:
		frappe.log_error(title="Review label could not be queued", message=frappe.get_traceback())


def label_review(review: str) -> None:
	"""Background job. On any failure the label stays empty and the failure is logged."""
	row = frappe.db.get_value("Order Review", review, ["direction", "comment"], as_dict=True)
	if not row or row.direction != ru.BUYER_TO_SELLER or not row.comment:
		return
	try:
		guess, confidence = classify(row.comment)
	except Exception as error:
		# The message names the error only: the log must not hold what the buyer wrote.
		frappe.log_error(title="Review label failed", message=f"{review}: {type(error).__name__}")
		return
	frappe.db.set_value(
		"Order Review",
		review,
		{"sentiment": label_for(guess, confidence), "sentiment_confidence": confidence},
		update_modified=False,
	)
	frappe.db.commit()
