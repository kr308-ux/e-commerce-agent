"""Reuse previously verified local browser locators."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable

from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement

from shared.logger import JsonlAuditLogger, project_log_root
from shared.runtime_paths import APP_HOME

from .adaptive_locator import (
    AdaptiveLocatorEngine,
    AdaptiveLocatorStore,
    PersistedLocatorAttempt,
)


DOM_FAILURE_MARKERS = (
    "未找到",
    "未显示",
    "未出现",
    "不可用",
    "页面",
    "搜索框",
    "按钮",
    "标签页",
    "抽屉",
    "对话框",
    "弹窗",
    "超时",
    "未进入",
    "未打开",
    "无法重新定位",
    "连续重绘",
)


def is_dom_failure_message(message: object) -> bool:
    normalized = str(message or "")
    return any(marker in normalized for marker in DOM_FAILURE_MARKERS)


class LocalDomFallback:
    """Only use cached recipes that pass local checks."""

    def __init__(
        self,
        *,
        task_id: str = "",
        session_id: str = "",
        log_root: str | os.PathLike[str] | Path | None = None,
        locator_cache_path: str | os.PathLike[str] | Path | None = None,
    ) -> None:
        self._events: list[dict[str, Any]] = []
        project_root = APP_HOME
        cache_path = (
            Path(locator_cache_path)
            if locator_cache_path is not None
            else project_root
            / "temporary"
            / "ziniao-adaptive-locators.sqlite3"
        )
        self.locator_store = AdaptiveLocatorStore(cache_path)
        self.locator_engine = AdaptiveLocatorEngine(
            self.locator_store,
        )
        self.audit_logger = JsonlAuditLogger(
            root=(
                Path(log_root)
                if log_root is not None
                else project_log_root(project_root)
            ),
            category="regular",
            component="local-locator",
            task_id=task_id,
            session_id=session_id,
        )

    @classmethod
    def from_env(
        cls,
        *,
        task_id: str = "",
        session_id: str = "",
    ) -> "LocalDomFallback":
        return cls(
            locator_cache_path=os.getenv(
                "ZINIAO_ADAPTIVE_LOCATOR_PATH",
                "",
            )
            or None,
            task_id=task_id,
            session_id=session_id,
        )

    def consume_events(self) -> list[dict[str, Any]]:
        events = list(self._events)
        self._events.clear()
        return events

    def _record_event(self, event: dict[str, Any]) -> None:
        self._events.append(event)
        self.audit_logger.write(
            "dom_fallback_result",
            status=str(event.get("status") or "").upper(),
            operation=str(
                event.get("purpose")
                or event.get("step")
                or event.get("kind")
                or "dom_fallback"
            ),
            output_content=event,
        )

    def begin_persisted_attempt(
        self,
        driver: WebDriver,
        *,
        purpose: str,
        attempted_selectors: Iterable[tuple[str, str]],
    ) -> PersistedLocatorAttempt | None:
        try:
            return self.locator_engine.begin_persisted_attempt(
                driver,
                purpose=purpose,
                attempted_selector_count=len(tuple(attempted_selectors)),
            )
        except Exception:
            return None

    def probe_persisted(
        self,
        driver: WebDriver,
        attempt: PersistedLocatorAttempt | None,
    ) -> WebElement | None:
        if attempt is None:
            return None
        try:
            result = self.locator_engine.probe_persisted(driver, attempt)
        except Exception:
            return None
        if result.element is not None:
            self._record_event(result.event)
        return result.element

    def finalize_persisted_timeout(
        self,
        attempt: PersistedLocatorAttempt | None,
    ) -> None:
        if attempt is None:
            return
        try:
            event = self.locator_engine.finalize_persisted_timeout(
                attempt
            )
        except Exception:
            return
        if event.get("structuralFailureCount"):
            self._record_event(event)

    def locate_persisted(
        self,
        driver: WebDriver,
        *,
        purpose: str,
        attempted_selectors: Iterable[tuple[str, str]],
    ) -> WebElement | None:
        """Try cached local recipes."""
        try:
            result = self.locator_engine.locate_persisted(
                driver,
                purpose=purpose,
                attempted_selector_count=len(tuple(attempted_selectors)),
            )
        except Exception:
            return None
        if result.element is not None:
            self._record_event(result.event)
        return result.element
