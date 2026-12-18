from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from creator_contact.services.browser_memory_guard import (
    BrowserMemoryGuard, BrowserMemoryGuardError,
)


class _Driver:
    def __init__(self, heap_mb: float):
        self.heap_mb = heap_mb
        self.window_handles = ["search"]
        self.current_window_handle = "search"
        self.current_url = (
            "https://affiliate.tiktokshop.com/affiliate/creator"
        )
        self.switch_to = Mock()

    def execute_cdp_cmd(self, command, _arguments):
        if command == "Performance.enable":
            return {}
        if command == "Target.getTargets":
            return {"targetInfos": [{"type": "page", "targetId": "search",
                    "url": "https://affiliate.tiktokshop.com/affiliate/creator"}]}
        return {
            "metrics": [
                {
                    "name": "JSHeapUsedSize",
                    "value": self.heap_mb * 1024 * 1024,
                },
                {"name": "Nodes", "value": 100},
            ]
        }


class _Session:
    def __init__(self, heap_mb: float):
        self.driver = _Driver(heap_mb)
        self.shutdown_called = False
        self.started = SimpleNamespace(debugging_port=9222)

    def shutdown_store(self):
        self.shutdown_called = True


class _Cache:
    def __init__(self):
        self.invalidated = []
        self.probe = Mock(side_effect=[SimpleNamespace(browser_id="old"), None])

    def invalidate(self, store_id):
        self.invalidated.append(store_id)


class _Connection:
    def __init__(self, heap_mb: float, mode: str = "reused"):
        self.session = _Session(heap_mb)
        self.connection_mode = mode
        self.cache = _Cache()
        self.closed = False

    def close(self):
        self.closed = True


