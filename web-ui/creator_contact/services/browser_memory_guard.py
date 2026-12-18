"""Bound reusable Ziniao browser memory between completed creators."""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


class BrowserMemoryGuardError(RuntimeError):
    """A completed creator cannot safely yield a reusable browser."""


class BrowserMemoryGuard:
    """Limit navigation reuse; JS heap is not a total-memory guarantee."""

    _CREATOR_SEARCH_PATHS = {
        "/connection/creator",
        "/affiliate/creator",
    }

    def __init__(
        self,
        *,
        settings: Any,
        connector: Any,
        simulation_recycle: bool = False,
    ) -> None:
        self.simulation_recycle = simulation_recycle
        self.settings = settings
        self.connector = connector
        self.processed_since_recycle = 0

    @classmethod
    def from_runtime(cls) -> "BrowserMemoryGuard":
        import sys

        from django.conf import settings as django_settings

        automation_src = (
            Path(django_settings.RESOURCE_ROOT)
            / "ziniao-automation"
            / "src"
        )
        if str(automation_src) not in sys.path:
            sys.path.insert(0, str(automation_src))
        from ziniao_automation.browser_connection import (  # noqa: PLC0415
            connect_reusable_store,
        )
        from ziniao_automation.config import ZiniaoSettings  # noqa: PLC0415

        return cls(
            settings=ZiniaoSettings.from_env(),
            connector=lambda config, store: connect_reusable_store(config, store, allow_start=False),
        )

    @staticmethod
    def _creator_search_path(value: object) -> str:
        path = urlsplit(str(value or "")).path.rstrip("/")
        return path if path in BrowserMemoryGuard._CREATOR_SEARCH_PATHS else ""

    @classmethod
    def _metrics(cls, driver: Any) -> dict[str, Any]:
        try:
            # A newly attached driver may select the seller home tab. Prefer
            # the retained creator search tab without navigating or minimizing.
            # If it cannot be identified, fail closed instead of sampling an
            # unrelated, usually much smaller seller-home renderer.
            handles = list(driver.window_handles)
            current_handle = driver.current_window_handle
            selected_path = cls._creator_search_path(driver.current_url)
            if not selected_path:
                targets = driver.execute_cdp_cmd("Target.getTargets", {})
                for target in targets.get("targetInfos", []):
                    target_path = cls._creator_search_path(target.get("url"))
                    if target.get("type") != "page" or not target_path:
                        continue
                    target_id = str(target.get("targetId") or "")
                    handle = next(
                        (
                            candidate
                            for candidate in (target_id, f"CDwindow-{target_id}")
                            if candidate in handles
                        ),
                        None,
                    )
                    if handle:
                        if handle != current_handle:
                            driver.switch_to.window(handle)
                        selected_path = cls._creator_search_path(driver.current_url)
                        if selected_path:
                            break
                if not selected_path:
                    for handle in handles:
                        try:
                            driver.switch_to.window(handle)
                            selected_path = cls._creator_search_path(
                                driver.current_url
                            )
                        except Exception:
                            continue
                        if selected_path:
                            break
            if not selected_path:
                if current_handle in handles:
                    try:
                        driver.switch_to.window(current_handle)
                    except Exception:
                        pass
                return {"metricError": "CREATOR_SEARCH_PAGE_UNAVAILABLE"}
            driver.execute_cdp_cmd("Performance.enable", {})
            rows = driver.execute_cdp_cmd(
                "Performance.getMetrics", {}
            ).get("metrics", [])
            metrics = {
                str(row.get("name")): row.get("value")
                for row in rows
                if isinstance(row, dict) and row.get("name")
            }
            heap_bytes = metrics.get("JSHeapUsedSize")
            if (
                isinstance(heap_bytes, bool)
                or not isinstance(heap_bytes, (int, float))
                or not math.isfinite(heap_bytes)
                or heap_bytes < 0
            ):
                return {"metricError": "JS_HEAP_UNAVAILABLE"}
            return {
                "metricPagePath": selected_path,
                "jsHeapUsedBytes": heap_bytes,
                "jsHeapUsedMb": round(float(heap_bytes) / 1024 / 1024, 1),
                "domNodes": metrics.get("Nodes"),
                "documents": metrics.get("Documents"),
                "eventListeners": metrics.get("JSEventListeners"),
            }
        except Exception as error:
            return {"metricError": type(error).__name__}

    def after_creator(
        self,
        store_id: str,
        *,
        connection: Any = None,
        creator_count: int = 1,
        force_recycle: bool = False,
    ) -> dict[str, Any]:
        """Record diagnostics; only the explicit memory simulation may close a store."""
        self.processed_since_recycle += creator_count
        owns_connection = connection is None
        try:
            if owns_connection:
                try:
                    connection = self.connector(self.settings, store_id)
                except Exception as error:
                    if self.simulation_recycle:
                        raise
                    return {"enabled": True, "strategy": "resident", "recycled": False,
                            "metricError": type(error).__name__, "warnings": ["ATTACH_FAILED"]}
            driver = connection.session.driver
            if driver is None:
                raise BrowserMemoryGuardError("紫鸟浏览器未返回可用驱动。")
            evidence: dict[str, Any] = {
                "enabled": True,
                "strategy": "restart",
                "measurementScope": "page_js_heap_not_total_memory",
                "connectionMode": connection.connection_mode,
                "processedSinceRecycle": self.processed_since_recycle,
                "maxJsHeapMb": self.settings.browser_max_js_heap_mb,
                "maxCreators": self.settings.browser_recycle_after_creators,
                **self._metrics(driver),
                "recycled": False,
                "recycleReason": "",
            }
            heap_bytes = evidence.get("jsHeapUsedBytes")
            reasons: list[str] = []
            if isinstance(heap_bytes, (int, float)) and heap_bytes >= (
                self.settings.browser_max_js_heap_mb * 1024 * 1024
            ):
                reasons.append("JS_HEAP_THRESHOLD")
            if evidence.get("metricError"):
                reasons.append("MEMORY_METRICS_UNAVAILABLE")
            if force_recycle:
                reasons.append("CREATOR_WORKFLOW_FAILED")
            if self.processed_since_recycle >= (
                self.settings.browser_recycle_after_creators
            ):
                reasons.append("CREATOR_BATCH_LIMIT")
            if owns_connection and connection.connection_mode == "started":
                # The prior browser was already unavailable (for example, a
                # crashed renderer). The new session is the recovery.
                reasons.append("BROWSER_SESSION_RECREATED")
            if not self.simulation_recycle:
                evidence["strategy"] = "resident"
                evidence["tabCount"] = len(driver.window_handles)
                if "JS_HEAP_THRESHOLD" in reasons:
                    try:
                        driver.execute_cdp_cmd("HeapProfiler.collectGarbage", {})
                        after = self._metrics(driver)
                        evidence["afterGC"] = after
                        evidence["memoryPressure"] = (
                            after.get("jsHeapUsedBytes", heap_bytes)
                            >= self.settings.browser_max_js_heap_mb * 1024 * 1024
                        )
                    except Exception as error:
                        evidence["gcError"] = type(error).__name__
                        evidence["memoryPressure"] = True
                evidence["warnings"] = [r for r in reasons if r != "CREATOR_BATCH_LIMIT"]
                if "CREATOR_BATCH_LIMIT" in reasons:
                    self.processed_since_recycle = 0
                return evidence
            if not reasons:
                return evidence

            fresh_healthy_session = (
                owns_connection
                and connection.connection_mode == "started"
                and not evidence.get("metricError")
                and "JS_HEAP_THRESHOLD" not in reasons
            )
            if not fresh_healthy_session:
                started = connection.session.started
                old_endpoint = connection.cache.probe(started.debugging_port)
                connection.session.shutdown_store()
                deadline = time.monotonic() + 10
                while True:
                    endpoint = connection.cache.probe(started.debugging_port)
                    if endpoint is None or (
                        old_endpoint is not None
                        and endpoint.browser_id != old_endpoint.browser_id
                    ):
                        break
                    if time.monotonic() >= deadline:
                        raise BrowserMemoryGuardError(
                            "关闭后旧浏览器仍在运行，已停止后续达人操作。"
                        )
                    time.sleep(0.25)
                connection.cache.invalidate(store_id)
                evidence["oldBrowserClosed"] = True
            evidence["recycled"] = True
            evidence["recycleReason"] = ",".join(reasons)
            self.processed_since_recycle = 0
            return evidence
        except BrowserMemoryGuardError:
            raise
        except Exception as error:
            raise BrowserMemoryGuardError(
                "达人处理完成后无法安全回收紫鸟浏览器："
                f"{type(error).__name__}: {error}"
            ) from error
        finally:
            if owns_connection and connection is not None:
                connection.close()
