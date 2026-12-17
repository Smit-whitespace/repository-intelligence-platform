from app.chat.models import ChatRole
from app.review.opinion.models import ChangePart
from app.review.opinion.prompts import FIRST_LOOK, SECOND_LOOK, first_request, second_request


def test_first_request_is_the_instructions_then_exactly_the_part() -> None:
    part = ChangePart(labels=["E1", "E2"], text="File: a.py\n\n[E1]\n+x = 1\n\n[E2]\n-y = 2")

    prompt = first_request(part)

    assert [(m.role, m.content) for m in prompt.messages] == [
        (ChatRole.SYSTEM, FIRST_LOOK),
        (ChatRole.USER, part.text),
    ]


def test_second_request_has_two_messages_system_then_user() -> None:
    prompt = second_request("old()", "new()", "It drops the check [E3]", "the path is empty")

    assert [m.role for m in prompt.messages] == [ChatRole.SYSTEM, ChatRole.USER]
    assert prompt.messages[0].content == SECOND_LOOK


def test_second_request_shows_both_versions_and_the_claim_without_labels() -> None:
    user = second_request(
        "before_code()", "after_code()", "It drops the check [E3, E4]", "the path is empty [E3]"
    ).messages[1].content

    assert user.index("before_code()") < user.index("after_code()") < user.index("It drops the check")
    assert "the path is empty" in user
    assert "[E" not in user
    assert "CODE BEFORE THE CHANGE" in user
    assert "CODE AFTER THE CHANGE" in user


def test_second_request_without_a_fails_when_line_still_states_the_claim() -> None:
    user = second_request("a", "b", "It drops the check", "").messages[1].content

    assert "It drops the check" in user
    assert "fails when" not in user.lower()


def test_both_instructions_are_not_empty() -> None:
    assert FIRST_LOOK.strip()
    assert SECOND_LOOK.strip()
