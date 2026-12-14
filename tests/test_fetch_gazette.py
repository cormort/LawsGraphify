"""The 行政院公報 修正總說明 is lifted verbatim and lands on the right 沿革 entry."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from fetch_gazette import order_info, summary_of  # noqa: E402
from graph_builder import with_gazette  # noqa: E402

# pdftotext output of a gazette 「總說明及對照表」 attachment, shortened
ATTACHMENT = """住宅基金收支保管及運用辦法部分條文修正
總說明
  住宅基金收支保管及運用辦法（以下簡稱本辦法）係於六十七年二
月二十七日發布施行。茲為配合住宅法修正，爰修正「住宅基金收支保管及運
用辦法」部分條文，其修正要點如下：
一、 修正本基金設置之法源依據。（修正條文第一條）
二、 修正本基金之來源及用途。（修正條文第三條及第
  四條）
住宅基金收支保管及運用辦法部分條文修正
條文對照表
修     正   條     文現        行   條   文說             明
"""


def test_summary_is_the_text_between_its_heading_and_the_table():
    assert summary_of(ATTACHMENT, ["住宅基金收支保管及運用辦法"]) == (
        "住宅基金收支保管及運用辦法（以下簡稱本辦法）係於六十七年二月二十七日發布施行。"
        "茲為配合住宅法修正，爰修正「住宅基金收支保管及運用辦法」部分條文，其修正要點如下：\n"
        "一、修正本基金設置之法源依據。（修正條文第一條）\n"
        "二、修正本基金之來源及用途。（修正條文第三條及第四條）")


def test_a_wrapped_heading_is_still_found():
    wrapped = ATTACHMENT.replace("部分條文修正\n總說明", "部分條文修正總說\n明", 1)
    assert summary_of(wrapped, ["住宅基金收支保管及運用辦法"]) == summary_of(ATTACHMENT, ["住宅基金收支保管及運用辦法"])


def test_no_summary_when_the_gazette_has_none():
    assert summary_of("行政院令\n修正「住宅基金收支保管及運用辦法」。\n第一條 …", ["住宅基金收支保管及運用辦法"]) == ""


def test_one_order_for_several_laws_gives_each_its_own_summary():
    other = ATTACHMENT.replace("住宅基金", "醫療發展基金").replace("住宅法", "醫療法")
    assert summary_of(other + ATTACHMENT, ["住宅基金收支保管及運用辦法"]) == summary_of(ATTACHMENT, ["住宅基金收支保管及運用辦法"])
    assert summary_of(other + ATTACHMENT, ["不在其中的基金收支保管及運用辦法"]) == ""


def test_order_date_and_number():
    order = "行政院　令\n中華民國\n106\n年\n8\n月\n1\n日\n院授主基法字第\n1060200684A\n號\n修正「…」"
    assert order_info(order) == ("2017-08-01", "1060200684A")


def test_gazette_items_match_entries_by_number_then_date():
    history = [{"date": "2013-08-01", "text": "中華民國一百零二年八月一日行政院院授主基法字第 1020200893A 號令修正發布全文 11 條"},
               {"date": "2017-08-01", "text": "中華民國一百零六年八月一日行政院院授主基法字第 1060200684A 號令修正發布第 1 條條文"},
               {"date": "1978-02-27", "text": "中華民國六十七年二月二十七日行政院令訂定發布"}]
    items = [{"date": "2017-08-02", "number": "1060200684A", "url": "u2017", "summary": "要點"},
             {"date": "2013-08-01", "number": "", "url": "u2013", "summary": ""}]
    assert with_gazette(history, items) == [
        {**history[0], "gazette": "u2013"},
        {**history[1], "gazette": "u2017", "summary": "要點"},
        history[2]]
