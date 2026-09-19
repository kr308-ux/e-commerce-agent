"""Close one Ziniao store browser so the next action starts a clean session."""

from __future__ import annotations

import sys
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "通过紫鸟接口关闭指定店铺浏览器并清除失效会话缓存。"

    def add_arguments(self, parser):
        parser.add_argument(
            "--store-id",
            default=settings.ZINIAO_CONTACT_STORE_ID,
        )

    def handle(self, *args, **options):
        store_id = str(options["store_id"] or "").strip()
        if not store_id:
            raise CommandError("未配置紫鸟店铺 ID。")
        automation_src = (
            Path(settings.RESOURCE_ROOT) / "ziniao-automation" / "src"
        )
        if not automation_src.is_dir():
            raise CommandError("未找到紫鸟自动化模块。")
        if str(automation_src) not in sys.path:
            sys.path.insert(0, str(automation_src))

        from ziniao_automation.browser_connection import (  # noqa: PLC0415
            connect_reusable_store,
        )
        from ziniao_automation.config import ZiniaoSettings  # noqa: PLC0415

        connection = connect_reusable_store(
            ZiniaoSettings.from_env(),
            store_id,
            allow_start=False,
        )
        try:
            connection.session.shutdown_store()
            connection.cache.invalidate(store_id)
        finally:
            connection.close()
        self.stdout.write(
            self.style.SUCCESS("店铺浏览器已关闭；下一次操作会建立新会话。")
        )
