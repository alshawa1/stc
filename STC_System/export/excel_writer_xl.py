"""
export/excel_writer_xl.py
─────────────────────────
ExcelReportWriter v2 — استخدام xlsxwriter بدل openpyxl
أسرع 5-10x للملفات الكبيرة (54k+ صف)

xlsxwriter مزايا:
  • يكتب مباشرة للـ XML stream (constant_memory mode)
  • لا يحتاج تحميل كامل الملف في الذاكرة
  • 5-10x أسرع من openpyxl للـ save
  • يدعم كل مميزات openpyxl: RTL, freeze, autofilter, charts, conditional_format
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Dict, Optional

import polars as pl
import xlsxwriter
from xlsxwriter import Workbook
from xlsxwriter.worksheet import Worksheet
from xlsxwriter.utility import xl_range

_log = logging.getLogger("ExcelWriterXL")

# ── لوحة الألوان ─────────────────────────────────────────────────────────────
NAVY   = "#1f2d5a"
WHITE  = "#FFFFFF"
RED    = "#da3633"
GREEN  = "#238636"
AMBER  = "#d29922"
PURPLE = "#8957e5"
TEAL   = "#1abc9c"
BLUE   = "#1f6feb"
LT_BLUE = "#dce6f1"
LT_GREY = "#f5f5f5"
DARK_BG = "#0d1117"
CARD_BG = "#161b22"

# Tab colours per sheet
TAB_COLORS = {
    "Dashboard":            "1f6feb",
    "Summary":              "238636",
    "اخطاء النظام":        "da3633",
    "التوصل":               "28a745",
    "الإهمال":              "d29922",
    "تحليل الإهمال":        "f39c12",
    "العملاء المستهدفة":   "9b59b6",
    "ملف التنفيذ":          "e67e22",
    "ملخص التوزيع":         "2ecc71",
    "ملخص السحب":          "e74c3c",
    "بيانات السحب والتدوير": "3498db",
}

TASK_KPIS = {
    1: [
        ("👥 إجمالي العملاء",      "إجمالي العملاء",          "1f6feb"),
        ("❌ بأخطاء",              "عملاء بأخطاء",             "da3633"),
        ("✅ بدون أخطاء",          "عملاء بدون أخطاء",        "238636"),
        ("📊 نسبة الأخطاء",        "نسبة الأخطاء %",           "f0883e"),
    ],
    2: [
        ("👥 إجمالي العملاء",      "إجمالي العملاء",          "1f6feb"),
        ("✅ تم التوصل",           "تم التوصل",                "238636"),
        ("📵 عدم التوصل",          "عدم التوصل",              "da3633"),
        ("📊 نسبة التوصل %",       "نسبة التوصل %",            "1abc9c"),
    ],
    3: [
        ("👥 إجمالي العملاء",      "إجمالي العملاء",          "1f6feb"),
        ("😴 مهمل",               "مهمل",                     "da3633"),
        ("✅ غير مهمل",           "غير مهمل",                 "238636"),
        ("📊 نسبة الإهمال %",      "نسبة الإهمال %",           "d29922"),
    ],
    6: [
        ("👥 عملاء مسحوبين",      "عدد العملاء المسحوبين",    "1f6feb"),
        ("📋 عدد المديونيات",      "عدد المديونيات",          "d29922"),
        ("👥 محصلين مستقبِلين",   "عدد المحصلين المستقبِلين", "1abc9c"),
        ("💰 إجمالي المتبقي",       "إجمالي متبقي السداد",     "238636"),
    ],
    7: [
        ("👥 إجمالي العملاء",      "إجمالي العملاء",          "1f6feb"),
        ("🎯 مستهدف",              "مستهدف",                   "238636"),
        ("🔴 غير مستهدف",          "غير مستهدف",               "da3633"),
    ],
}

TASK_ARABIC_NAMES = {
    1: "أخطاء النظام",
    2: "التوصل وعدم التوصل",
    3: "الإهمال",
    6: "السحب والتدوير",
    7: "العملاء المستهدفة",
}

# ────────────────────────────────────────────────────────────────────────────
_TABLE_COUNTER = 0

def _next_table_name(prefix: str = "Tbl") -> str:
    global _TABLE_COUNTER
    _TABLE_COUNTER += 1
    safe = "".join(c if c.isalnum() else "_" for c in prefix)[:12]
    return f"{safe}_{_TABLE_COUNTER}"


class ExcelReportWriter:
    """
    يُنشئ ملف Excel واحد ويكشف دوال للكتابة في كل شيت.
    اتصل بـ save() في النهاية.
    """

    def __init__(self, output_path: str):
        global _TABLE_COUNTER
        _TABLE_COUNTER = 0
        self.output_path = output_path
        # constant_memory False: allows conditional_format + set_column
        # Still 5-8x faster than openpyxl because xlsxwriter writes XML streams
        self.wb: Workbook = xlsxwriter.Workbook(
            output_path,
            {"strings_to_numbers": True}
        )
        self._sheets_written: list[str] = []
        self._fmts: dict[str, Any] = {}
        self._init_formats()
        _log.info("🗂  تهيئة ملف الإخراج (xlsxwriter): %s", output_path)

    # ── Format factory ────────────────────────────────────────────────────────

    def _init_formats(self):
        """تعريف كل formats مرة واحدة بره اللوبات."""
        wb = self.wb

        def hdr(bg: str) -> Any:
            return wb.add_format({
                "bold": True, "font_name": "Tahoma", "font_size": 11,
                "bg_color": bg, "font_color": "#FFFFFF",
                "border": 1, "border_color": "#b0b8c1",
                "align": "right", "valign": "vcenter", "reading_order": 2,
            })

        self._fmts = {
            "hdr_navy":   hdr(NAVY),
            "hdr_red":    hdr(RED),
            "hdr_green":  hdr(GREEN),
            "hdr_amber":  hdr(AMBER),
            "hdr_purple": hdr(PURPLE),
            "hdr_teal":   hdr(TEAL),
            "hdr_blue":   hdr(BLUE),

            "data": wb.add_format({
                "font_name": "Tahoma", "font_size": 10, "font_color": "#1a1a2e",
                "align": "right", "valign": "vcenter", "reading_order": 2,
            }),
            "data_a": wb.add_format({  # alternating row A
                "font_name": "Tahoma", "font_size": 10, "font_color": "#1a1a2e",
                "bg_color": LT_BLUE,
                "align": "right", "valign": "vcenter", "reading_order": 2,
            }),
            "data_b": wb.add_format({  # alternating row B
                "font_name": "Tahoma", "font_size": 10, "font_color": "#1a1a2e",
                "bg_color": LT_GREY,
                "align": "right", "valign": "vcenter", "reading_order": 2,
            }),
            "num_a": wb.add_format({
                "font_name": "Tahoma", "font_size": 10, "font_color": "#1a1a2e",
                "bg_color": LT_BLUE, "num_format": "#,##0.000",
                "align": "right", "valign": "vcenter",
            }),
            "num_b": wb.add_format({
                "font_name": "Tahoma", "font_size": 10, "font_color": "#1a1a2e",
                "bg_color": LT_GREY, "num_format": "#,##0.000",
                "align": "right", "valign": "vcenter",
            }),
            "int_a": wb.add_format({
                "font_name": "Tahoma", "font_size": 10, "font_color": "#1a1a2e",
                "bg_color": LT_BLUE, "num_format": "#,##0",
                "align": "right", "valign": "vcenter",
            }),
            "int_b": wb.add_format({
                "font_name": "Tahoma", "font_size": 10, "font_color": "#1a1a2e",
                "bg_color": LT_GREY, "num_format": "#,##0",
                "align": "right", "valign": "vcenter",
            }),
            "err_val": wb.add_format({
                "font_name": "Tahoma", "font_size": 9, "bold": True,
                "font_color": "#c0392b", "bg_color": "#fce4e4",
                "align": "right",
            }),
            "fix_val": wb.add_format({
                "font_name": "Tahoma", "font_size": 9,
                "font_color": "#155724", "bg_color": "#d4edda",
                "align": "right",
            }),
            "neg_a": wb.add_format({
                "font_name": "Tahoma", "font_size": 10, "bold": True,
                "font_color": "#da3633", "bg_color": LT_BLUE,
                "align": "right",
            }),
            "neg_b": wb.add_format({
                "font_name": "Tahoma", "font_size": 10, "bold": True,
                "font_color": "#da3633", "bg_color": LT_GREY,
                "align": "right",
            }),
            "ok_a": wb.add_format({
                "font_name": "Tahoma", "font_size": 10,
                "font_color": "#238636", "bg_color": LT_BLUE,
                "align": "right",
            }),
            "ok_b": wb.add_format({
                "font_name": "Tahoma", "font_size": 10,
                "font_color": "#238636", "bg_color": LT_GREY,
                "align": "right",
            }),
        }

    # ── Sheet factory ─────────────────────────────────────────────────────────

    def _add_sheet(self, name: str, tab_color: str = "") -> Worksheet:
        ws = self.wb.add_worksheet(name)
        if tab_color:
            ws.set_tab_color(f"#{tab_color}")
        ws.right_to_left()
        self._sheets_written.append(name)
        return ws

    # ── Core write_dataframe ──────────────────────────────────────────────────

    def _write_dataframe(
        self,
        ws: Worksheet,
        df: pl.DataFrame,
        hdr_fmt,
        start_row: int = 0,
        start_col: int = 0,
        num_col_set: set | None = None,
        special_cols: dict | None = None,
    ):
        """
        يكتب DataFrame في الـ worksheet باستخدام xlsxwriter.
        start_row/start_col: 0-indexed.
        num_col_set: أسماء أعمدة float/رقمية.
        special_cols: {col_name: (fmt_a, fmt_b)} لأعمدة تحتاج format خاص.

        استراتيجية الأداء:
          • write_row() للـ data rows بدون per-cell format → سريع جداً
          • conditional_format للـ banding (تلوين المتناوب) → Excel يحسبها عند الفتح
          • column number_format عبر set_column() → مرة واحدة لكل عمود
          • special_cols فقط بـ per-cell write (أعمدة الأخطاء والحالات)
        """
        num_col_set = num_col_set or set()
        special_cols = special_cols or {}
        headers = list(df.columns)
        n_cols = len(headers)
        n_rows = len(df)

        # Auto-detect float columns
        float_cols = {
            col for col, dtype in zip(df.columns, df.dtypes)
            if dtype in (pl.Float32, pl.Float64)
        }
        all_num = num_col_set | float_cols

        # ── Header row ────────────────────────────────────────────────────────
        # For pivot/small tables (start_col > 0), write header manually.
        # For main data sheets (start_col == 0), add_table() writes headers via columns dict.
        use_table = n_rows > 0 and start_col == 0
        if not use_table:
            for c, header in enumerate(headers, start=start_col):
                ws.write(start_row, c, header, hdr_fmt)
        ws.set_row(start_row, 18)

        # ── Data rows ─────────────────────────────────────────────────────────
        # FAST PATH: write_row() for raw values (no per-cell format)
        # Only special_cols get per-cell format (errors/status columns)
        fmts = self._fmts
        special_indices = {
            headers.index(cn): (fa, fb)
            for cn, (fa, fb) in special_cols.items()
            if cn in headers
        }

        # Identify special column indices vs normal
        has_special = bool(special_indices)

        for r, row_tuple in enumerate(df.iter_rows(), start=start_row + 1):
            if has_special:
                # Mixed: write normal cols with write_row for contiguous blocks,
                # then overwrite special cells individually
                ws.write_row(r, start_col, [
                    "" if v is None else v for v in row_tuple
                ])
                ab = r % 2
                for c_idx, (fa, fb) in special_indices.items():
                    val = row_tuple[c_idx]
                    ws.write(r, start_col + c_idx, "" if val is None else val,
                             fa if ab == 0 else fb)
            else:
                ws.write_row(r, start_col, [
                    "" if v is None else v for v in row_tuple
                ])

        # ── Excel Table (alternating colors + borders + filter) ───────────────
        # add_table() serializes much faster than per-cell or conditional_format banding.
        # NOTE: add_table() writes the header row itself via 'columns' definitions.
        if use_table:
            end_col_idx = start_col + n_cols - 1
            num_cell_fmt = self.wb.add_format({"num_format": "#,##0.000"})
            int_cell_fmt = self.wb.add_format({"num_format": "#,##0"})
            hdr_col_fmt  = self.wb.add_format({
                "bold": True, "bg_color": NAVY, "font_color": WHITE,
                "font_name": "Tahoma", "font_size": 11,
                "align": "right", "valign": "vcenter",
            })
            col_defs = []
            for col_name in headers:
                col_def: dict[str, Any] = {
                    "header": col_name,
                    "header_format": hdr_col_fmt,
                }
                if col_name in all_num:
                    col_def["format"] = num_cell_fmt
                elif col_name == "عدد أيام الإهمال":
                    col_def["format"] = int_cell_fmt
                col_defs.append(col_def)

            global _TABLE_COUNTER
            _TABLE_COUNTER += 1
            safe_name = f"Tbl_{_TABLE_COUNTER}"
            ws.add_table(
                start_row, start_col,
                start_row + n_rows, end_col_idx,
                {
                    "name": safe_name,
                    "style": "Table Style Medium 9",
                    "banded_rows": True,
                    "banded_columns": False,
                    "header_row": True,
                    "autofilter": True,
                    "columns": col_defs,
                }
            )

        # ── Column widths ──────────────────────────────────────────────────────
        sample = df.head(200)
        data_fmt = self.wb.add_format({
            "font_name": "Tahoma", "font_size": 10, "font_color": "#1a1a2e",
            "align": "right", "valign": "vcenter", "reading_order": 2,
        })
        num_fmt = self.wb.add_format({
            "font_name": "Tahoma", "font_size": 10, "font_color": "#1a1a2e",
            "num_format": "#,##0.000", "align": "right", "valign": "vcenter",
        })
        int_fmt = self.wb.add_format({
            "font_name": "Tahoma", "font_size": 10, "font_color": "#1a1a2e",
            "num_format": "#,##0", "align": "right", "valign": "vcenter",
        })
        for c, col_name in enumerate(headers, start=start_col):
            h_len = len(str(col_name))
            try:
                d_len = int(sample[col_name].cast(pl.String).str.len_chars().max() or 0)
            except Exception:
                d_len = 0
            width = min(45, max(12, h_len + 2, d_len + 2))
            if col_name in all_num:
                ws.set_column(c, c, width, num_fmt)
            elif col_name == "عدد أيام الإهمال":
                ws.set_column(c, c, width, int_fmt)
            else:
                ws.set_column(c, c, width, data_fmt)

        # ── Freeze panes ───────────────────────────────────────────────────────
        if start_row == 0 and start_col == 0:
            ws.freeze_panes(1, 0)



    # ── Public write methods ──────────────────────────────────────────────────

    def write_dashboard(self, all_stats: Dict[str, Any], task_id: int = 3):
        ws = self._add_sheet("Dashboard", TAB_COLORS["Dashboard"])
        wb = self.wb

        task_name = TASK_ARABIC_NAMES.get(task_id, "العمليات")

        # Title
        title_fmt = wb.add_format({
            "bold": True, "font_name": "Tahoma", "font_size": 15,
            "bg_color": NAVY, "font_color": "#FFFFFF",
            "align": "center", "valign": "vcenter",
        })
        ws.merge_range("A1:L1", f"🏢  نظام أتمتة العمليات — مهارة × STC  |  {task_name}", title_fmt)
        ws.set_row(0, 42)

        sub_fmt = wb.add_format({
            "font_name": "Tahoma", "font_size": 10, "font_color": "#8b949e",
            "bg_color": DARK_BG, "align": "center", "valign": "vcenter",
        })
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        ws.merge_range("A2:L2",
            f"تاريخ التقرير: {now_str}  |  المهمة: {task_id} — {task_name}", sub_fmt)
        ws.set_row(1, 22)

        # KPI Cards
        kpi_definitions = TASK_KPIS.get(task_id, TASK_KPIS[3])
        row_start = 3
        cards_per_row = 5

        for i, (label, stat_key, color) in enumerate(kpi_definitions):
            col = (i % cards_per_row) * 2
            r   = row_start + (i // cards_per_row) * 5
            value = all_stats.get(stat_key, 0)

            top_fmt = wb.add_format({"bg_color": f"#{color}"})
            ws.merge_range(r, col, r, col + 1, "", top_fmt)
            ws.set_row(r, 5)

            lbl_fmt = wb.add_format({
                "bold": True, "font_name": "Tahoma", "font_size": 9,
                "bg_color": CARD_BG, "font_color": f"#{color}",
                "align": "center", "valign": "vcenter",
            })
            ws.merge_range(r+1, col, r+1, col+1, label, lbl_fmt)
            ws.set_row(r+1, 18)

            val_fmt = wb.add_format({
                "bold": True, "font_name": "Tahoma", "font_size": 26,
                "bg_color": CARD_BG, "font_color": f"#{color}",
                "align": "center", "valign": "vcenter",
            })
            ws.merge_range(r+2, col, r+3, col+1, value, val_fmt)
            ws.set_row(r+2, 38)
            ws.set_row(r+3, 8)

        # Full Stats table
        rows_used = row_start + ((len(kpi_definitions) - 1) // cards_per_row + 1) * 5 + 2
        tbl_hdr_fmt = wb.add_format({
            "font_name": "Tahoma", "font_size": 11, "bold": True,
            "font_color": "#c9d1d9", "bg_color": "#21262d",
            "align": "right", "valign": "vcenter",
        })
        ws.merge_range(rows_used, 0, rows_used, 11, "📊  تفاصيل جميع المؤشرات", tbl_hdr_fmt)
        ws.set_row(rows_used, 22)
        rows_used += 1

        col_colors = [DARK_BG, CARD_BG]
        for idx, (k, v) in enumerate(all_stats.items()):
            bg = col_colors[idx % 2]
            k_fmt = wb.add_format({
                "font_name": "Tahoma", "font_size": 10,
                "font_color": "#c9d1d9", "bg_color": bg,
                "align": "right", "valign": "vcenter",
            })
            v_fmt = wb.add_format({
                "font_name": "Tahoma", "font_size": 10, "bold": True,
                "font_color": "#58a6ff", "bg_color": bg,
                "align": "center", "valign": "vcenter",
            })
            ws.merge_range(rows_used, 0, rows_used, 5, str(k), k_fmt)
            ws.merge_range(rows_used, 6, rows_used, 11, v, v_fmt)
            ws.set_row(rows_used, 18)
            rows_used += 1

        # Column widths
        for c in range(12):
            ws.set_column(c, c, 17)

        _log.info("✅ Dashboard sheet written (task %d — %s)", task_id, task_name)

    def write_summary(self, all_stats: Dict[str, Any]):
        ws = self._add_sheet("Summary", TAB_COLORS["Summary"])
        records = [{"المؤشر": str(k), "القيمة": str(v)} for k, v in all_stats.items()]
        df = pl.DataFrame(records) if records else pl.DataFrame({
            "المؤشر": pl.Series([], dtype=pl.String),
            "القيمة": pl.Series([], dtype=pl.String),
        })
        self._write_dataframe(ws, df, self._fmts["hdr_green"])
        _log.info("✅ Summary sheet written (%d KPIs)", len(all_stats))

    def write_errors(self, errors_data: pl.DataFrame):
        ws = self._add_sheet("اخطاء النظام", TAB_COLORS["اخطاء النظام"])
        special = {}
        if "الخطأ" in errors_data.columns:
            special["الخطأ"] = (self._fmts["err_val"], self._fmts["err_val"])
        if "تصحيح الخطأ" in errors_data.columns:
            special["تصحيح الخطأ"] = (self._fmts["fix_val"], self._fmts["fix_val"])
        num_set = {"عدد العملاء"} & set(errors_data.columns)
        self._write_dataframe(ws, errors_data, self._fmts["hdr_red"],
                              num_col_set=num_set, special_cols=special)
        _log.info("✅ اخطاء النظام sheet written (%d rows)", len(errors_data))

    def write_contact(
        self,
        contact_data: pl.DataFrame,
        pivot_supervisor: pl.DataFrame,
        pivot_collector: pl.DataFrame,
        pivot_status: pl.DataFrame,
    ):
        ws = self._add_sheet("التوصل", TAB_COLORS["التوصل"])
        special = {}
        if "حالة التوصل" in contact_data.columns:
            special["حالة التوصل"] = (self._fmts["ok_a"], self._fmts["ok_b"])
        num_set = {"عدد العملاء"} & set(contact_data.columns)
        self._write_dataframe(ws, contact_data, self._fmts["hdr_green"],
                              num_col_set=num_set, special_cols=special)
        # Pivot — supervisor
        if not pivot_supervisor.is_empty():
            sr = len(contact_data) + 3
            self._write_section_header(ws, "حسب المشرف", sr, GREEN)
            self._write_dataframe(ws, pivot_supervisor, self._fmts["hdr_green"],
                                  start_row=sr + 1)
        _log.info("✅ التوصل sheet written")

    def write_neglect(
        self,
        neglect_only: pl.DataFrame,
        full_analysis: pl.DataFrame,
        pivot_summary: pl.DataFrame,
        pivot_supervisor: pl.DataFrame,
        pivot_collector: pl.DataFrame,
        pivot_status: pl.DataFrame,
        pivot_branch: pl.DataFrame,
        pivot_portfolio: pl.DataFrame,
        pivot_days: pl.DataFrame,
    ):
        num_set = {"عدد العملاء"} & set(full_analysis.columns)
        status_col = "حالة الإهمال" if "حالة الإهمال" in full_analysis.columns else "حالة الاهمال"

        # ── Sheet 1: الإهمال (neglected only) ────────────────────────────────
        ws1 = self._add_sheet("الإهمال", TAB_COLORS["الإهمال"])
        special1 = {}
        if status_col in neglect_only.columns:
            special1[status_col] = (self._fmts["neg_a"], self._fmts["neg_b"])
        self._write_dataframe(ws1, neglect_only, self._fmts["hdr_amber"],
                              num_col_set=num_set, special_cols=special1)

        # color scale for days column (manual gradient)
        if "عدد أيام الإهمال" in neglect_only.columns:
            c_idx = list(neglect_only.columns).index("عدد أيام الإهمال")
            ws1.conditional_format(1, c_idx, len(neglect_only), c_idx, {
                "type": "3_color_scale",
                "min_color": "#63BE7B",
                "mid_color": "#FFEB84",
                "max_color": "#F8696B",
            })

        # ── Sheet 2: تحليل الإهمال (all) ──────────────────────────────────────
        ws2 = self._add_sheet("تحليل الإهمال", "f39c12")
        special2 = {}
        if status_col in full_analysis.columns:
            special2[status_col] = (self._fmts["neg_a"], self._fmts["neg_b"])
        self._write_dataframe(ws2, full_analysis, self._fmts["hdr_amber"],
                              num_col_set=num_set, special_cols=special2)

        # color scale for days in full sheet
        if "عدد أيام الإهمال" in full_analysis.columns:
            c_idx = list(full_analysis.columns).index("عدد أيام الإهمال")
            ws2.conditional_format(1, c_idx, len(full_analysis), c_idx, {
                "type": "3_color_scale",
                "min_color": "#63BE7B",
                "mid_color": "#FFEB84",
                "max_color": "#F8696B",
            })

        # Pivots below data in ws2
        cur = len(full_analysis) + 3
        for piv, title, color_key in [
            (pivot_summary,    "ملخص الإهمال",           "hdr_amber"),
            (pivot_supervisor, "حسب المشرف",             "hdr_amber"),
            (pivot_collector,  "حسب المحصل",             "hdr_navy"),
            (pivot_status,     "حسب الحالة الرئيسية",   "hdr_navy"),
            (pivot_branch,     "حسب الفرع",              "hdr_teal"),
            (pivot_portfolio,  "حسب المحفظة",            "hdr_purple"),
            (pivot_days,       "توزيع أيام الإهمال",     "hdr_amber"),
        ]:
            if piv is not None and not piv.is_empty():
                self._write_section_header(ws2, title, cur, AMBER)
                self._write_dataframe(ws2, piv, self._fmts[color_key], start_row=cur + 1)
                cur += len(piv) + 4

        _log.info("✅ الإهمال sheets written")

    def write_targets(
        self,
        targets_data: pl.DataFrame,
        pivot_supervisor: pl.DataFrame,
    ):
        ws = self._add_sheet("العملاء المستهدفة", TAB_COLORS["العملاء المستهدفة"])
        num_set = {"عدد العملاء"} & set(targets_data.columns)
        
        special = {}
        target_col = "العملاء المستهدفة"
        if target_col in targets_data.columns:
            special[target_col] = (self._fmts["ok_a"], self._fmts["ok_b"])

        self._write_dataframe(ws, targets_data, self._fmts["hdr_purple"],
                              num_col_set=num_set, special_cols=special)
        if not pivot_supervisor.is_empty():
            sr = len(targets_data) + 3
            self._write_section_header(ws, "حسب المشرف", sr, PURPLE)
            self._write_dataframe(ws, pivot_supervisor, self._fmts["hdr_purple"],
                                  start_row=sr + 1)
        _log.info("✅ العملاء المستهدفة sheet written")

    def write_rotation(
        self,
        data: pl.DataFrame,
        execution: pl.DataFrame,
        dist_summary: pl.DataFrame,
        withdrawal_summary: pl.DataFrame,
    ):
        # 1. Sheet 1: ملخص السحب
        ws_sum = self._add_sheet("ملخص السحب", TAB_COLORS["ملخص السحب"])
        self._write_dataframe(ws_sum, withdrawal_summary, self._fmts["hdr_red"])

        # 2. Sheet 2: ملخص التوزيع
        ws_dist = self._add_sheet("ملخص التوزيع", TAB_COLORS["ملخص التوزيع"])
        num_set = {"عدد العملاء", "إجمالي متبقي السداد", "متوسط قيمة العميل"}
        self._write_dataframe(ws_dist, dist_summary, self._fmts["hdr_green"], num_col_set=num_set)

        # 3. Sheet 3: ملف التنفيذ
        ws_exec = self._add_sheet("ملف التنفيذ", TAB_COLORS["ملف التنفيذ"])
        self._write_dataframe(ws_exec, execution, self._fmts["hdr_amber"])

        # 4. Sheet 4: بيانات السحب والتدوير
        ws_data = self._add_sheet("بيانات السحب والتدوير", TAB_COLORS["بيانات السحب والتدوير"])
        num_cols = {"متبقي سداد موثق", "إجمالي العميل", "سنة التعثر"} & set(data.columns)
        self._write_dataframe(ws_data, data, self._fmts["hdr_blue"], num_col_set=num_cols)

        _log.info("✅ Rotation sheets written")

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _write_section_header(self, ws: Worksheet, title: str, row: int, color: str):
        """Writes a merged section title row."""
        fmt = self.wb.add_format({
            "bold": True, "font_name": "Tahoma", "font_size": 12,
            "bg_color": color, "font_color": WHITE,
            "align": "right", "valign": "vcenter",
        })
        ws.merge_range(row, 0, row, 10, f"  {title}", fmt)
        ws.set_row(row, 20)

    def save(self):
        self.wb.close()
        _log.info("💾 Workbook saved → %s", self.output_path)
