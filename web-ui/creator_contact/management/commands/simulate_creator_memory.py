"""Exercise creator navigation without sending any external communication."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from tasks.models import ImportTask
from creator_contact.services.browser_memory_guard import BrowserMemoryGuard


class Command(BaseCommand):
    help = (
        "对导入批次的达人执行无发送导航模拟，并记录每位后的浏览器内存指标。"
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--import-task-id",
            help="要测试的导入批次；省略时使用最新成功批次。",
        )
        parser.add_argument(
            "--store-id",
            default=settings.ZINIAO_CONTACT_STORE_ID,
            help="紫鸟店铺 ID。",
        )
        parser.add_argument(
            "--timeout-seconds",
            type=int,
            default=60,
            help="单个页面步骤的最长等待时间。",
        )
        parser.add_argument(
            "--limit",
            type=int,
            help="仅模拟前 N 位达人。",
        )
        parser.add_argument(
            "--recycle-after-creators",
            type=int,
            default=2,
            help="每处理几位达人后回收一次店铺浏览器。",
        )
        parser.add_argument(
            "--recycle-mode",
            choices=("restart", "refresh", "none"),
            default="restart",
            help="达人间回收方式：重建浏览器、刷新搜索页或不回收。",
        )

    @staticmethod
    def _automation_src() -> Path:
        return Path(settings.RESOURCE_ROOT) / "ziniao-automation" / "src"

    def _latest_import(self, import_task_id: str | None) -> ImportTask:
        tasks = ImportTask.objects.filter(
            status__in=(
                ImportTask.Status.SUCCESS,
                ImportTask.Status.PARTIAL_SUCCESS,
            )
        )
        if import_task_id:
            task = tasks.filter(pk=import_task_id).first()
            if task is None:
                raise CommandError("未找到指定的成功导入批次。")
            return task
        task = tasks.order_by("-created_at").first()
        if task is None:
            raise CommandError("没有可用于模拟的成功导入批次。")
        return task

    @staticmethod
    def _memory_snapshot(driver: Any) -> dict[str, Any]:
        """Read per-page CDP metrics without altering page state."""
        snapshot: dict[str, Any] = {}
        try:
            snapshot["windowCount"] = len(driver.window_handles)
            snapshot["currentUrl"] = str(driver.current_url or "")
        except Exception as error:
            snapshot["tabStateError"] = type(error).__name__
        try:
            driver.execute_cdp_cmd("Performance.enable", {})
            values = driver.execute_cdp_cmd(
                "Performance.getMetrics", {}
            ).get("metrics", [])
            metrics = {
                str(item.get("name")): item.get("value")
                for item in values
                if isinstance(item, dict) and item.get("name")
            }
            for name in (
                "JSHeapUsedSize",
                "JSHeapTotalSize",
                "Nodes",
                "Documents",
                "JSEventListeners",
            ):
                if name in metrics:
                    snapshot[name] = metrics[name]
        except Exception as error:
            snapshot["metricError"] = type(error).__name__
        return snapshot

    @staticmethod
    def _write_report(
        *,
        source: ImportTask,
        records: list[dict[str, Any]],
        stopped_reason: str,
        report_path: Path | None = None,
        run_details: dict[str, Any] | None = None,
    ) -> Path:
        if report_path is None:
            report_dir = (
                Path(settings.PROJECT_ROOT)
                / "logs"
                / datetime.now().strftime("%Y-%m-%d")
            )
            report_dir.mkdir(parents=True, exist_ok=True)
            report_path = report_dir / (
                "creator-memory-simulation-"
                + datetime.now().strftime("%H%M%S")
                + ".json"
            )
        report_path.write_text(
            json.dumps(
                {
                    "mode": "SIMULATION_NO_SEND",
                    **(run_details or {}),
                    "sourceImportTaskId": str(source.pk),
                    "sourceFile": source.file_name,
                    "creatorCount": len(records),
                    "stoppedReason": stopped_reason,
                    "records": records,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return report_path

    def handle(self, *args, **options):
        automation_src = self._automation_src()
        if not automation_src.is_dir():
            raise CommandError("未找到紫鸟自动化模块。")
        sys.path.insert(0, str(automation_src))

        # These imports are intentionally local so ordinary Django commands do
        # not need Selenium or the automation package.
        from ziniao_automation.actions.creator_contact import (  # noqa: PLC0415
            CreatorContactWorkflow,
        )
        from ziniao_automation.browser_connection import (  # noqa: PLC0415
            connect_reusable_store,
        )
        from ziniao_automation.config import ZiniaoSettings  # noqa: PLC0415

        source = self._latest_import(options["import_task_id"])
        store_id = str(options["store_id"] or "").strip()
        if not store_id:
            raise CommandError("未配置紫鸟店铺 ID。")
        targets = list(
            source.imported_creators.select_related("creator").order_by(
                "first_row_number", "id"
            )
        )
        if options["limit"] is not None:
            targets = targets[: max(0, options["limit"])]
        if not targets:
            raise CommandError("该导入批次没有达人。")

        self.stdout.write(
            "开始无发送模拟："
            f"{source.file_name}，共 {len(targets)} 位达人。"
        )
        self.stdout.write(
            "本命令仅执行搜索、详情、聊天页核验和标签清理；"
            "不会输入或发送消息、邀请、合作卡片，也不会写入联系任务结果。"
        )

        recycle_after_creators = options["recycle_after_creators"]
        if recycle_after_creators < 1:
            raise CommandError("浏览器回收间隔必须大于 0。")
        records: list[dict[str, Any]] = []
        stopped_reason = "COMPLETED"
        recycle_mode = options["recycle_mode"]
        report_path: Path | None = None
        ziniao_settings = ZiniaoSettings.from_env()
        ziniao_settings = replace(
            ziniao_settings,
            browser_recycle_after_creators=recycle_after_creators,
        )
        guard = BrowserMemoryGuard(
            settings=ziniao_settings, connector=connect_reusable_store,
            simulation_recycle=True,
        )
        run_details = {
            "recycleMode": recycle_mode,
            "recycleAfterCreators": recycle_after_creators,
            "maxJsHeapMb": ziniao_settings.browser_max_js_heap_mb,
            "requestedCreatorCount": len(targets),
            "startedAt": datetime.now().isoformat(),
        }
        report_path = self._write_report(
            source=source, records=records, stopped_reason="INITIALIZING",
            run_details=run_details,
        )
        connection = None

        def open_workflow():
            nonlocal connection
            active_connection = connect_reusable_store(
                ziniao_settings,
                store_id,
                allow_start=recycle_mode != "refresh",
            )
            # Keep ownership even when the initial page fails to open.
            connection = active_connection
            active_driver = active_connection.session.driver
            if active_driver is None:
                active_connection.close()
                raise CommandError("紫鸟店铺浏览器未返回可用驱动。")
            active_workflow = CreatorContactWorkflow(
                active_driver,
                timeout_seconds=options["timeout_seconds"],
                maximize_window=False,
                background_mode=ziniao_settings.browser_background_mode,
            )
            active_workflow.open_find_creators()
            return active_connection, active_driver, active_workflow

        try:
            connection, driver, workflow = open_workflow()

            for index, target in enumerate(targets, start=1):
                creator = str(target.creator.creator_id or "").strip()
                record: dict[str, Any] = {
                    "index": index,
                    "creator": creator,
                    "before": self._memory_snapshot(driver),
                    "success": False,
                    "messageSent": False,
                    "invitationSent": False,
                    "cardSent": False,
                    "debuggingPort": connection.session.started.debugging_port,
                }
                try:
                    search = workflow.search_creator(creator)
                    record["searchRetryCount"] = search.evidence.get("searchRetryCount", 0)
                    workflow.open_creator_detail(creator)
                    workflow.open_message_panel(creator)
                    chat = workflow.open_chat_in_new_tab(creator)
                    record["chatCreatorId"] = chat.evidence.get("creatorId", "")
                    record["success"] = True
                except Exception as error:
                    record["errorType"] = type(error).__name__
                    record["errorMessage"] = str(error)
                finally:
                    try:
                        record["cleanup"] = (
                            workflow.close_creator_tabs_keep_search()
                        )
                    except Exception as error:
                        record["cleanupErrorType"] = type(error).__name__
                        record["cleanupErrorMessage"] = str(error)
                        stopped_reason = "CLEANUP_FAILED"
                    record["after"] = self._memory_snapshot(driver)
                    records.append(record)
                    report_path = self._write_report(
                        source=source, records=records,
                        stopped_reason="IN_PROGRESS", report_path=report_path,
                        run_details=run_details,
                    )

                heap = record["after"].get("JSHeapUsedSize")
                heap_label = (
                    f"，JS 堆 {float(heap) / 1024 / 1024:.1f} MB"
                    if isinstance(heap, (int, float))
                    else ""
                )
                status = "成功" if record["success"] else "失败"
                self.stdout.write(
                    f"[{index}/{len(targets)}] @{creator}：{status}{heap_label}"
                )
                if stopped_reason != "COMPLETED":
                    self.stderr.write("标签清理失败，已停止以保留安全现场。")
                    break
                if recycle_mode == "restart":
                    try:
                        record["browserMemoryGuard"] = guard.after_creator(
                            store_id, connection=connection,
                        )
                        if record["browserMemoryGuard"]["recycled"]:
                            connection.close()
                            connection = None
                            self.stdout.write(
                                f"第 {index} 位后已关闭旧浏览器："
                                + record["browserMemoryGuard"]["recycleReason"]
                            )
                            if index < len(targets):
                                connection, driver, workflow = open_workflow()
                                record["restartedBeforeNext"] = self._memory_snapshot(driver)
                                record["restartedDebuggingPort"] = connection.session.started.debugging_port
                    except Exception as error:
                        stopped_reason = "RECYCLE_FAILED"
                        record["recycleErrorType"] = type(error).__name__
                        record["recycleErrorMessage"] = str(error)
                        self.stderr.write(f"第 {index} 位后重建失败：{type(error).__name__}")
                        break
                elif (
                    index < len(targets)
                    and index % recycle_after_creators == 0
                    and recycle_mode == "refresh"
                ):
                    try:
                        driver.refresh()
                        workflow.open_find_creators()
                        record["refreshAfter"] = self._memory_snapshot(driver)
                    except Exception as error:
                        stopped_reason = "RECYCLE_FAILED"
                        record["recycleErrorType"] = type(error).__name__
                        record["recycleErrorMessage"] = str(error)
                        self.stderr.write(
                            f"第 {index} 位后回收失败：{error}"
                        )
                        break
                report_path = self._write_report(
                    source=source,
                    records=records,
                    stopped_reason="IN_PROGRESS",
                    report_path=report_path,
                    run_details=run_details,
                )
        except KeyboardInterrupt:
            stopped_reason = "INTERRUPTED"
            raise
        except Exception as error:
            stopped_reason = "INITIAL_OPEN_FAILED" if not records else "UNEXPECTED_ERROR"
            run_details["errorType"] = type(error).__name__
            self.stderr.write(f"模拟停止：{type(error).__name__}")
        finally:
            try:
                if connection is not None:
                    connection.close()
            finally:
                run_details["finishedAt"] = datetime.now().isoformat()
                report = self._write_report(
                    source=source, records=records,
                    stopped_reason=stopped_reason, report_path=report_path,
                    run_details=run_details,
                )
        self.stdout.write(
            self.style.SUCCESS(
                "无发送模拟结束："
                f"{len(records)}/{len(targets)} 位，报告：{report}"
            )
        )
        if stopped_reason != "COMPLETED":
            raise CommandError(f"模拟未完成：{stopped_reason}；报告：{report}")
