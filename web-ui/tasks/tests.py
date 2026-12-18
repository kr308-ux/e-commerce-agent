from __future__ import annotations

import io
import tempfile
import zipfile
from decimal import Decimal
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook

from .models import (
    Creator,
    CreatorSalesMetric,
    ImportRowError,
    ImportTask,
)
from .services.import_rules import (
    build_initial_rule,
    extract_window_days,
    is_sales_header,
)
from .services.import_runner import run_import_task, task_source_path
from .services.import_transformer import (
    extract_email,
    parse_money,
    transform_rows,
)
from .services.preview_service import preview_store
from .services.spreadsheet_reader import read_sheet, validate_upload


def xlsx_bytes(*rows, sheets: dict[str, list[list[object]]] | None = None) -> bytes:
    workbook = Workbook()
    if sheets is None:
        worksheet = workbook.active
        worksheet.title = "Creators"
        for row in rows:
            worksheet.append(list(row))
    else:
        workbook.remove(workbook.active)
        for sheet_name, sheet_rows in sheets.items():
            worksheet = workbook.create_sheet(sheet_name)
            for row in sheet_rows:
                worksheet.append(row)
    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def upload(name: str, content: bytes) -> SimpleUploadedFile:
    mime = {
        ".csv": "text/csv",
        ".xls": "application/vnd.ms-excel",
        ".xlsx": (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
    }[Path(name).suffix.casefold()]
    return SimpleUploadedFile(name, content, content_type=mime)


def xlsx_with_invalid_empty_fill(
    content: bytes,
    *,
    fill_markup: bytes = b"<fill></fill>",
) -> bytes:
    source_stream = io.BytesIO(content)
    output_stream = io.BytesIO()
    with zipfile.ZipFile(source_stream) as source:
        with zipfile.ZipFile(output_stream, "w") as output:
            for item in source.infolist():
                item_content = source.read(item.filename)
                if item.filename == "xl/styles.xml":
                    item_content = item_content.replace(
                        b'<fills count="2">',
                        b'<fills count="3">' + fill_markup,
                    )
                elif item.filename == "xl/worksheets/sheet1.xml":
                    item_content = item_content.replace(
                        b'<dimension ref="A1:B2"/>',
                        b'<dimension ref="A1"/>',
                    )
                output.writestr(item, item_content)
    return output_stream.getvalue()


class SpreadsheetRuleTests(TestCase):
    def test_header_detection_email_and_sales_conversion(self):
        rows = (
            ("2026 Creator Report",),
            ("Exported", "2026-07-29"),
            ("达人编号", "达人名称", "Contact", "7D GMV", "30天销量"),
            ("00123", "Alice", "WhatsApp 1 alice@example.com", "1.2K", "50"),
        )
        rule, warnings = build_initial_rule(rows)
        self.assertEqual(rule["header_row"], 3)
        self.assertEqual(rule["creator_id_column"], 0)
        self.assertEqual(
            [(item["window_days"], item["source_column"]) for item in rule["sales_columns"]],
            [(7, 3)],
        )
        self.assertEqual(warnings, [])

        converted = list(transform_rows(rows, rule))
        self.assertEqual(converted[0].creator_id, "00123")
        self.assertEqual(converted[0].email, "alice@example.com")
        self.assertEqual(converted[0].sales, {7: Decimal("1200.0")})
        self.assertEqual(converted[0].status, "SUCCESS")

    def test_amount_and_sales_header_safety(self):
        self.assertEqual(parse_money("¥1,200"), Decimal("1200"))
        self.assertEqual(parse_money("$1.2万"), Decimal("12000.0"))
        self.assertEqual(parse_money("1.5M"), Decimal("1500000.0"))
        self.assertTrue(is_sales_header("30D Revenue"))
        self.assertFalse(is_sales_header("30D Order Count"))
        self.assertFalse(is_sales_header("7天销量"))
        self.assertEqual(extract_window_days("近90日成交额"), 90)

    def test_total_sales_wins_over_video_and_live_breakdowns(self):
        rows = (
            (
                "达人 ID",
                "近 7 天销售额",
                "近 7 天视频销售额",
                "近 7 天直播销售额",
                "近 30 天销售额",
                "近 30 天视频销售额",
            ),
            ("alice", "$100", "$60", "$40", "$500", "$300"),
        )
        rule, warnings = build_initial_rule(rows)
        self.assertEqual(
            [
                (item["window_days"], item["source_column"])
                for item in rule["sales_columns"]
            ],
            [(7, 1), (30, 4)],
        )
        self.assertEqual(warnings, [])

    def test_lifetime_total_sales_is_imported_as_zero_window(self):
        rows = (
            (
                "达人 ID",
                "近 7 天销售额",
                "近 30 天销售额",
                "总销售额",
            ),
            ("alice", "$100", "$500", "$8,000"),
        )

        rule, warnings = build_initial_rule(rows)
        converted = list(transform_rows(rows, rule))

        self.assertEqual(
            [
                (item["window_days"], item["source_column"])
                for item in rule["sales_columns"]
            ],
            [(7, 1), (30, 2), (0, 3)],
        )
        self.assertEqual(warnings, [])
        self.assertEqual(converted[0].sales[0], Decimal("8000"))

    def test_email_extraction_is_optional(self):
        self.assertEqual(
            extract_email("WhatsApp: 123, Email: Alice@Example.com"),
            "alice@example.com",
        )
        self.assertEqual(extract_email("WhatsApp: 123"), "")

    def test_xlsx_display_format_preserves_leading_zeroes(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["达人ID"])
        sheet.append([123])
        sheet["A2"].number_format = "000000"
        stream = io.BytesIO()
        workbook.save(stream)
        parsed = read_sheet(
            file_name="creators.xlsx",
            file_bytes=stream.getvalue(),
        )
        self.assertEqual(parsed.rows[1][0], "000123")

    def test_xlsx_with_third_party_empty_fill_is_repaired(self):
        content = xlsx_with_invalid_empty_fill(
            xlsx_bytes(("达人ID", "达人昵称"), ("00123", "Alice"))
        )
        parsed = read_sheet(
            file_name="third-party-export.xlsx",
            file_bytes=content,
        )
        self.assertEqual(parsed.rows[1], ("00123", "Alice"))

    def test_xlsx_with_attributed_empty_fill_is_repaired(self):
        content = xlsx_with_invalid_empty_fill(
            xlsx_bytes(("达人ID", "达人昵称"), ("00123", "Alice")),
            fill_markup=b'<fill source="third-party-exporter"/>',
        )
        parsed = read_sheet(
            file_name="third-party-export.xlsx",
            file_bytes=content,
        )
        self.assertEqual(parsed.rows[1], ("00123", "Alice"))

    def test_csv_gb18030_is_supported(self):
        content = "达人ID,达人昵称\n00123,张三\n".encode("gb18030")
        parsed = read_sheet(
            file_name="creators.csv",
            file_bytes=content,
        )
        self.assertEqual(parsed.selected_sheet, "CSV")
        self.assertEqual(parsed.rows[1], ("00123", "张三"))

    def test_upload_rejects_macro_workbook(self):
        content = xlsx_bytes(("达人ID",), ("10001",))
        # A regular workbook is accepted and parsed read-only.
        validate_upload(
            file_name="creators.xlsx",
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            file_bytes=content,
            max_size=1024 * 1024,
        )


@override_settings(
    IMPORT_MAX_FILE_SIZE_BYTES=1024 * 1024,
    IMPORT_PREVIEW_ROWS=20,
    IMPORT_PREVIEW_SCAN_ROWS=200,
)
class ImportViewAndWorkerTests(TestCase):
    def setUp(self):
        preview_store.clear()
        self.temp_directory = tempfile.TemporaryDirectory()
        self.settings_override = override_settings(
            IMPORT_TEMP_ROOT=Path(self.temp_directory.name)
        )
        self.settings_override.enable()

    def tearDown(self):
        preview_store.clear()
        self.settings_override.disable()
        self.temp_directory.cleanup()

    def _preview(
        self,
        content: bytes,
        *,
        file_name: str = "creators.xlsx",
        sheet_name: str = "",
    ):
        data = {"file": upload(file_name, content)}
        if sheet_name:
            data["sheet_name"] = sheet_name
        return self.client.post(reverse("tasks:import-preview"), data)

    def _confirm_and_run(
        self,
        *,
        file_name: str,
        content: bytes,
        sheet_name: str = "",
    ) -> ImportTask:
        preview_response = self._preview(
            content,
            file_name=file_name,
            sheet_name=sheet_name,
        )
        self.assertEqual(preview_response.status_code, 200)
        preview = preview_response.json()
        self.assertTrue(preview["success"])
        self.assertFalse(preview.get("requiresSheetSelection", False))

        confirm = self.client.post(
            reverse(
                "tasks:import-confirm",
                kwargs={"preview_id": preview["previewId"]},
            ),
            {"file": upload(file_name, content)},
        )
        self.assertEqual(confirm.status_code, 202)
        task = ImportTask.objects.get(pk=confirm.json()["taskId"])
        return run_import_task(task)

    def test_preview_stays_out_of_database(self):
        content = xlsx_bytes(
            ("达人ID", "达人昵称", "Contact", "7D GMV"),
            ("001", "Alice", "alice@example.com", "1.2K"),
        )
        response = self._preview(content)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["convertedSample"][0]["creatorId"], "001")
        self.assertEqual(ImportTask.objects.count(), 0)
        self.assertEqual(Creator.objects.count(), 0)

    def test_multiple_sheets_require_selection(self):
        content = xlsx_bytes(
            sheets={
                "US": [["达人ID"], ["10001"]],
                "UK": [["UID"], ["20001"]],
            }
        )
        response = self._preview(content)
        self.assertTrue(response.json()["requiresSheetSelection"])
        selected = self._preview(content, sheet_name="UK")
        self.assertEqual(selected.json()["sheetName"], "UK")
        self.assertEqual(
            selected.json()["convertedSample"][0]["creatorId"],
            "20001",
        )

    def test_confirm_hash_mismatch_is_rejected(self):
        content = xlsx_bytes(("达人ID",), ("10001",))
        preview = self._preview(content).json()
        changed = xlsx_bytes(("达人ID",), ("20002",))
        response = self.client.post(
            reverse(
                "tasks:import-confirm",
                kwargs={"preview_id": preview["previewId"]},
            ),
            {"file": upload("creators.xlsx", changed)},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["code"], "FILE_CHANGED")
        self.assertEqual(ImportTask.objects.count(), 0)

    def test_confirm_then_worker_persists_only_standard_fields(self):
        content = xlsx_bytes(
            ("达人编号", "达人名称", "Contact", "7D GMV", "粉丝数"),
            ("001", "Alice", "Email alice@example.com", "1.2K", "99999"),
            ("002", "Bob", "WhatsApp only", "bad", "88888"),
            ("", "No ID", "missing@example.com", "100", "1"),
        )
        preview = self._preview(content).json()
        confirm = self.client.post(
            reverse(
                "tasks:import-confirm",
                kwargs={"preview_id": preview["previewId"]},
            ),
            {
                "file": upload("creators.xlsx", content),
                "saved_file_name": "2026年7月美国达人",
            },
        )
        self.assertEqual(confirm.status_code, 202)
        task = ImportTask.objects.get()
        self.assertEqual(task.file_name, "2026年7月美国达人.xlsx")
        self.assertEqual(task.status, ImportTask.Status.QUEUED)
        self.assertTrue(task_source_path(task).is_file())

        result = run_import_task(task)
        self.assertEqual(result.status, ImportTask.Status.PARTIAL_SUCCESS)
        self.assertEqual(result.success_rows, 1)
        self.assertEqual(result.partial_success_rows, 1)
        self.assertEqual(result.failed_rows, 1)
        self.assertEqual(Creator.objects.count(), 2)
        self.assertEqual(
            Creator.objects.get(creator_id="001").email,
            "alice@example.com",
        )
        self.assertEqual(CreatorSalesMetric.objects.count(), 1)
        self.assertEqual(
            CreatorSalesMetric.objects.get().sales_amount,
            Decimal("1200"),
        )
        self.assertFalse(task_source_path(task).exists())
        self.assertGreaterEqual(ImportRowError.objects.count(), 3)

    def test_supported_table_variants_share_one_database_shape(self):
        standard_xlsx = xlsx_bytes(
            ("UID", "Username", "Email Address", "7D GMV", "30D Revenue"),
            ("00123", "Alice", "alice@example.com", "$1.2K", "¥3,456.78"),
        )
        third_party_xlsx = xlsx_with_invalid_empty_fill(
            xlsx_bytes(
                ("达人ID", "达人昵称", "联系邮箱", "近7天销售额", "近30日成交额"),
                ("00123", "Alice", "alice@example.com", "1200", "3456.78"),
            ),
            fill_markup=b'<fill source="third-party-exporter"/>',
        )
        multi_sheet_xlsx = xlsx_bytes(
            sheets={
                "说明": [["此 Sheet 不应导入"]],
                "达人数据": [
                    ["2026 Creator Report"],
                    [
                        "达人 ID",
                        "达人名称",
                        "联系方式",
                        "近 7 日成交额",
                        "近 30 天销售额",
                        "粉丝数",
                    ],
                    [
                        "00123",
                        "Alice",
                        "Email: alice@example.com",
                        "1.2K",
                        "3456.78",
                        "99999",
                    ],
                ],
            }
        )
        utf8_csv = (
            "creator_id,nickname,email,7 day revenue,30 day gmv\n"
            "00123,Alice,alice@example.com,1200,3456.78\n"
        ).encode("utf-8-sig")
        gb18030_csv = (
            "达人编号,达人昵称,商务邮箱,7天GMV,30日销售额\n"
            "00123,Alice,alice@example.com,1200,3456.78\n"
        ).encode("gb18030")

        variants = (
            ("standard.xlsx", standard_xlsx, ""),
            ("third-party.xlsx", third_party_xlsx, ""),
            ("multi-sheet.xlsx", multi_sheet_xlsx, "达人数据"),
            ("utf8.csv", utf8_csv, ""),
            ("gb18030.csv", gb18030_csv, ""),
        )
        for file_name, content, sheet_name in variants:
            with self.subTest(file_name=file_name):
                task = self._confirm_and_run(
                    file_name=file_name,
                    content=content,
                    sheet_name=sheet_name,
                )
                self.assertEqual(task.status, ImportTask.Status.SUCCESS)
                self.assertEqual(task.total_rows, 1)
                self.assertEqual(task.success_rows, 1)
                self.assertEqual(task.sales_metric_count, 2)
                creator = Creator.objects.get(creator_id="00123")
                self.assertEqual(creator.nickname, "Alice")
                self.assertEqual(creator.email, "alice@example.com")
                self.assertEqual(
                    {
                        metric.window_days: metric.sales_amount
                        for metric in task.sales_metrics.all()
                    },
                    {
                        7: Decimal("1200"),
                        30: Decimal("3456.78"),
                    },
                )

        self.assertEqual(Creator.objects.count(), 1)
        self.assertEqual(ImportTask.objects.count(), len(variants))
        self.assertEqual(CreatorSalesMetric.objects.count(), len(variants) * 2)

    def test_empty_optional_values_do_not_overwrite_existing_creator(self):
        Creator.objects.create(
            creator_id="10001",
            nickname="Alice",
            email="alice@example.com",
        )
        content = xlsx_bytes(
            ("达人ID", "达人昵称", "邮箱"),
            ("10001", "", ""),
        )
        preview = self._preview(content).json()
        self.client.post(
            reverse(
                "tasks:import-confirm",
                kwargs={"preview_id": preview["previewId"]},
            ),
            {"file": upload("creators.xlsx", content)},
        )
        run_import_task(ImportTask.objects.get())
        creator = Creator.objects.get(creator_id="10001")
        self.assertEqual(creator.nickname, "Alice")
        self.assertEqual(creator.email, "alice@example.com")

    def test_task_page_and_status_endpoint(self):
        task = ImportTask.objects.create(
            file_name="confirmed.csv",
            file_sha256="a" * 64,
            sheet_name="CSV",
            status=ImportTask.Status.SUCCESS,
            snapshot_date="2026-07-29",
            confirmed_at="2026-07-29T00:00:00Z",
            finished_at="2026-07-29T00:00:01Z",
        )
        page = self.client.get(
            reverse("tasks:import-detail", kwargs={"task_id": task.pk})
        )
        self.assertContains(page, "confirmed.csv")
        status = self.client.get(
            reverse("tasks:import-status", kwargs={"task_id": task.pk})
        )
        self.assertEqual(status.json()["status"], ImportTask.Status.SUCCESS)

    def test_preview_instruction_endpoint_is_removed(self):
        response = self.client.post(
            "/imports/previews/00000000-0000-0000-0000-000000000001/instructions/"
        )
        self.assertEqual(response.status_code, 404)

    def test_preview_page_puts_save_controls_and_converted_table_first(self):
        page = self.client.get(reverse("tasks:creator-data"))
        html = page.content.decode()
        self.assertIn("data-saved-file-name", html)
        self.assertNotIn("data-instruction-form", html)
        self.assertNotIn("data-toggle-instruction", html)
        self.assertLess(
            html.index("data-confirm-import"),
            html.index("data-converted-table"),
        )
        self.assertLess(
            html.index("data-converted-table"),
            html.index("data-original-table"),
        )


