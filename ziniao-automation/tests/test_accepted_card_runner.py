from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, Mock, patch

from ziniao_automation.accepted_card_runner import main
from ziniao_automation.errors import ZiniaoWorkflowError
from ziniao_automation.actions.creator_contact import WorkflowStepResult


class AcceptedCardRunnerTests(unittest.TestCase):
    def test_batch_uses_one_connection_and_one_project_page(self) -> None:
        self._check_batch(False)

    def test_reopens_once_before_send_and_rechecks_membership(self):
        self._check_batch(True)

    def _check_batch(self, blocked):
        driver = Mock()
        session = Mock(driver=driver)
        connection = MagicMock(
            session=session,
            connection_mode="reused",
            cache_persisted=True,
        )
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        workflow = Mock()
        workflow._cdp_click_recovery_count = 0
        workflow.close_project_accepted_creators_tab.return_value = {
            "projectAcceptedCreatorsTabClosed": True,
            "projectAcceptedCreatorsTabClosedHandle": "project-tab",
        }
        workflow.open_project_accepted_creators.return_value = (
            WorkflowStepResult(
                step=1,
                action="open_project_accepted_creators",
                success=True,
                evidence={
                    "acceptedCreatorsPageVisible": True,
                    "projectPageReused": True,
                },
            )
        )
        workflow.verify_creator_membership.side_effect = [
            WorkflowStepResult(
                step=2,
                action="verify_project_creator_membership",
                success=True,
                evidence={"projectMembershipVerified": True},
            ),
            WorkflowStepResult(
                step=2,
                action="verify_project_creator_membership",
                success=True,
                evidence={"projectMembershipVerified": True},
            ),
        ]
        workflow.open_creator_chat.side_effect = [
            WorkflowStepResult(
                step=2,
                action="open_accepted_creator_chat",
                success=True,
                evidence={"recipientVerified": True},
            ),
            WorkflowStepResult(
                step=2,
                action="open_accepted_creator_chat",
                success=True,
                evidence={"recipientVerified": True},
            ),
        ]
        workflow.send_collaboration_card.side_effect = [
            WorkflowStepResult(
                step=3,
                action="send_accepted_creator_collaboration_card",
                success=True,
                evidence={
                    "invitationId": f"766676849134928052{index}",
                    "invitationGroupId": "7664550207413847821",
                    "cardSent": True,
                    "targetPlanMessageVerified": True,
                    "planCardServerIds": [f"server-{index}"],
                    "targetPlanFlightStatus": 3,
                    "finalSendVerified": True,
                },
            )
            for index in (1, 2)
        ]
        workflow.close_chat_drawer.side_effect = [
            WorkflowStepResult(
                step=3,
                action="close_accepted_creator_chat_drawer",
                success=True,
                evidence={"chatDrawerClosed": True},
            )
            for _index in (1, 2)
        ]
        if blocked:
            checks = list(workflow.verify_creator_membership.side_effect)
            workflow.verify_creator_membership.side_effect = checks + [checks[-1]]
            chats = list(workflow.open_creator_chat.side_effect)
            chats.insert(1, ZiniaoWorkflowError("聊天窗口遮挡"))
            workflow.open_creator_chat.side_effect = chats
        output = io.StringIO()

        with (
            patch(
                "ziniao_automation.accepted_card_runner.ZiniaoSettings.from_env"
            ),
            patch(
                "ziniao_automation.accepted_card_runner.connect_reusable_store",
                return_value=connection,
            ) as connect,
            patch(
                "ziniao_automation.accepted_card_runner.AcceptedCollaborationWorkflow",
                return_value=workflow,
            ),
            redirect_stdout(output),
        ):
            exit_code = main(
                [
                    "--store-id",
                    "store-1",
                    "--creators-json",
                    '["@highest", "@middle"]',
                    "--invitation-name",
                    "金色拉链+短裤13",
                    "--invitation-group-id",
                    "7664550207413847821",
                    "--confirm-send-card",
                ]
            )

        payload = json.loads(output.getvalue())
        self.assertEqual(exit_code, 0)
        self.assertEqual(len(payload["results"]), 2)
        self.assertEqual(connect.call_count, 1)
        self.assertEqual(workflow.open_project_accepted_creators.call_count, 1 + blocked)
        self.assertEqual(payload["projectOpenCount"], 1 + blocked)
        self.assertEqual(workflow.verify_creator_membership.call_count, 2 + blocked)
        self.assertEqual(workflow.open_creator_chat.call_count, 2 + blocked)
        self.assertEqual(
            workflow.send_collaboration_card.call_count,
            2,
        )
        workflow.close_chat_drawer.assert_not_called()
        self.assertEqual(payload["connectionMode"], "reused")
        self.assertTrue(
            all(
                result["chatDrawerClosed"] is False
                for result in payload["results"]
            )
        )

    def test_card_skipped_marks_review_required_and_skips_close(self) -> None:
        driver = Mock()
        session = Mock(driver=driver)
        connection = MagicMock(
            session=session,
            connection_mode="reused",
            cache_persisted=True,
        )
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        workflow = Mock()
        workflow._cdp_click_recovery_count = 0
        workflow.close_project_accepted_creators_tab.return_value = {
            "projectAcceptedCreatorsTabClosed": True,
            "projectAcceptedCreatorsTabClosedHandle": "project-tab",
        }
        workflow.open_project_accepted_creators.return_value = (
            WorkflowStepResult(
                step=1,
                action="open_project_accepted_creators",
                success=True,
                evidence={"acceptedCreatorsPageVisible": True},
            )
        )
        workflow.verify_creator_membership.return_value = (
            WorkflowStepResult(
                step=2,
                action="verify_project_creator_membership",
                success=True,
                evidence={"projectMembershipVerified": True},
            )
        )
        workflow.open_creator_chat.return_value = WorkflowStepResult(
            step=2,
            action="open_accepted_creator_chat",
            success=True,
            evidence={"recipientVerified": True},
        )
        workflow.send_collaboration_card.return_value = WorkflowStepResult(
            step=3,
            action="send_accepted_creator_collaboration_card",
            success=False,
            evidence={
                "cardSkipped": True,
                "reviewRequired": True,
                "cardRetryCount": 2,
                "invitationGroupId": "7664550207413847821",
            },
        )
        output = io.StringIO()

        with (
            patch(
                "ziniao_automation.accepted_card_runner.ZiniaoSettings.from_env"
            ),
            patch(
                "ziniao_automation.accepted_card_runner.connect_reusable_store",
                return_value=connection,
            ),
            patch(
                "ziniao_automation.accepted_card_runner.AcceptedCollaborationWorkflow",
                return_value=workflow,
            ),
            redirect_stdout(output),
        ):
            exit_code = main(
                [
                    "--store-id",
                    "store-1",
                    "--creator",
                    "@highest",
                    "--invitation-name",
                    "金色拉链+短裤13",
                    "--invitation-group-id",
                    "7664550207413847821",
                    "--confirm-send-card",
                ]
            )

        payload = json.loads(output.getvalue())
        self.assertEqual(exit_code, 1)
        result = payload
        self.assertTrue(result["reviewRequired"])
        self.assertFalse(result["cardSent"])
        self.assertEqual(result["errorCode"], "CARD_NOT_FOUND_AFTER_RETRY")
        self.assertEqual(result["cardRetryCount"], 2)
        workflow.close_chat_drawer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
