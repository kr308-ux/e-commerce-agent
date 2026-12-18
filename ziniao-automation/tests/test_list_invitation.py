from unittest import TestCase
from unittest.mock import Mock, patch
from types import SimpleNamespace

from ziniao_automation.actions.list_invitation import ListInvitation, run_invitation
from ziniao_automation.actions.accepted_collaboration import (
    AcceptedCollaborationWorkflow,
)
from ziniao_automation.errors import ZiniaoWorkflowError


class ListInviteTests(TestCase):
    def test_waits_for_stable_row_without_editing_readonly_field(self):
        workflow = ListInvitation(Mock())
        workflow.check_page = Mock()
        workflow._select_project = Mock()
        modal, field, row = Mock(), Mock(), Mock()
        field.rect = {"width": 150, "height": 30}
        modal.find_elements.return_value = [field]
        field.get_property.return_value = True
        workflow._visible_invitation_modal = Mock(return_value=modal)
        workflow._invitation_row = Mock(side_effect=[
            ZiniaoWorkflowError("loading"), row, row,
        ])
        workflow.choose("user", "project", "123")
        self.assertEqual(workflow._invitation_row.call_count, 3)
        field.clear.assert_not_called()
        field.send_keys.assert_not_called()
        workflow._select_project.assert_called_once()

    def test_login_ends_before_search(self):
        driver = Mock(
            current_url="https://seller.tiktokshopglobalselling.com/account/login"
        )
        args = SimpleNamespace(
            creator="test",
            store_id="1",
            invitation_group_id="11",
            invitation_name="test",
            confirm_send_invitation=True,
        )
        with (
            patch("ziniao_automation.config.ZiniaoSettings.from_env"),
            patch(
                "ziniao_automation.browser_connection.connect_reusable_store"
            ) as connect,
        ):
            connect.return_value.__enter__.return_value.session.driver = driver
            data = run_invitation(args)
        self.assertTrue(data["taskFatal"])
        self.assertEqual(data["errorCode"], "LOGIN_EXPIRED")
        driver.find_elements.assert_not_called()

    def test_ambiguous_rows_never_clicked(self):
        w = ListInvitation(Mock())
        w.check_page = Mock()
        w._is_visible = Mock(return_value=True)
        w.driver.find_elements.return_value = [Mock(), Mock()]
        self.assertFalse(w.row_button("target"))

    def test_no_greeting_without_card_receipt(self):
        w = AcceptedCollaborationWorkflow(Mock())
        w._accepted_creator = "creator"
        w._project_group_id = "123"
        w._click = Mock()
        with self.assertRaises(ZiniaoWorkflowError):
            w.greet_after_card(
                "creator",
                "hello",
                w.greeting_sha256("hello"),
                dict(creatorHandle="creator", invitationGroupId="123", cardSent=True),
            )
        w._click.assert_not_called()

    def test_conflict_is_scoped_and_closes_top_then_cancel(self):
        w = ListInvitation(Mock())
        w.check_page = Mock()
        dialog, picker, close, cancel = Mock(), Mock(), Mock(), Mock()
        dialog.text = "1 creators are already invited to collaborate\n@alice"
        w.driver.find_elements.return_value = [dialog]
        self.assertFalse(w.conflict_dialog("al"))
        self.assertIs(w.conflict_dialog("alice"), dialog)
        dialog.find_elements.return_value = [close]
        picker.find_elements.return_value = [cancel]
        w._visible_invitation_modal = Mock(side_effect=[picker, False])
        close.click.side_effect = lambda: setattr(w.driver.find_elements, "return_value", [])
        w._wait = lambda fn, **kw: fn(w.driver)
        w.close_conflict("alice", dialog)
        close.click.assert_called_once()
        cancel.click.assert_called_once()
        self.assertIn("取消", picker.find_elements.call_args.args[1])
