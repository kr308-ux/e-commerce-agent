import unittest
from unittest.mock import Mock

from ziniao_automation.actions.collaboration_sync import TargetCollaborationSync
from ziniao_automation.actions.creator_contact import CreatorContactWorkflow
from ziniao_automation.actions.page_probe import on_page_change
from ziniao_automation.errors import ZiniaoWorkflowError

SELLER = "https://seller.us.tiktokshopglobalselling.com"
TARGET = SELLER + "/affiliate/collaboration/target-invitation"


class PageProbeTests(unittest.TestCase):
    def test_seller_and_affiliate_list_only(self):
        for url in (
            TARGET,
            TARGET + "/?tab=1",
            TARGET.replace("seller.us", "affiliate"),
        ):
            self.assertTrue(TargetCollaborationSync._is_target_url(url))
            self.assertEqual(TargetCollaborationSync._affiliate_url_rank(url), 500)
        for url in (
            TARGET + "/detail",
            SELLER + "/login?next=" + TARGET,
            TARGET.replace(".com/", ".com.invalid/"),
        ):
            self.assertFalse(TargetCollaborationSync._is_target_url(url))

    def test_bridge_can_land_directly_on_seller_list(self):
        driver = Mock(current_url=SELLER)
        sync = TargetCollaborationSync(driver)
        sync._activate_target_window = Mock(return_value=False)
        sync._affiliate_window = Mock(return_value=None)

        def navigate():
            driver.current_url = TARGET
            return "seller"

        sync._open_affiliate_from_store = navigate
        sync._wait_for_document = Mock()
        self.assertEqual(sync.open_target_page(), TARGET)
        driver.get.assert_not_called()

    def test_selected_filter_does_not_click_table_status(self):
        driver = Mock(current_url=TARGET)
        box = Mock(rect={"width": 120, "height": 40})
        driver.find_elements.return_value = [box]
        box.find_elements.side_effect = lambda by, sel: [
            Mock(text="状态" if sel.endswith("prefix") else "进行中")
        ]
        sync = TargetCollaborationSync(driver)
        sync.activate_in_progress()
        box.click.assert_not_called()
        sync._table_root = Mock(return_value=Mock())
        driver.execute_script.return_value = {"records": [{"group_status": 2}]}
        with self.assertRaises(ZiniaoWorkflowError):
            sync._read_snapshot()

    def test_old_progress_tab(self):
        sync = TargetCollaborationSync(Mock(current_url=TARGET))
        sync._status_filter = Mock(return_value=None)
        tab = Mock()
        tab.get_attribute.return_value = "true"
        sync._in_progress_tab = Mock(return_value=tab)
        sync.activate_in_progress()
        tab.click.assert_not_called()

    def test_search_score_and_ambiguous_tie(self):
        workflow = CreatorContactWorkflow(Mock())

        def field(label):
            e = Mock()
            e.get_attribute.side_effect = {"placeholder": label}.get
            return e

        target = field("Search creators")
        fields = [field("Search products"), target]
        workflow._visible_find_creators_search_inputs = Mock(return_value=fields)
        self.assertIs(workflow._rank_search_input(), target)
        fields.append(field("搜索达人"))
        self.assertIsNone(workflow._rank_search_input())

    def test_dom_wakeup_is_not_success(self):
        driver = Mock()
        probe = on_page_change(Mock(side_effect=[False, "ready"]))
        self.assertFalse(probe(driver))
        self.assertEqual(probe(driver), "ready")
        driver.execute_async_script.assert_called_once()

    def test_detail_and_old_tabs_do_not_match_list_click(self):
        driver = Mock(
            current_url=SELLER + "/affiliate/creator/detail?next=/affiliate/creator",
            current_window_handle="new",
            window_handles=["old", "new"],
        )
        workflow = CreatorContactWorkflow(driver)
        workflow._window_targets = Mock(
            return_value={"old": {"url": SELLER + "/affiliate/creator"}}
        )
        self.assertFalse(
            workflow._activate_window_matching(
                ("/affiliate/creator",), preferred_handles=("new",)
            )
        )

    def test_overlay_requires_revalidation_before_second_click(self):
        from selenium.common.exceptions import ElementClickInterceptedException

        driver = Mock()
        workflow = CreatorContactWorkflow(driver)
        workflow._random_pause = Mock()
        element = Mock()
        element.click.side_effect = ElementClickInterceptedException()
        validator = Mock(side_effect=[True, True, False])
        with self.assertRaises(ZiniaoWorkflowError):
            workflow._click(element, validator=validator)
        element.click.assert_called_once()
