"""抽取規則的純文字測試（不需 PDF／瀏覽器）：標題有無都要收到分錄。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import build_entries as be  # noqa: E402


def test_extract_without_section_heading():
    """文件沒有「分錄釋例」標題，只要有借貸行就要收。"""
    rows = be.extract("1. 收到現金\n   借:銀行存款\n   貸:收入\n"
                      "2. 支付費用\n   借:費用\n   貸:銀行存款\n")
    assert [r["no"] for r in rows] == ["1", "2"]
    assert rows[0]["dr"] == ["銀行存款"] and rows[0]["cr"] == ["收入"]


def test_appendix_subsections_7_to_10_are_collected():
    """附錄五的柒～拾是同一附錄的小節，後面還有分錄就不可當成段尾。"""
    text = """附錄五 交易事項分錄釋例
壹、甲類
1. 收到現金
   借:銀行存款
   貸:收入
2. 收到票據
   借:應收票據
   貸:收入
3. 收到利息
   借:銀行存款
   貸:利息收入
柒、乙類
1. 支付費用
   借:費用
   貸:銀行存款
附錄六 其他
"""
    rows = be.extract(text)
    assert [r["no"] for r in rows] == ["1", "2", "3", "1"]
    assert rows[-1]["ctx"] == "柒、乙類"
    assert rows[-1]["dr"] == ["費用"]


def test_appendix_subsections_without_entries_still_end():
    """柒～拾若只是正文說明（後面沒有借貸行），仍應結束，不可把說明併進分錄。"""
    text = """附錄五 交易事項分錄釋例
壹、甲類
1. 收到現金
   借:銀行存款
   貸:收入
2. 收到票據
   借:應收票據
   貸:收入
3. 收到利息
   借:銀行存款
   貸:利息收入
柒、說明
本段只是說明文字，沒有分錄。
"""
    rows = be.extract(text)
    assert len(rows) == 3
    assert all("說明" not in r["ctx"] for r in rows)