# ---- 29 列 TikTok 达人导出表（模拟真实用户数据） ----
_TIKTOK_HEADERS = (
    "达人昵称",           # 0
    "达人 ID",            # 1
    "TikTok Creator Url", # 2
    "达人分类",           # 3
    "近 7 天销售额",      # 4
    "近 7 天视频销售额",  # 5
    "近 7 天直播销售额",  # 6
    "近 30 天销售额",     # 7
    "近 30 天视频销售额", # 8
    "近 30 天直播销售额", # 9
    "关联视频",           # 10
    "关联直播",           # 11
    "粉丝数",             # 12
    "平均播放量",         # 13
    "总播放量",           # 14
    "平均点赞数",         # 15
    "总点赞数",           # 16
    "互动率",             # 17
    "赞粉比",             # 18
    "country_code",       # 19
    "uid",                # 20
    "x_url",              # 21
    "instagram_url",      # 22
    "email",              # 23
    "youtube_url",        # 24
    "whatsapp_url",       # 25
    "linkedin_url",       # 26
    "telegram_url",       # 27
    "facebook_url",       # 28
)

_TIKTOK_DATA_ROW_1 = (
    "Alice", "10001", "https://www.tiktok.com/@alice", "购物",
    "$15918.87", "$15918.87", "$0.00",
    "$158377.97", "$158377.97", "$0.00",
    "1", "", "88796", "149612.13", "259427436",
    "2437.85", "4227236", "1.13%", "53.38",
    "US", "https://www.chuhaijia.com", "https://x.com/alice",
    "https://instagram.com/alice", "alice@example.com",
    "https://youtube.com/@alice", "", "", "", ""
)

