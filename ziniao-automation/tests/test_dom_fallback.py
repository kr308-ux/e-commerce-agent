from __future__ import annotations

import unittest

from ziniao_automation.dom_fallback import (
    is_dom_failure_message,
)


class LocalDomFallbackTests(unittest.TestCase):
    def test_only_dom_failures_are_eligible(self) -> None:
        self.assertTrue(is_dom_failure_message("页面未显示搜索框"))
        self.assertFalse(
            is_dom_failure_message("invitationGroupId 与任务不一致")
        )