class BrowserMemoryGuardTests(SimpleTestCase):
    def _guard(self, *connections):
        iterator = iter(connections)
        settings = SimpleNamespace(
            browser_max_js_heap_mb=700,
            browser_recycle_after_creators=2,
        )
        return BrowserMemoryGuard(
            settings=settings,
            connector=lambda _settings, _store_id: next(iterator),
            simulation_recycle=True,
        )

    def test_recycles_after_two_creators(self):
        first = _Connection(594)
        second = _Connection(734)
        guard = self._guard(first, second)

        first_evidence = guard.after_creator("store-1")
        second_evidence = guard.after_creator("store-1")

        self.assertFalse(first_evidence["recycled"])
        self.assertTrue(second_evidence["recycled"])
        self.assertIn("CREATOR_BATCH_LIMIT", second_evidence["recycleReason"])
        self.assertTrue(second.session.shutdown_called)
        self.assertEqual(second.cache.invalidated, ["store-1"])
        self.assertTrue(first.closed)
        self.assertTrue(second.closed)
        self.assertTrue(second_evidence["oldBrowserClosed"])

    def test_recycles_early_when_heap_reaches_guard_threshold(self):
        connection = _Connection(701)
        guard = self._guard(connection)

        evidence = guard.after_creator("store-1")

        self.assertTrue(evidence["recycled"])
        self.assertIn("JS_HEAP_THRESHOLD", evidence["recycleReason"])

    def test_new_session_is_treated_as_recovery_without_stopping_it(self):
        connection = _Connection(100, mode="started")
        guard = self._guard(connection)

        evidence = guard.after_creator("store-1")

        self.assertTrue(evidence["recycled"])
        self.assertIn("BROWSER_SESSION_RECREATED", evidence["recycleReason"])
        self.assertFalse(connection.session.shutdown_called)

    def test_simulation_started_connection_still_recycles_after_two_creators(self):
        connection = _Connection(100, mode="started")
        guard = self._guard()
        self.assertFalse(guard.after_creator("store-1", connection=connection)["recycled"])
        self.assertTrue(guard.after_creator("store-1", connection=connection)["recycled"])
        self.assertTrue(connection.session.shutdown_called)
        self.assertFalse(connection.closed)

    def test_unavailable_metrics_recycles_even_before_batch_limit(self):
        connection = _Connection(100)
        connection.session.driver.execute_cdp_cmd = Mock(side_effect=RuntimeError("renderer disconnected"))
        evidence = self._guard(connection).after_creator("store-1")
        self.assertIn("MEMORY_METRICS_UNAVAILABLE", evidence["recycleReason"])
        self.assertTrue(connection.session.shutdown_called)

    def test_missing_heap_metric_is_not_treated_as_zero(self):
        connection = _Connection(100)
        connection.session.driver.execute_cdp_cmd = Mock(return_value={})
        evidence = self._guard(connection).after_creator("store-1")
        self.assertEqual(evidence["metricError"], "JS_HEAP_UNAVAILABLE")
        self.assertTrue(evidence["recycled"])

    def test_connection_failure_is_reported_as_guard_error(self):
        guard = self._guard()
        guard.connector = Mock(side_effect=RuntimeError("cannot attach"))
        with self.assertRaisesRegex(BrowserMemoryGuardError, "cannot attach"):
            guard.after_creator("store-1")

    def test_stop_failure_does_not_invalidate_or_reset_counter(self):
        connection = _Connection(701)
        connection.session.shutdown_store = Mock(side_effect=RuntimeError("stop failed"))
        guard = self._guard(connection)
        with self.assertRaises(BrowserMemoryGuardError):
            guard.after_creator("store-1")
        self.assertEqual(connection.cache.invalidated, [])
        self.assertEqual(guard.processed_since_recycle, 1)
        self.assertTrue(connection.closed)

    def test_old_browser_must_close_before_recycle_is_successful(self):
        connection = _Connection(701)
        connection.cache.probe = Mock(return_value=SimpleNamespace(browser_id="old"))
        guard = self._guard(connection)
        with patch("creator_contact.services.browser_memory_guard.time.monotonic", side_effect=[0, 11]):
            with self.assertRaisesRegex(BrowserMemoryGuardError, "旧浏览器仍在运行"):
                guard.after_creator("store-1")
        self.assertEqual(connection.cache.invalidated, [])

    def test_metrics_select_search_tab_instead_of_seller_home(self):
        connection = _Connection(100)
        connection.session.driver.current_window_handle = "home"
        connection.session.driver.current_url = "https://seller.test/home"
        connection.session.driver.window_handles = ["home", "search"]
        connection.session.driver.switch_to.window.side_effect = (
            lambda handle: setattr(
                connection.session.driver,
                "current_url",
                (
                    "https://affiliate.tiktokshop.com/affiliate/creator"
                    if handle == "search"
                    else "https://seller.test/home"
                ),
            )
        )
        self._guard(connection).after_creator("store-1")
        connection.session.driver.switch_to.window.assert_called_once_with("search")

    def test_missing_creator_search_page_fails_closed_and_recycles(self):
        connection = _Connection(100)
        driver = connection.session.driver
        driver.current_url = "https://seller.test/home"
        driver.execute_cdp_cmd = Mock(side_effect=lambda command, _arguments: (
            {"targetInfos": [{
                "type": "page",
                "targetId": "home",
                "url": "https://seller.test/home",
            }]}
            if command == "Target.getTargets"
            else {}
        ))

        evidence = self._guard(connection).after_creator("store-1")

        self.assertEqual(
            evidence["metricError"],
            "CREATOR_SEARCH_PAGE_UNAVAILABLE",
        )
        self.assertTrue(evidence["recycled"])
        self.assertTrue(connection.session.shutdown_called)

    def test_failed_creator_forces_recycle_without_replaying_creator(self):
        connection = _Connection(100)
        evidence = self._guard(connection).after_creator("store-1", force_recycle=True)
        self.assertIn("CREATOR_WORKFLOW_FAILED", evidence["recycleReason"])
        self.assertTrue(connection.session.shutdown_called)

    def test_resident_40_creators_and_failures_keep_browser(self):
        guard = BrowserMemoryGuard(settings=self._guard().settings, connector=Mock())
        connection = _Connection(701)
        for index in range(40):
            result = guard.after_creator("store-1", connection=connection,
                                         force_recycle=index % 3 == 0)
            self.assertFalse(result["recycled"])
            self.assertTrue(result["memoryPressure"])
        self.assertFalse(connection.session.shutdown_called)
        self.assertEqual(connection.cache.invalidated, [])
