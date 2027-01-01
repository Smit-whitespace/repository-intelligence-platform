"""Count the work of some code, for tests of how it grows.

A limit in seconds fails on a busy computer. The number of bytecode
instructions is always the same.
"""

import sys
from collections.abc import Callable

_TOOL = 4


def steps(
    work: Callable[[], object],
) -> int:
    monitoring = sys.monitoring
    event = monitoring.events.INSTRUCTION
    count = 0

    def step(*_: object) -> None:
        nonlocal count
        count += 1

    monitoring.use_tool_id(_TOOL, "steps")

    try:
        monitoring.register_callback(_TOOL, event, step)
        monitoring.set_events(_TOOL, event)
        work()

    finally:
        monitoring.set_events(_TOOL, monitoring.events.NO_EVENTS)
        monitoring.register_callback(_TOOL, event, None)
        monitoring.free_tool_id(_TOOL)

    return count


def grows_in_step(
    work_for: Callable[[int], Callable[[], object]],
    size: int = 60,
) -> bool:
    """Whether work on four times as much takes about four times as long.

    Twice as much is not enough to tell: a small part that grows with the
    square would be hidden.
    """

    return steps(work_for(4 * size)) < 6 * steps(work_for(size))
