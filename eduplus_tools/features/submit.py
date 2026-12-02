"""作业提交/撤回（写操作，默认 dry-run）。

端点与 payload 已在真实 EDUPLUS 端到端实测确认：

- 存答案：PUT /api/course/hwAnswers/answer，JSON body {"homeworkQuestionId", "userAnswer"}，成功返回 True
- 交卷：POST /api/course/hwAnswerSheets?homeworkPublishId={publishedId}（参数走 query），成功返回 True（subStatus 0 -> 1）
- 撤回：PUT /api/course/hwAnswerSheets/cancle?homeworkId={homeworkId}（参数走 query），成功返回 True（subStatus 1 -> 0）

已实测确认的 userAnswer 字符串格式：
- 单选（qsnType=1）：单个大写选项字母，如 "A"
- 多选（qsnType=2）：拼接大写选项字母，如 "AB"、"BD"
- 判断（qsnType=3）："true" 或 "false"
- 简答（qsnType=7）：HTML 或纯文本字符串

所有函数默认 send=False，只返回请求计划 {"dry_run": True, method, url, payload}，
不访问网络；send=True 才真正发出并返回上游 data。
"""
from __future__ import annotations

from typing import Any

from ..core.client import EduplusClient
from .status import request_send, unwrap

SUBMIT_PATH = "/api/course/hwAnswerSheets"
WITHDRAW_PATH = "/api/course/hwAnswerSheets/cancle"  # 上游接口原拼写为 cancle，非笔误
ANSWER_PATH = "/api/course/hwAnswers/answer"


def _require_id(name: str, value: str) -> str:
    cleaned = value.strip() if isinstance(value, str) else ""
    if not cleaned:
        raise ValueError(f"{name} 不能为空")
    return cleaned


def submit_homework(
    client: EduplusClient,
    published_id: str,
    *,
    send: bool = False,
    referer: str | None = None,
) -> Any:
    """交卷。published_id 是 homeworks/published 列表里的 published.id。"""
    params = {"homeworkPublishId": _require_id("published_id", published_id)}
    if not send:
        return client.api_send(SUBMIT_PATH, params=params, send=False, referer=referer)
    return unwrap(
        request_send(client, method="POST", path=SUBMIT_PATH, params=params, referer=referer),
        "交卷",
    )


def withdraw_homework(
    client: EduplusClient,
    homework_id: str,
    *,
    send: bool = False,
    referer: str | None = None,
) -> Any:
    """撤回已提交的作业。homework_id 是 homeworkDTO 的 id（不是 publishedId）。"""
    params = {"homeworkId": _require_id("homework_id", homework_id)}
    if not send:
        return client.api_send(WITHDRAW_PATH, method="PUT", params=params, send=False, referer=referer)
    return unwrap(
        request_send(client, method="PUT", path=WITHDRAW_PATH, params=params, referer=referer),
        "撤回作业",
    )


def save_answer(
    client: EduplusClient,
    question_id: str,
    answer: Any,
    *,
    send: bool = False,
    referer: str | None = None,
) -> Any:
    """保存/更新单题答案（前端自动保存与手动保存均只发 homeworkQuestionId 与 userAnswer）。"""
    payload: dict[str, Any] = {
        "homeworkQuestionId": _require_id("question_id", question_id),
        "userAnswer": answer,
    }
    if not send:
        return client.api_send(ANSWER_PATH, method="PUT", payload=payload, send=False, referer=referer)
    return unwrap(
        request_send(client, method="PUT", path=ANSWER_PATH, payload=payload, referer=referer),
        "保存答案",
    )
