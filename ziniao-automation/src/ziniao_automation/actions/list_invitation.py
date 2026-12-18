"""Invite from the exact Find Creators row. Never navigate to a chat."""

import re

from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By

from ..browser_startup import is_store_login_url
from ..errors import ZiniaoWorkflowError
from .creator_contact import CreatorContactWorkflow


class ListInvitation(CreatorContactWorkflow):
    submitted = False
    conflict_detected = False

    def check_page(self):
        if is_store_login_url(self.driver.current_url):
            raise ZiniaoWorkflowError("登录失效，请登录后手动重试任务。")
        if (
            self.driver.current_window_handle != self._find_creators_handle
            or self._store_page_priority(self.driver.current_url) != 3
        ):
            raise ZiniaoWorkflowError("已离开查找达人页，停止邀请。")

    def row_button(self, creator):
        self.check_page()
        literal = self._xpath_literal(creator)
        rows = [
            r
            for r in self.driver.find_elements(
                By.XPATH, f"//tr[.//*[normalize-space(.)={literal}]]"
            )
            if self._is_visible(r)
        ]
        if len(rows) != 1:
            return False
        buttons = [
            b
            for b in rows[0].find_elements(
                By.XPATH,
                ".//button[normalize-space(.)='邀请' or normalize-space(.)='Invite']",
            )
            if self._is_visible(b)
            and b.is_enabled()
            and b.get_attribute("aria-disabled") != "true"
        ]
        return buttons[0] if len(buttons) == 1 else False

    def open_picker(self, creator):
        button = self._wait(
            lambda _: self.row_button(creator),
            message="未找到唯一可用的达人行邀请按钮。",
            timeout_seconds=10,
        )
        self._click(button, validator=lambda b: b == self.row_button(creator))
        modal = self._wait(
            lambda _: self._visible_invitation_modal(creator),
            message="邀请弹窗达人账号不匹配。",
            timeout_seconds=10,
        )
        if not any(
            e.is_displayed()
            for e in modal.find_elements(
                By.XPATH,
                ".//*[normalize-space(.)='进行中' or normalize-space(.)='In progress' or normalize-space(.)='In Progress']",
            )
        ):
            raise ZiniaoWorkflowError("未找到进行中合作方案列表。")
        self._invitation_dialog_verified = True
        return modal

    def choose(self, creator, name, group):
        self.check_page()
        modal = self._visible_invitation_modal(creator)
        if not modal:
            raise ZiniaoWorkflowError("目标邀请弹窗已消失。")
        previous = None

        def ready(_):
            nonlocal previous
            current = self._visible_invitation_modal(creator)
            if not current:
                previous = None
                return False
            try:
                row = self._invitation_row(current, name)
                state = ("row", row.id, row.text)
                element = row
            except ZiniaoWorkflowError:
                fields = [
                    field for field in current.find_elements(
                        By.CSS_SELECTOR,
                        "input[placeholder*='邀请名称'],input[placeholder*='invitation' i]",
                    )
                    if self._is_visible(field) and field.is_enabled()
                    and not field.get_property("readOnly")
                ]
                if len(fields) != 1:
                    previous = None
                    return False
                element = fields[0]
                state = ("search", element.id, current.text)
            stable = previous == state
            previous = state
            return (state[0], element) if stable else False

        def stable_control(driver):
            nonlocal previous
            try:
                return ready(driver)
            except StaleElementReferenceException:
                previous = None
                return False

        kind, control = self._wait(
            stable_control, timeout_seconds=20,
            message="未等到稳定的项目行或可编辑的邀请搜索框。",
        )
        if kind == "search" and control.get_property("value") != name:
            if control.get_property("value"):
                control.clear()
            control.send_keys(name)
        self._select_project(creator, name, group, {"creatorHandle": creator})

    def conflict_dialog(self, creator):
        for dialog in self.driver.find_elements(By.CSS_SELECTOR, '[role="dialog"]'):
            if not dialog.is_displayed():
                continue
            text = dialog.text.casefold()
            if ("already invited to collaborate" in text
                    or "达人只能接受一个正在进行中的邀请" in text):
                handles = re.findall(r"@([\w.]+)", text)
                if handles and set(handles) == {creator.casefold()}:
                    return dialog
        return False

    def close_conflict(self, creator, dialog):
        self.check_page()
        controls = [b for b in dialog.find_elements(
            By.CSS_SELECTOR, ".core-modal-close-icon, .arco-modal-close-icon"
        ) if b.is_displayed()]
        if len(controls) != 1:
            raise ZiniaoWorkflowError("无法唯一定位邀请冲突关闭按钮。")
        controls[0].click()
        self._wait(lambda _: not self.conflict_dialog(creator),
                   message="邀请冲突弹窗未关闭。", timeout_seconds=5)
        picker = self._wait(lambda _: self._visible_invitation_modal(creator),
                            message="未找到当前达人的底层邀请窗口。", timeout_seconds=5)
        cancel = [b for b in picker.find_elements(
            By.XPATH, ".//button[normalize-space(.)='取消' or normalize-space(.)='Cancel']"
        ) if b.is_displayed()]
        if len(cancel) != 1:
            raise ZiniaoWorkflowError("无法唯一定位底层邀请取消按钮。")
        cancel[0].click()
        self._wait(lambda _: not self._visible_invitation_modal(creator)
                   and not any(e.is_displayed() for e in self.driver.find_elements(
                       By.CSS_SELECTOR, '[role="dialog"]')),
                   message="邀请页仍有弹窗遮挡。", timeout_seconds=5)
        self.check_page()

    def submit(self, creator, name, group):
        def valid(button):
            self.check_page()
            modal = self._visible_invitation_modal(creator)
            if not modal or self._modal_invite_button(modal) != button:
                return False
            row = self._invitation_row(modal, name)
            radios = row.find_elements(By.CSS_SELECTOR, "input[type=radio]")
            return (
                len(radios) == 1
                and self._radio_selected(radios[0])
                and radios[0].is_enabled()
                and self._invitation_group_ids_from_react(row, name) == {group}
                and button.is_enabled()
                and button.get_attribute("aria-disabled") != "true"
            )

        button = self._modal_invite_button(self._visible_invitation_modal(creator))
        if not valid(button):
            raise ZiniaoWorkflowError("提交前达人或合作方案校验失败。")

        def receipts():
            return {
                e.id
                for e in self.driver.find_elements(
                    By.CSS_SELECTOR,
                    "[role=alert], [role=status], .core-message, .arco-message, .core-notification",
                )
                if self._is_visible(e)
                and any(
                    text in e.text.casefold()
                    for text in (
                        "邀请成功",
                        "成功发送邀请",
                        "已发送邀请",
                        "邀请已发送",
                        "成功邀请",
                        "invitation sent",
                        "successfully invited",
                    )
                )
            }

        before = receipts()
        self.submitted = True
        self._click(button, validator=valid, fixed_wait_seconds=3)
        outcome = self._wait(
            lambda _: self.conflict_dialog(creator) or receipts() - before,
            message="未取得平台邀请成功提示，请核实项目成员。",
            timeout_seconds=8,
        )
        if not isinstance(outcome, set):
            self.conflict_detected = True
            self.close_conflict(creator, outcome)
            return "conflict"
        self._wait(
            lambda _: not self._visible_invitation_modal(creator),
            message="邀请弹窗未关闭。",
            timeout_seconds=8,
        )
        self.check_page()


