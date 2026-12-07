"""會計制度分錄釋例查詢頁（web/entries.html）的瀏覽器測試。

以真實 entries.json 跑；Playwright 未安裝時整組略過（與 test_web.py 相同）。
"""

import functools
import http.server
import json
import os
import shutil
import threading
from urllib.parse import quote

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(directory):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=directory))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/"


@pytest.fixture(scope="module")
def base_url():
    server, url = serve(WEB)
    yield url
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:
            if os.environ.get("CI"):
                raise  # 部署前的測試不可用略過蒙混
            pytest.skip(f"no browser for Playwright: {e}")
        yield browser
        browser.close()


@pytest.fixture
def page(browser, base_url):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    yield page
    context.close()
    assert errors == []


def open_page(page, base_url, hash_fragment=""):
    page.goto(base_url + "entries.html" + hash_fragment)
    page.wait_for_selector("table.ov, table.ent, #reset", timeout=30000)


def total_hits(page):
    text = page.inner_text("#n")
    return int(text.split("筆")[0].replace(",", "").strip())


def test_overview_lists_systems_and_counts(page, base_url):
    open_page(page, base_url)
    assert "制度" in page.inner_text("#n")
    assert page.locator("table.ov").count() >= 5
    assert page.locator("[data-kind]").count() >= 3


def test_page_has_h1_and_manifest(page, base_url):
    open_page(page, base_url)
    assert page.locator("h1").count() == 1
    assert page.locator('link[rel="manifest"]').count() == 1


def test_theme_and_font_controls(page, base_url):
    open_page(page, base_url)
    page.click("#prefs-btn")
    page.click('[data-theme-opt="dark"]')
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"
    before = page.evaluate("parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--fs'))")
    page.click('[data-font="1"]')
    after = page.evaluate("parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--fs'))")
    assert after == before + 2
    assert page.evaluate("JSON.parse(localStorage.getItem('theme'))") == "dark"


def test_recent_systems_after_leaving_a_system(page, base_url):
    open_page(page, base_url, "#src=" + quote("作01-1 行政院國家發展基金會計制度"))
    page.wait_for_selector("table.ent")
    page.click("#back-ov")
    page.wait_for_selector("table.ov")
    assert "最近查看" in page.inner_text(".recent-bar")
    assert "作01-1" in page.inner_text(".recent-bar")


def test_updated_data_offers_reload(browser, tmp_path):
    """entries_meta.json 的 hash 變了，回到前景時要提示重新載入。"""
    site = tmp_path / "web"
    shutil.copytree(WEB, site)
    server, url = serve(site)
    context = browser.new_context(service_workers="block")
    page = context.new_page()
    try:
        page.goto(url + "entries.html")
        page.wait_for_selector("table.ov", timeout=30000)
        assert page.locator("#upd").is_hidden()
        path = site / "entries_meta.json"
        meta = json.loads(path.read_text(encoding="utf-8"))
        meta["hash"] = "changed-for-test"
        path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        later = os.path.getmtime(path) + 60
        os.utime(path, (later, later))
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_selector("#upd:not([hidden])")
    finally:
        context.close()
        server.shutdown()


def test_overview_notes_systems_without_entries(page, base_url):
    open_page(page, base_url)
    note = page.inner_text(".cap-note")
    assert "沒有分錄內容" in note
    assert "特08-1" in note


def test_search_marks_terms(page, base_url):
    open_page(page, base_url, "#q=" + quote("折舊"))
    page.wait_for_selector("table.ent")
    assert total_hits(page) > 0
    assert page.locator("mark").count() > 0


def test_extra_column_header_names_actual_content(page, base_url):
    """第二欄常是記帳憑證，不該一律寫成「預算科目／備註」。"""
    open_page(page, base_url, "#src=" + quote("作01-1 行政院國家發展基金會計制度"))
    page.wait_for_selector("table.ent")
    heads = page.locator("table.ent thead th").all_inner_texts()
    assert "記帳憑證" in heads
    assert "預算科目／備註" not in heads


def test_load_more_reveals_all_hits(page, base_url):
    open_page(page, base_url, "#q=" + quote("折舊"))
    page.wait_for_selector("table.ent")
    hits = total_hits(page)
    if hits <= 300:
        pytest.skip("目前搜尋結果未超過單頁上限")
    note = page.inner_text(".cap-note")
    assert "300" in note and str(hits) in note
    page.click("#more")
    page.wait_for_function("() => !document.querySelector('.cap-note')")
    assert page.locator("table.ent tbody tr[data-grp-row]").count() == hits


def test_account_lookup_drops_stale_kind_filter(page, base_url):
    """點科目反查時，先前選的基金別不能留著把結果濾掉。"""
    open_page(page, base_url, "#q=" + quote("折舊") + "&kind=" + quote("作"))
    page.wait_for_selector("td.entry-cell .acc")
    page.locator("td.entry-cell .acc").first.click()
    page.wait_for_function("() => location.hash.includes('%E7%A7%91%E7%9B%AE') || location.hash.includes('科目')")
    assert "kind=" not in page.evaluate("location.hash")


def test_account_span_is_keyboard_operable(page, base_url):
    open_page(page, base_url, "#q=" + quote("銀行存款"))
    page.wait_for_selector("td.entry-cell .acc")
    page.eval_on_selector("td.entry-cell .acc", "el => el.focus()")
    page.keyboard.press("Enter")
    page.wait_for_function("() => decodeURIComponent(location.hash).includes('科目:')")


def test_empty_state_offers_reset(page, base_url):
    open_page(page, base_url, "#q=" + quote("zzz-no-such-entry"))
    page.wait_for_selector("#reset")
    page.click("#reset")
    page.wait_for_selector("table.ov")
    assert page.evaluate("location.hash") == ""