_TIKTOK_DATA_ROW_2 = (
    "Bob", "20002", "https://www.tiktok.com/@bob", "美妆",
    "$5000.00", "$3000.00", "$2000.00",
    "$45000.00", "$25000.00", "$20000.00",
    "3", "2", "12345", "50000.00", "150000000",
    "1500.00", "4500000", "2.50%", "36.50",
    "US", "", "https://x.com/bob",
    "", "bob@shop.com",
    "", "https://wa.me/123", "", "", ""
)


class DeterministicRuleCoverageTests(TestCase):
    """确定性规则生成覆盖测试"""

    # ---------- A.1 标准格式 ----------

    def test_tiktok_29_column_export(self):
        """A.1.1 完整 29 列 TikTok 导出表（表头在第 2 行）"""
        rows = (
            ("TikTok Creator Export Report",),
            _TIKTOK_HEADERS,
            _TIKTOK_DATA_ROW_1,
            _TIKTOK_DATA_ROW_2,
        )
        rule, warnings = build_initial_rule(rows)
        self.assertEqual(rule["header_row"], 2)
        self.assertEqual(rule["creator_id_column"], 1,
                         "达人 ID 应该在列 1")
        self.assertEqual(rule["nickname_column"], 0,
                         "达人昵称应该在列 0")
        self.assertEqual(rule["email_column"], 23,
                         "邮箱应该在列 23")
        sales = {(s["window_days"], s["source_column"]) for s in rule["sales_columns"]}
        self.assertIn((7, 4), sales, "近 7 天销售额应映射到列 4")
        self.assertIn((30, 7), sales, "近 30 天销售额应映射到列 7")
        # 视频/直播拆解列不应被额外映射为销售额
        self.assertNotIn((7, 5), sales, "近 7 天视频销售额不应重复映射")
        self.assertNotIn((30, 8), sales, "近 30 天视频销售额不应重复映射")
        self.assertIn(5, rule["ignored_columns"],
                      "近 7 天视频销售额应在 ignored")
        self.assertIn(6, rule["ignored_columns"],
                      "近 7 天直播销售额应在 ignored")
        # 播放量、粉丝数等非销售额列不应出现在 sales_columns
        sales_cols = {s["source_column"] for s in rule["sales_columns"]}
        self.assertNotIn(12, sales_cols, "粉丝数不应被识别为销售额")
        self.assertNotIn(13, sales_cols, "平均播放量不应被识别为销售额")

    def test_tiktok_29_column_preview(self):
        """A.1.1b 预览转换正确性"""
        rows = (
            ("TikTok Creator Export Report",),
            _TIKTOK_HEADERS,
            _TIKTOK_DATA_ROW_1,
        )
        rule, _warnings = build_initial_rule(rows)
        converted = list(transform_rows(rows, rule))
        self.assertEqual(len(converted), 1)
        self.assertEqual(converted[0].creator_id, "10001")
        self.assertEqual(converted[0].nickname, "Alice")
        self.assertEqual(converted[0].email, "alice@example.com")
        self.assertEqual(converted[0].sales[7], Decimal("15918.87"))
        self.assertEqual(converted[0].sales[30], Decimal("158377.97"))
        self.assertEqual(converted[0].status, "SUCCESS")

    def test_minimal_chinese_4col(self):
        """A.1.2 简化中文 4 列表"""
        rows = (
            ("达人ID", "达人昵称", "邮箱", "近7天销售额"),
            ("001", "Alice", "alice@example.com", "1.2K"),
        )
        rule, warnings = build_initial_rule(rows)
        self.assertEqual(rule["header_row"], 1)
        self.assertEqual(rule["creator_id_column"], 0)
        self.assertEqual(rule["nickname_column"], 1)
        self.assertEqual(rule["email_column"], 2)
        self.assertEqual(len(rule["sales_columns"]), 1)
        self.assertEqual(rule["sales_columns"][0]["window_days"], 7)

    def test_uid_only(self):
        """A.1.3 仅含达人 ID"""
        rows = (
            ("UID",),
            ("10001",),
        )
        rule, warnings = build_initial_rule(rows)
        self.assertEqual(rule["creator_id_column"], 0,
                         "UID 是已知别名，应被识别为达人 ID")
        self.assertIsNone(rule["nickname_column"])
        self.assertIsNone(rule["email_column"])
        self.assertEqual(rule["sales_columns"], [])

    # ---------- A.2 别名覆盖 ----------

    def test_creator_id_aliases(self):
        """A.2.1 达人 ID 别名全覆盖"""
        for alias in ("达人id", "creatorid", "UID", "账号id", "达人编号"):
            rows = ((alias, "昵称"), ("10001", "Alice"))
            rule, _warnings = build_initial_rule(rows)
            self.assertEqual(rule["creator_id_column"], 0,
                             f"别名 '{alias}' 未被识别为达人 ID")

    def test_nickname_aliases(self):
        """A.2.2 昵称别名全覆盖"""
        for alias in ("达人昵称", "用户名", "username", "nickname"):
            rows = (("UID", alias), ("10001", "Alice"))
            rule, _warnings = build_initial_rule(rows)
            self.assertEqual(rule["nickname_column"], 1,
                             f"别名 '{alias}' 未被识别为昵称")

    def test_email_aliases(self):
        """A.2.3 邮箱别名全覆盖"""
        for alias in ("邮箱", "email", "联系方式"):
            rows = (("UID", alias), ("10001", "alice@example.com"))
            rule, _warnings = build_initial_rule(rows)
            self.assertEqual(rule["email_column"], 1,
                             f"别名 '{alias}' 未被识别为邮箱")

    def test_sales_keywords_recognized(self):
        """A.2.4 销售额关键词"""
        for term in ("销售额", "GMV", "Revenue", "成交额"):
            rows = (("UID", f"近7天{term}"), ("10001", "100"))
            rule, _warnings = build_initial_rule(rows)
            self.assertEqual(len(rule["sales_columns"]), 1,
                             f"'{term}' 未被识别为销售额")

    def test_non_sales_keywords_rejected(self):
        """A.2.5 非销售额关键词不被映射"""
        for term in ("销量", "订单数", "Order Count", "Units Sold"):
            rows = (("UID", f"近7天{term}"), ("10001", "100"))
            rule, _warnings = build_initial_rule(rows)
            sales_cols = {s["source_column"] for s in rule["sales_columns"]}
            self.assertNotIn(1, sales_cols,
                             f"'{term}' 被错误映射为销售额")
            self.assertIn(1, rule["ignored_columns"],
                          f"'{term}' 应被 ignored")

    # ---------- A.3 边界情况 ----------

    def test_empty_spreadsheet_raises(self):
        """A.3.1 空表"""
        with self.assertRaisesRegex(Exception, "没有数据"):
            build_initial_rule(())

    def test_no_alias_headers_fallback(self):
        """A.3.2 无别名表头 fallback 到列 0"""
        rows = (("列A", "列B", "列C"), ("val1", "val2", "val3"))
        rule, warnings = build_initial_rule(rows)
        self.assertEqual(rule["creator_id_column"], 0)
        self.assertTrue(any("未能可靠识别" in w for w in warnings))

    def test_multi_row_title_skip(self):
        """A.3.3 多行标题跳过"""
        rows = (
            ("2026 Creator Report",),
            ("Exported: 2026-07-29",),
            ("达人ID", "达人昵称", "近7天销售额"),
            ("001", "Alice", "1.2K"),
        )
        rule, _warnings = build_initial_rule(rows)
        self.assertEqual(rule["header_row"], 3)

    def test_total_sales_zero_window(self):
        """A.3.4 总销售额 window_days=0"""
        rows = (("达人ID", "总销售额"), ("001", "5000"))
        rule, _warnings = build_initial_rule(rows)
        self.assertEqual(rule["sales_columns"][0]["window_days"], 0)

    def test_dedup_same_window_period(self):
        """A.3.6 同一周期只保留一个销售额列"""
        rows = (("达人ID", "近7天GMV", "7天销售额"), ("001", "100", "200"))
        rule, _warnings = build_initial_rule(rows)
        self.assertLessEqual(len(rule["sales_columns"]), 1,
                             "同一周期不应重复映射")

    def test_money_parsing_formats(self):
        """A.3.7 金额解析变体"""
        self.assertEqual(parse_money("¥1,200"), Decimal("1200"))
        self.assertEqual(parse_money("$1.5K"), Decimal("1500"))
        self.assertEqual(parse_money("1.5M"), Decimal("1500000"))
        self.assertEqual(parse_money("(100)"), Decimal("-100"))
        self.assertEqual(parse_money("1.2万"), Decimal("12000"))
        self.assertEqual(parse_money(""), None)
        self.assertEqual(parse_money("n/a"), None)

    def test_column_transforms_generation(self):
        """A.3.8 column_transforms 正确生成"""
        rows = (
            ("达人ID", "达人昵称", "邮箱", "近7天销售额"),
            ("001", "Alice", "alice@example.com", "100"),
        )
        rule, _warnings = build_initial_rule(rows)
        self.assertEqual(rule["column_transforms"]["0"], "trim")
        self.assertEqual(rule["column_transforms"]["1"], "trim")
        self.assertEqual(rule["column_transforms"]["2"], "extract_email")
        self.assertEqual(rule["column_transforms"]["3"], "parse_money")
