# -*- coding: utf-8 -*-
"""国知局专利公布公告系统的低频、交互式检索。

本工具使用默认 Chromium 指纹和页面上的正常点击/键盘操作，不隐藏自动化特征，
不执行脚本强制提交，不处理验证码，不自动登录，不切换代理。出现 401/403/429、
验证码、频控或登录要求时立即停止且不重试。多词低频复用请使用
``cnipa_epub_search.py``；批量数据需求应改走国知局数据资源公共服务系统。

环境变量：
  EPUB_HOME_MAX_WAIT_SEC  等待公开检索框的最长时间，默认 45，范围 10..90 秒
  PLAYWRIGHT_HEADED       设为 1 时使用有界面 Chromium（不会用于人工解验证码）
  EPUB_RESULT_HTML        结果页 HTML 完整路径
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, TextIO

from playwright.sync_api import Browser, BrowserContext, Error, Page, Playwright, sync_playwright

from cnipa_access_policy import (
    CnipaAccessStopError,
    assert_page_access_allowed,
    install_response_monitor,
)
from cnipa_epub_parse import EpubSearchHit, hits_to_jsonable, parse_search_result_html


def _ensure_utf8_stdio() -> None:
    """减轻 Windows 终端下 JSON 中文乱码（与 cnipa_epub_search.py 一致）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError, TypeError):
            pass


EPUB_BASE = "http://epub.cnipa.gov.cn/"
def _max_wait_sec() -> float:
    raw = os.environ.get("EPUB_HOME_MAX_WAIT_SEC", "45")
    try:
        return min(90.0, max(10.0, float(raw)))
    except ValueError as exc:
        raise ValueError("EPUB_HOME_MAX_WAIT_SEC must be a number") from exc


def _headed() -> bool:
    return os.environ.get("PLAYWRIGHT_HEADED", "").strip() in ("1", "true", "yes")


def default_result_html_path() -> Path:
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    return Path(__file__).resolve().parent / f"_last_result_{ts}.html"


def wait_for_epub_home_ready(
    page: Page,
    *,
    response_monitor: list | None = None,
    max_wait_sec: float | None = None,
) -> None:
    limit = max_wait_sec if max_wait_sec is not None else _max_wait_sec()
    monitor = response_monitor if response_monitor is not None else install_response_monitor(page)
    page.goto(EPUB_BASE, wait_until="domcontentloaded", timeout=60_000)
    assert_page_access_allowed(page, monitor)
    elapsed = 0.0
    step = 1.0
    while elapsed < limit:
        page.wait_for_timeout(int(step * 1000))
        elapsed += step
        assert_page_access_allowed(page, monitor)
        if page.query_selector("#searchStr"):
            return
    raise TimeoutError(
        f"{limit:g}s 内未出现公开检索框 #searchStr；本轮停止，不自动重试或处理验证页面"
    )


def _wait_result_page_settled(page: Page, response_monitor: list) -> None:
    try:
        page.wait_for_load_state("load", timeout=15_000)
    except Exception:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=10_000)
    except Exception:
        pass
    page.wait_for_timeout(800)
    assert_page_access_allowed(page, response_monitor)


def _safe_page_content(page: Page, *, max_attempts: int = 2) -> str:
    last_err: Exception | None = None
    for i in range(max_attempts):
        try:
            return page.content()
        except Error as e:
            msg = str(e).lower()
            last_err = e
            if "navigating" not in msg and "changing" not in msg:
                raise
            try:
                page.wait_for_load_state("load", timeout=8_000)
            except Exception:
                pass
            page.wait_for_timeout(400 + 200 * i)
    if last_err:
        raise last_err
    raise RuntimeError("_safe_page_content: 未返回内容")


def _first_visible(page: Page, selectors: tuple[str, ...]):
    for selector in selectors:
        locator = page.locator(selector)
        try:
            for index in range(min(locator.count(), 5)):
                candidate = locator.nth(index)
                if candidate.is_visible():
                    return candidate
        except Exception:
            continue
    return None


def submit_index_search(page: Page, keyword: str, response_monitor: list) -> None:
    page.fill("#searchStr", keyword)
    submit = _first_visible(
        page,
        (
            "#indexForm button[type='submit']",
            "#indexForm input[type='submit']",
            "#indexForm button",
            "#indexForm .search-btn",
            "#indexForm [onclick*='search']",
        ),
    )
    if submit is not None:
        submit.click(timeout=15_000)
    else:
        # 键盘回车属于正常的页面交互；禁止 form.submit()/evaluate 强制绕过前端流程。
        page.locator("#searchStr").press("Enter")
    _wait_result_page_settled(page, response_monitor)


