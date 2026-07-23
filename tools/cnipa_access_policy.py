# -*- coding: utf-8 -*-
"""国知局公开网页自动化的保守访问策略。

本模块只实现安全边界和可测试的停止条件，不实现验证码、登录或风控绕过。
调用方一旦检测到访问限制，必须终止本轮任务，不自动重试，也不切换代理/IP。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse


CNIPA_PUBLICATION_HOST = "epub.cnipa.gov.cn"
CNIPA_PSS_HOST = "pss-system.cponline.cnipa.gov.cn"
MIN_REQUEST_INTERVAL_SECONDS = 12.0
MAX_INTERACTIVE_DOCUMENTS = 1
TERMINAL_BLANK_RESULT_GRACE_SECONDS = 5.0

_CN_PUBLICATION_RE = re.compile(r"^CN\d{7,12}[A-Z]\d?$", re.IGNORECASE)
_CAPTCHA_MARKERS = (
    "验证码",
    "人机验证",
    "安全验证",
    "captcha",
)
_FREQUENCY_MARKERS = (
    "访问过于频繁",
    "访问频繁",
    "操作过于频繁",
    "操作频繁",
    "请求过于频繁",
    "请求频繁",
    "访问受限",
    "触发安全防护规则",
    "ip受限",
    "ip 已被限制",
    "too many requests",
    "access denied",
    "rate limit",
)


class CnipaAccessStopError(RuntimeError):
    """表示网站已要求停止自动访问；调用方不得自动重试。"""


@dataclass(frozen=True)
class BlockedResponse:
    status: int
    url: str


def normalize_cn_publication_number(value: str) -> str:
    """规范并校验中国专利公开号/公告号；不接受任意 URL 或检索表达式。"""
    normalized = re.sub(r"[\s\-]", "", (value or "").strip()).upper()
    if not _CN_PUBLICATION_RE.fullmatch(normalized):
        raise ValueError(
            "invalid CN publication number: expected e.g. CN122197993A or CN112345678B"
        )
    return normalized


def is_cnipa_host(hostname: str | None) -> bool:
    host = (hostname or "").strip(".").lower()
    return host == "cnipa.gov.cn" or host.endswith(".cnipa.gov.cn")


def require_publication_url(url: str) -> str:
    """仅允许国知局专利公布公告主机上的 HTTP(S) URL。"""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("CNIPA publication URL must use http or https")
    if parsed.username or parsed.password:
        raise ValueError("credentials in URL are forbidden")
    if (parsed.hostname or "").lower() != CNIPA_PUBLICATION_HOST:
        raise ValueError("off-site URL is forbidden for CNIPA publication automation")
    return url


def detect_access_stop(
    *,
    blocked_responses: list[BlockedResponse] | tuple[BlockedResponse, ...] = (),
    current_url: str = "",
    title: str = "",
    body_text: str = "",
    has_password_form: bool = False,
    allow_manual_captcha: bool = False,
    allow_manual_authentication: bool = False,
) -> str | None:
    """返回必须停止的原因；无停止信号时返回 ``None``。"""
    for response in blocked_responses:
        if response.status in {401, 403, 412, 429, 503} and is_cnipa_host(
            urlparse(response.url).hostname
        ):
            return f"CNIPA returned HTTP {response.status}: {response.url}"

    parsed = urlparse(current_url)
    path_and_query = f"{parsed.path}?{parsed.query}".lower()
    combined = f"{title}\n{body_text}".lower()
    if not allow_manual_authentication and (
        "/login" in path_and_query or "login.do" in path_and_query
    ):
        return f"CNIPA redirected to a login page: {current_url}"
    if has_password_form and not allow_manual_authentication:
        return "CNIPA page requires authentication"
    for marker in _FREQUENCY_MARKERS:
        if marker.lower() in combined:
            return f"CNIPA access-control marker detected: {marker}"
    if not allow_manual_captcha:
        for marker in _CAPTCHA_MARKERS:
            if marker.lower() in combined:
                return f"CNIPA access-control marker detected: {marker}"
    return None


def detect_terminal_blank_result(
    *,
    current_url: str,
    ready_state: str,
    title: str,
    body_text: str,
    persisted_seconds: float,
) -> str | None:
    """识别 PSS 检索结果页在加载完成后持续空白的终止条件。

    空白页本身不能证明已触发风控，也不能证明检索成功。仅当官方 PSS 的
    ``/retrieveList`` 页面已处于 ``complete``、标题和正文均为空且持续达到
    宽限时间时才返回原因，以免把正常的瞬时加载过程误判为失败。
    """
    parsed = urlparse(current_url)
    if (parsed.hostname or "").lower() != CNIPA_PSS_HOST:
        return None
    if not parsed.path.lower().endswith("/retrievelist"):
        return None
    if (ready_state or "").strip().lower() != "complete":
        return None
    if (title or "").strip() or (body_text or "").strip():
        return None
    if persisted_seconds < TERMINAL_BLANK_RESULT_GRACE_SECONDS:
        return None
    return (
        "CNIPA PSS retrieveList remained blank after load completion for "
        f"{persisted_seconds:.1f} seconds; the cause is ambiguous "
        "(frontend, network, service, or access control), so retrieval success cannot be asserted"
    )


def install_response_monitor(page) -> list[BlockedResponse]:
    """记录 CNIPA 401/403/429 响应；仅保存最小审计信息。"""
    blocked: list[BlockedResponse] = []

    def _on_response(response) -> None:
        try:
            status = int(response.status)
            url = str(response.url)
            if status in {401, 403, 412, 429, 503} and is_cnipa_host(
                urlparse(url).hostname
            ):
                blocked.append(BlockedResponse(status=status, url=url))
        except Exception:
            # 监听器不能干扰浏览器事件循环；页面检查仍会捕获可见限制提示。
            return

    page.on("response", _on_response)
    return blocked


def assert_page_access_allowed(
    page,
    blocked_responses: list[BlockedResponse],
    *,
    allow_manual_captcha: bool = False,
    allow_manual_authentication: bool = False,
) -> None:
    """检查当前页面；命中限制时抛出不可重试异常。"""
    current_url = str(getattr(page, "url", "") or "")
    if current_url and current_url != "about:blank":
        parsed = urlparse(current_url)
        hostname = parsed.hostname
        if parsed.scheme == "blob":
            hostname = urlparse(current_url[5:]).hostname
        if not is_cnipa_host(hostname):
            raise CnipaAccessStopError(
                f"CNIPA flow navigated off the official cnipa.gov.cn domain: {current_url}"
            )

    try:
        title = page.title()
    except Exception:
        title = ""
    try:
        body_text = page.locator("body").inner_text(timeout=3_000)[:100_000]
    except Exception:
        body_text = ""
    try:
        has_password_form = page.locator("input[type='password']").count() > 0
    except Exception:
        has_password_form = False

    reason = detect_access_stop(
        blocked_responses=blocked_responses,
        current_url=current_url,
        title=title,
        body_text=body_text,
        has_password_form=has_password_form,
        allow_manual_captcha=allow_manual_captcha,
        allow_manual_authentication=allow_manual_authentication,
    )
    if reason:
        raise CnipaAccessStopError(
            reason + "; stopped without retry, CAPTCHA solving, proxy rotation, or login automation"
        )
