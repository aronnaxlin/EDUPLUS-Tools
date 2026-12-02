from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from eduplus_tools.features.status import (
    CHINA_TZ,
    filter_tasks_with_hidden,
    ms_to_iso,
    normalize_course,
    normalize_experiment,
    normalize_homework,
    task_to_api,
)

from status_fixtures import BASE_URL, course, experiment_item, homework_item, ms, task


def test_ms_to_iso_uses_china_time() -> None:
    assert ms_to_iso(1793462399000) == "2026-10-31T23:59:59+08:00"
    assert ms_to_iso(None) is None


def test_normalize_course() -> None:
    result = normalize_course({"id": "c1", "name": "操作系统", "term": "2026-2027第一学期", "startTime": ms("2026-09-01T00:00:00"), "endTime": ms("2027-01-31T23:59:59")})
    assert result is not None
    assert result.end_at == "2027-01-31T23:59:59+08:00"


def test_normalize_homework_state_follows_sub_status_not_submit_task() -> None:
    submitted = normalize_homework(homework_item(sub_status=1, submit_task=0), course(), BASE_URL)
    saved_only = normalize_homework(homework_item(sub_status=0, submit_task=1), course(), BASE_URL)
    graded = normalize_homework(homework_item(sub_status=3, submit_task=1), course(), BASE_URL)
    assert submitted is not None and submitted.state == "submitted"
    assert saved_only is not None and saved_only.state == "not_submitted"
    assert graded is not None and graded.state == "graded"


def test_normalize_homework_fields() -> None:
    result = normalize_homework(homework_item(publish_id="pub9"), course("c9"), BASE_URL)
    assert result is not None
    assert result.id == "homework:pub9"
    assert result.due_at == "2026-10-15T23:59:59+08:00"
    assert result.published_at == "2026-10-09T10:20:59+08:00"
    assert result.late_submission_allowed is True
    assert result.url == "https://www.eduplus.net/course/course/c9/HomeworkPage?userRole="


def test_normalize_experiment_report_means_submitted() -> None:
    pending = normalize_experiment(experiment_item(), course(), BASE_URL)
    done = normalize_experiment(experiment_item(reports=[{"status": "Submitted"}]), course(), BASE_URL)
    assert pending is not None and pending.state == "not_submitted"
    assert done is not None and done.state == "submitted"
    assert done.deliverables == ["report"]
    assert done.published_at is None
    assert done.upstream["report_statuses"] == ["Submitted"]


def test_task_to_api_overdue_only_when_not_submitted() -> None:
    now = datetime(2026, 10, 16, tzinfo=CHINA_TZ)
    late = normalize_homework(homework_item(sub_status=0), course(), BASE_URL)
    handed_in = normalize_homework(homework_item(sub_status=1), course(), BASE_URL)
    assert late is not None and handed_in is not None
    assert task_to_api(late, now)["overdue"] is True
    assert task_to_api(handed_in, now)["overdue"] is False
    assert task_to_api(late, now)["course"] == {"id": "c1", "name": "课程c1"}


def test_hidden_ended_tasks_separate_actionable_from_stale() -> None:
    now = datetime(2026, 12, 2, 12, 0, 0, tzinfo=CHINA_TZ)
    courses = [
        course("active", end="2027-01-31T23:59:59"),
        course("ended_early", end="2026-11-28T23:59:59"),
        # Seen in production: a copied course whose end_at is years before its tasks.
        course("copied", end="2023-05-28T23:59:59"),
    ]
    tasks = [
        task("homework:a1", course_id="active", due_at="2026-12-05T23:59:59+08:00"),
        task("homework:upcoming", course_id="ended_early", due_at="2026-12-05T23:59:59+08:00"),
        task("homework:late_ok", course_id="ended_early", due_at="2026-11-30T23:59:59+08:00", late=True),
        task("homework:late_closed", course_id="ended_early", due_at="2026-11-30T23:59:59+08:00", late=False),
        task("homework:late_ancient", course_id="ended_early", due_at="2026-10-01T23:59:59+08:00", late=True),
        task("homework:done", course_id="ended_early", state="submitted", due_at="2026-12-05T23:59:59+08:00"),
        task("experiment:stale", course_id="copied", due_at="2026-05-14T23:59:59+08:00"),
    ]
    selected, hidden = filter_tasks_with_hidden(tasks, courses, now)
    assert [item.id for item in selected] == ["homework:a1"]
    counts = {"not_submitted_count": 4, "upcoming_count": 1, "late_submittable_count": 1}
    assert hidden == {
        "ended_course_count": 2,
        "not_submitted_count": 5,
        "upcoming_count": 1,
        "late_submittable_count": 1,
        "courses": [
            {"id": "ended_early", "name": "课程ended_early", "end_at": "2026-11-28T23:59:59+08:00", **counts},
            {
                "id": "copied", "name": "课程copied", "end_at": "2023-05-28T23:59:59+08:00",
                "not_submitted_count": 1, "upcoming_count": 0, "late_submittable_count": 0,
            },
        ],
    }

    # The summary follows the caller's other filters.
    for filters in ({"course_ids": {"active"}}, {"states": {"submitted"}}):
        assert filter_tasks_with_hidden(tasks, courses, now, **filters)[1]["not_submitted_count"] == 0
    assert filter_tasks_with_hidden(tasks, courses, now, types={"experiment"})[1]["courses"][0]["id"] == "copied"

    everything, nothing_hidden = filter_tasks_with_hidden(tasks, courses, now, active_courses_only=False)
    assert len(everything) == len(tasks)
    assert nothing_hidden["ended_course_count"] == nothing_hidden["not_submitted_count"] == 0


@pytest.mark.parametrize(("delay_submit", "extension_ms", "hours_after_due", "is_open", "late_due_at"), [
    (1, 0, 24 * 20, True, None),  # 0 means no limit
    (1, None, 1, True, None),
    (1, 7200000, 1, True, "2026-10-16T01:59:59+08:00"),
    (1, 7200000, 2, False, "2026-10-16T01:59:59+08:00"),
    (0, 3600000, 0.5, False, None),  # a leftover extension does not matter when late submission is off
])
def test_late_submission_follows_the_extension(delay_submit, extension_ms, hours_after_due, is_open, late_due_at) -> None:
    item = homework_item(end="2026-10-15T23:59:59")
    item.update(delaySubmit=delay_submit, delaySubmitExtendedTime=extension_ms)
    late = normalize_homework(item, course(), BASE_URL)
    now = datetime(2026, 10, 15, 23, 59, 59, tzinfo=CHINA_TZ) + timedelta(hours=hours_after_due)
    body = task_to_api(late, now)
    assert (body["late_submission_allowed"], body["late_due_at"]) == (is_open, late_due_at)
    hidden = filter_tasks_with_hidden([late], [course(end="2026-10-01T23:59:59")], now)[1]
    assert hidden["late_submittable_count"] == int(is_open)