def run_invitation(args):
    from ..browser_connection import connect_reusable_store
    from ..config import ZiniaoSettings

    creator = args.creator.strip().lstrip("@")
    group = args.invitation_group_id
    result = dict(
        listInvitation=True,
        success=False,
        steps=[],
        invitationGroupId=group,
        creator=creator,
        messageSent=False,
    )
    if (
        not args.confirm_send_invitation
        or not group
        or not group.isdigit()
        or not creator
        or not args.invitation_name.strip()
    ):
        raise ZiniaoWorkflowError("缺少邀请授权或任务参数。")
    stage = "connect"
    try:
        with connect_reusable_store(
            ZiniaoSettings.from_env(), args.store_id, allow_start=False
        ) as conn:
            w = ListInvitation(
                conn.session.driver, timeout_seconds=25, maximize_window=False
            )
            try:
                for stage, label, operation in (
                    ("open_find_creators", "打开查找达人", w.open_find_creators),
                    (
                        "search_creator",
                        "精确搜索达人",
                        lambda: w.search_creator(creator),
                    ),
                    ("open_picker", "点击达人行邀请", lambda: w.open_picker(creator)),
                    (
                        "select_project",
                        "核对合作方案",
                        lambda: w.choose(creator, args.invitation_name, group),
                    ),
                    (
                        "submit",
                        "确认发送邀请",
                        lambda: w.submit(creator, args.invitation_name, group),
                    ),
                ):
                    step = dict(
                        operation=stage, stepId=stage, label=label, status="FAILED"
                    )
                    result["steps"].append(step)
                    if is_store_login_url(w.driver.current_url):
                        raise ZiniaoWorkflowError("登录失效")
                    if operation() == "conflict":
                        step.update(label="邀请冲突，已关闭两层弹窗并跳过", status="SUCCESS")
                        result.update(skipCreator=True, errorCode="INVITATION_CONFLICT",
                                      skipReason="同商品已有进行中的邀请，保留原邀请并跳过。",
                                      invitationCreated=False, conflictDialogsClosed=True)
                        return result
                    step["status"] = "SUCCESS"
                result.update(
                    success=True,
                    invitationCreated=True,
                    invitationCompleted=True,
                    invitationButtonClicked=True,
                    invitationSubmissionConfirmed=True,
                )
            except Exception:
                result["reviewRequired"] = w.submitted
                if w.conflict_detected:
                    result.update(taskFatal=True, errorCode="CONFLICT_CLEANUP_FAILED")
                if is_store_login_url(w.driver.current_url):
                    result.update(taskFatal=True, errorCode="LOGIN_EXPIRED")
                elif not w.submitted:
                    modal = w._visible_invitation_modal(creator)
                    if modal:
                        cancel = [
                            b
                            for b in modal.find_elements(
                                By.XPATH,
                                ".//button[normalize-space(.)='取消' or normalize-space(.)='Cancel']",
                            )
                            if b.is_displayed()
                        ]
                        if len(cancel) == 1:
                            cancel[0].click()
                raise
    except Exception as error:
        result.update(
            errorMessage=str(error),
            taskFatal=bool(result.get("taskFatal") or stage == "connect"),
        )
    return result