def fetch_epub_result_html(
    keyword: str,
    *,
    playwright_factory: Callable[[], Playwright] | None = None,
) -> str:
    """
    只拉取检索结果页 HTML，不在此函数内做正文解析。
    解析请使用 ``cnipa_epub_parse.parse_search_result_html(html)``。
    """
    pw_gen = playwright_factory or sync_playwright
    with pw_gen() as p:
        browser = _launch_browser(p)
        context = _new_context(browser)
        try:
            page = context.new_page()
            monitor = install_response_monitor(page)
            wait_for_epub_home_ready(page, response_monitor=monitor)
            submit_index_search(page, keyword, monitor)
            return _safe_page_content(page)
        finally:
            context.close()
            browser.close()


def search_epub_keyword(
    keyword: str,
    *,
    playwright_factory: Callable[[], Playwright] | None = None,
) -> tuple[str, list[EpubSearchHit]]:
    html = fetch_epub_result_html(keyword, playwright_factory=playwright_factory)
    return html, parse_search_result_html(html)


def search_epub_keyword_with_page(
    page: Page,
    keyword: str,
    *,
    response_monitor: list | None = None,
) -> tuple[str, list[EpubSearchHit]]:
    monitor = response_monitor if response_monitor is not None else install_response_monitor(page)
    wait_for_epub_home_ready(page, response_monitor=monitor)
    submit_index_search(page, keyword, monitor)
    html = _safe_page_content(page)
    return html, parse_search_result_html(html)


def _launch_browser(p: Playwright) -> Browser:
    return p.chromium.launch(headless=not _headed())


def _new_context(browser: Browser) -> BrowserContext:
    return browser.new_context(
        locale="zh-CN",
        accept_downloads=True,
    )


def _dump_home_debug() -> None:
    """调试：仅拉取首页并保存 WAF 通过后 HTML。"""
    out = Path(__file__).resolve().parent / "_last_home.html"
    with sync_playwright() as p:
        browser = _launch_browser(p)
        context = _new_context(browser)
        page = context.new_page()
        monitor = install_response_monitor(page)
        try:
            wait_for_epub_home_ready(page, response_monitor=monitor)
            out.write_text(page.content(), encoding="utf-8")
            print("已保存:", out)
        finally:
            context.close()
            browser.close()


def _usage(stream: TextIO = sys.stderr) -> None:
    print("usage: python tools/cnipa_epub_crawler.py <keyword>", file=stream)
    print("       python tools/cnipa_epub_crawler.py --dump-home", file=stream)
    print("one quoted keyword is submitted as a single CNIPA query; result HTML is saved.", file=stream)


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    argv = [a for a in (argv if argv is not None else sys.argv[1:]) if a.strip()]
    if argv in (["-h"], ["--help"]):
        _usage(sys.stdout)
        return 0
    if argv in (["--dump-home"], ["-d"]):
        _dump_home_debug()
        return 0
    unknown_options = [arg for arg in argv if arg.startswith("-")]
    if unknown_options:
        print("ERROR: unknown option(s): %s" % ", ".join(unknown_options), file=sys.stderr)
        _usage()
        return 2
    if len(argv) != 1:
        print("ERROR: provide exactly one quoted keyword.", file=sys.stderr)
        _usage()
        return 2
    kw = argv[0].strip()
    try:
        out_html, hits = search_epub_keyword(kw)
    except CnipaAccessStopError as e:
        print("CNIPA_ACCESS_STOP:", e, file=sys.stderr)
        return 3
    except Exception as e:
        print("CNIPA_EPUB_ERROR:", e, file=sys.stderr)
        return 1
    out_path = Path(
        os.environ.get("EPUB_RESULT_HTML", "").strip() or default_result_html_path()
    )
    out_path = out_path.expanduser().resolve()
    out_path.write_text(out_html, encoding="utf-8")
    print(
        "结果页长度",
        len(out_html),
        "解析条目数",
        len(hits),
        file=sys.stderr,
        flush=True,
    )
    print("结果页 HTML 已保存:", out_path, file=sys.stderr, flush=True)
    print(
        "EPUB_HITS_JSON:",
        json.dumps(hits_to_jsonable(hits), ensure_ascii=False),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
