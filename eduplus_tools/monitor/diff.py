from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..features.status import Course, Task, course_is_active


@dataclass
class EventDraft:
    type: str
    task: Task | None
    changes: dict[str, dict[str, Any]] = field(default_factory=dict)


def change(before: Any, after: Any) -> dict[str, Any]:
    return {"from": before, "to": after}


def state_event_type(before: str, after: str) -> str | None:
    if after == "graded" and before != "graded":
        return "task.graded"
    if after == "submitted" and before == "not_submitted":
        return "task.submitted"
    if after == "not_submitted" and before in {"submitted", "graded"}:
        return "task.withdrawn"
    return None


def diff_tasks(previous: dict[str, Task] | None, current: dict[str, Task]) -> list[EventDraft]:
    """Compare two snapshots. `previous=None` means a baseline scan, which emits nothing."""
    if previous is None:
        return []

    events: list[EventDraft] = []
    for task_id, task in current.items():
        old = previous.get(task_id)
        if old is None:
            events.append(EventDraft(type="task.published", task=task))
            continue
        event_type = state_event_type(old.state, task.state)
        if event_type:
            changes = {"state": change(old.state, task.state)}
            if old.score != task.score:
                changes["score"] = change(old.score, task.score)
            events.append(EventDraft(type=event_type, task=task, changes=changes))
        if old.due_at != task.due_at:
            events.append(EventDraft(type="task.due_changed", task=task, changes={"due_at": change(old.due_at, task.due_at)}))

    for task_id, old in previous.items():
        if task_id not in current:
            events.append(EventDraft(type="task.removed", task=old))
    return events


def diff_courses(
    previous: Iterable[Course] | None,
    current: Iterable[Course],
    *,
    previous_at: datetime,
    current_at: datetime,
) -> list[EventDraft]:
    """Compare course lists across scans to record additions, removals, end_at edits, and active flips."""
    if previous is None:
        return []

    prev_by_id = {course.id: course for course in previous}
    curr_list = list(current)
    curr_by_id = {course.id: course for course in curr_list}
    events: list[EventDraft] = []

    for course in curr_list:
        old = prev_by_id.get(course.id)
        if old is None:
            events.append(
                EventDraft(
                    type="course.added",
                    task=None,
                    changes={
                        "course_id": change(None, course.id),
                        "course_name": change(None, course.name),
                        "end_at": change(None, course.end_at),
                    },
                )
            )
            continue
        if old.end_at != course.end_at:
            events.append(
                EventDraft(
                    type="course.end_changed",
                    task=None,
                    changes={
                        "course_id": change(course.id, course.id),
                        "course_name": change(course.name, course.name),
                        "end_at": change(old.end_at, course.end_at),
                    },
                )
            )
        was_active = course_is_active(old, previous_at)
        is_active = course_is_active(course, current_at)
        if was_active != is_active:
            events.append(
                EventDraft(
                    type="course.active_changed",
                    task=None,
                    changes={
                        "course_id": change(course.id, course.id),
                        "course_name": change(course.name, course.name),
                        "active": change(was_active, is_active),
                        "end_at": change(old.end_at, course.end_at),
                    },
                )
            )

    for old in prev_by_id.values():
        if old.id not in curr_by_id:
            events.append(
                EventDraft(
                    type="course.removed",
                    task=None,
                    changes={
                        "course_id": change(old.id, None),
                        "course_name": change(old.name, None),
                        "end_at": change(old.end_at, None),
                    },
                )
            )

    return events
