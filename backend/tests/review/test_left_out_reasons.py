"""Pins the ``LeftOutReason`` values that the desktop app's Review page relies on.

``frontend/src/features/review/Opinion.tsx`` copies the text of ``UNREADABLE``
to tell "the model gave no clear answer about this file" from "the model
reported no problem". If that text changes here, the page would say "no problem"
for a file the model never answered about. Change the page together with this
test.
"""

from app.review.opinion.models import LeftOutReason


def test_the_unreadable_reason_is_the_text_the_page_compares_with() -> None:
    assert LeftOutReason.UNREADABLE.value == "the model's answer could not be read"


def test_the_other_reasons_are_the_texts_the_page_shows_after_not_reviewed() -> None:
    assert {reason.value for reason in LeftOutReason} == {
        "secret file",
        "protected folder",
        "binary",
        "submodule",
        "generated",
        "lock file",
        "prose",
        "no changed lines",
        "over the size limit",
        "the model's answer could not be read",
    }
