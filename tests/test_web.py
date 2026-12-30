"""Browser tests for the query page (web/index.html), run on the real law data.

Skipped where Playwright is not installed (the Mac mini's update run). The GitHub
deploy job installs it and runs these first, so a broken page is never deployed.
"""

import csv
import functools
import http.server
import io
import json
import os
import re
import shutil
import threading
from urllib.parse import quote

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Server(http.server.ThreadingHTTPServer):
    request_queue_size = 128  # the page fetches every law at once; macOS resets connections past the default 5


def serve(directory):
    server = Server(("127.0.0.1", 0), functools.partial(QuietHandler, directory=directory))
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
                raise  # the deploy gate must not pass by skipping
            pytest.skip(f"no browser for Playwright: {e}")
        yield browser
        browser.close()


@pytest.fixture
def page(browser, base_url):
    """A fresh phone-sized page with all laws loaded; fails on any page error."""
    context = browser.new_context(viewport={"width": 390, "height": 800}, service_workers="block",
                                  permissions=["clipboard-read", "clipboard-write"])
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base_url + "#")
    page.wait_for_selector("details")
    yield page
    context.close()
    assert errors == []


def go(page, query):
    """Same-page navigation, like tapping a link; returns once the view is rendered."""
    page.evaluate("""h => new Promise(done => {
        addEventListener("hashchange", () => setTimeout(done), { once: true });
        location.hash = h;
    })""", quote(query))


def test_first_load_uses_law_bundles(browser, base_url):
    """First visit should fetch a handful of bundles, not one request per law."""
    context = browser.new_context(service_workers="block")
    page = context.new_page()
    urls = []
    page.on("request", lambda request: urls.append(request.url))
    try:
        page.goto(base_url + "#")
        page.wait_for_selector("details", timeout=30000)
        assert page.locator("h1").count() == 1
        assert [u for u in urls if "/laws/bundles/" in u and u.endswith(".json")]
        law_files = [u for u in urls if "/laws/" in u and u.endswith(".json") and "/bundles/" not in u]
        assert len(law_files) < 40, f"first load fetched {len(law_files)} law files"
    finally:
        context.close()


def test_layout_keeps_text_and_citations(page):
    """Line breaks, hanging items and marks may restructure an article, never lose
    a character or a citation link."""
    result = page.evaluate("""() => {
        const hrefs = html => {
            const d = document.createElement("div");
            d.innerHTML = html;
            return [d, [...new Set([...d.querySelectorAll("a.cite")].map(a => a.getAttribute("href")))].sort().join()];
        };
        const lost = [], cut = [];
        let items = 0;
        for (const n of nodes.values()) {
            const [laid, laidHrefs] = hrefs(formatText(n));
            if (laid.textContent.replace(/ /g, "") !== n.text.replace(/ /g, "")) lost.push(n.id);
            if (laidHrefs !== hrefs(linkify(n))[1]) cut.push(n.id);
            items += laid.querySelectorAll(".item").length;
        }
        return { articles: nodes.size, lost, cut, items };
    }""")
    assert result["articles"] > 1000
    assert result["lost"] == []
    assert result["cut"] == []
    assert result["items"] > 500  # markers still recognized


def test_items_hang_and_nest(page):
    go(page, "預算法第4條")
    text = page.locator(".card .text").first
    assert text.locator(":scope > .item > .mk").first.inner_text() == "一、"
    assert text.locator(".item .item > .mk").first.inner_text().startswith("（一）")


def test_search_marks_terms_and_carries_them_to_the_article(page):
    go(page, "流用 預備金")
    found = int(re.search(r"找到 (\d+) 條", page.locator("h3").first.inner_text()).group(1))
    assert found > 0
    assert page.locator(".card mark").count() >= found
    hit = page.locator(".hit-head a").first
    assert "?mark=" in hit.get_attribute("href")
    hit.click()
    page.wait_for_selector(".card h2")
    assert page.locator(".card .text mark").count() > 0


def test_marks_cover_every_occurrence(page):
    """Every occurrence of a term is marked in full, in plain text and inside citations."""
    result = page.evaluate("""() => {
        let expected = 0, marked = 0;
        for (const n of nodes.values()) {
            const ranges = hitRanges(n, ["預算", "條"]);  // every citation holds a 條
            const d = document.createElement("div");
            d.innerHTML = formatText(n, null, ranges);
            expected += ranges.reduce((sum, [a, b]) => sum + b - a, 0);
            marked += [...d.querySelectorAll("mark")].reduce((sum, m) => sum + m.textContent.length, 0);
        }
        return { expected, marked };
    }""")
    assert result["expected"] > 1000
    assert result["marked"] == result["expected"]


def test_tai_and_tai_variant_find_the_same(page):
    counts = []
    for query in ("台灣", "臺灣"):
        go(page, query)
        counts.append(page.locator("h3").first.inner_text())
    assert counts[0] == counts[1]
    assert "找到 0 條" not in counts[0]


def test_article_and_full_text_views(page, base_url):
    go(page, "預算法第62條")
    assert page.locator(".card h2").first.inner_text() == "預算法 第 62 條"
    assert page.locator(".card").first.locator("[data-copy]").count() == 1
    go(page, "預算法")
    index = json.load(open(os.path.join(WEB, "laws", "index.json"), encoding="utf-8"))
    count = next(law["count"] for law in index["laws"] if law["code"] == "BUDGET")
    assert page.locator("#full-text .law-article").count() == count
    assert page.locator("#scrubber").is_visible()
    page.evaluate("document.getElementById('a-BUDGET-0062').scrollIntoView()")
    page.wait_for_function("document.querySelector('#scrubber .bubble').textContent.startsWith('第 62 條')")


def test_fund_rule_lists_its_amendment_history(page):
    index = json.load(open(os.path.join(WEB, "laws", "index.json"), encoding="utf-8"))
    law = next(law for law in index["laws"] if law["name"] == "住宅基金收支保管及運用辦法")
    go(page, law["name"])
    history = page.locator("details.history")
    assert history.locator(":scope > summary").inner_text().endswith(f"修正沿革（{len(law['history'])} 筆）")
    history.locator(":scope > summary").click()
    items = history.locator(".history-list li")
    assert items.count() == len(law["history"])
    assert items.first.inner_text() == law["history"][0]["text"]
    # an amendment the gazette explains carries its 修正總說明, verbatim, and the gazette link
    n, entry = next((n, h) for n, h in enumerate(law["history"]) if h.get("summary"))
    item = items.nth(n)
    item.locator("details.history-summary > summary").click()
    assert item.locator("details.history-summary p").first.inner_text() == entry["summary"].split("\n")[0]
    assert item.locator(f'a[href="{entry["gazette"]}"]').count() == 1
    go(page, "預算法")
    assert page.locator("details.history").count() == 0


def test_amendment_cases_across_funds(page):
    index = json.load(open(os.path.join(WEB, "laws", "index.json"), encoding="utf-8"))
    rows = [h for law in index["laws"] if law.get("history") for h in law["history"]]
    go(page, "基金")
    page.get_by_text("修正案例（").click()
    page.wait_for_selector(".cases")
    assert page.locator("#section-count").inner_text() == str(len(rows))
    # a keyword finds the funds whose 修正總說明 mention it, opened to show why
    page.fill("#q", "賸餘")
    page.locator("#q").dispatch_event("input")
    page.check('input[name="s"]')
    expected = sum(1 for h in rows if h.get("summary") and "賸餘" in h["summary"] + h["text"])
    assert page.locator(".case:not([hidden])").count() == expected > 0
    assert page.locator(".case:not([hidden]) details.history-summary[open]").count() == expected
    assert page.locator(".case:not([hidden]) mark").first.inner_text() == "賸餘"
    page.click("#section-reset")
    assert page.locator(".case:not([hidden])").count() == len(rows)
    assert page.locator(".cases mark").count() == 0


def test_print_shows_the_filtered_text_without_controls(page):
    go(page, "預算法")
    page.evaluate("window.print = () => { window.printed = true; }")
    page.click("[data-print]")
    assert page.evaluate("window.printed")
    page.check("#only-cited")
    page.emulate_media(media="print")
    assert page.locator(".topbar").is_hidden() and page.locator("[data-print]").is_hidden()
    assert page.locator(".controls").is_hidden() and page.locator("#full-text .star").first.is_hidden()
    shown = page.locator("#full-text .law-article:visible").count()
    assert 0 < shown < page.locator("#full-text .law-article").count()
    assert page.locator("#full-text .law-article.is-cited").count() == shown


def test_wide_screen_keeps_the_title_beside_the_text(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    go(page, "預算法")
    side, text = page.locator(".split .side").bounding_box(), page.locator("#full-text").bounding_box()
    assert side["x"] + side["width"] <= text["x"]
    assert page.locator(".toc").evaluate("d => d.open")


def test_favourites_export_and_import(page, base_url):
    go(page, "預算法")
    page.locator("#full-text .star").nth(2).click()
    go(page, "")
    group = page.locator(".fav-group").first
    assert "預算法" in group.inner_text() and "第 3 條" in group.inner_text()

    page.click("[data-fav-io=export]")
    page.wait_for_function("navigator.clipboard.readText().then(t => t.length > 0)")
    exported = page.evaluate("navigator.clipboard.readText()")
    assert exported == "BUDGET-0003"

    page.evaluate("localStorage.clear()")
    page.reload()
    page.wait_for_selector("[data-fav-io=import]")
    page.click("[data-fav-io=import]")
    page.wait_for_selector("#fav-modal[open]")
    page.fill("#fav-import-text", exported + " bogus")
    assert "1 筆有效" in page.locator("#fav-import-preview").inner_text()
    page.click("#fav-import-confirm")
    page.wait_for_selector(".fav-group")
    assert "第 3 條" in page.locator(".fav-group").first.inner_text()


def test_update_marks_amended_articles(page):
    """The phone holds an older 預算法 (第 62 條 worded differently, 第 3 條 missing);
    downloading the update marks exactly those two."""
    page.evaluate("""async () => {
        const cache = await caches.open("laws-data");
        const law = await (await cache.match("laws/BUDGET.json")).json();
        law.nodes = law.nodes.filter(n => n.id !== "BUDGET-0003");
        law.nodes.find(n => n.id === "BUDGET-0062").text = "舊條文";
        await cache.put("laws/BUDGET.json", new Response(JSON.stringify(law)));
        const index = await (await cache.match("laws/index.json")).json();
        index.laws.find(l => l.code === "BUDGET").hash = "old";
        await cache.put("laws/index.json", new Response(JSON.stringify(index)));
    }""")
    page.reload()
    page.wait_for_selector("#update-bar:not([hidden])")
    assert "預算法" in page.locator("#update-bar span").inner_text()
    with page.expect_navigation():
        page.click("#update-yes")
    page.wait_for_selector("details")
    stored = page.evaluate("JSON.parse(localStorage.getItem('amended'))")
    assert sorted(a["id"] for a in stored) == ["BUDGET-0003", "BUDGET-0062"]
    assert "2 條" in page.locator(".amended-law summary", has_text="預算法").inner_text()  # one row per law
    page.click(".amended-law summary")
    assert "第 62 條" in page.locator(".amended-law").inner_text()
    page.click("#amended-close")
    assert page.locator("#amended-list").count() == 0
    page.reload()  # stays closed, while the article keeps its mark
    page.wait_for_selector("#groups details")
    assert page.locator("#amended-list").count() == 0
    go(page, "預算法第62條")
    assert page.locator(".badge.amended").inner_text().startswith("新修正")


def test_attachment_names_link_to_the_original(page):
    result = page.evaluate("""() => {
        let named = 0;
        const unlinked = [];
        for (const n of nodes.values()) {
            const url = lawUrl.get(n.law_code);
            if (!url || !/\\.(pdf|odt)/i.test(n.text)) continue;
            named++;
            const d = document.createElement("div");
            d.innerHTML = formatText(n);
            if (![...d.querySelectorAll("a[target=_blank]")].every(a => a.href === url) ||
                !d.querySelector("a[target=_blank]")) unlinked.push(n.id);
        }
        return { named, unlinked };
    }""")
    assert result["named"] > 0
    assert result["unlinked"] == []


def test_back_button_returns_to_where_a_link_was_followed(page):
    go(page, "預算法")
    assert page.locator("#back").is_hidden() or page.locator("#back").text_content() == "← 首頁"
    page.evaluate("document.getElementById('a-BUDGET-0033').scrollIntoView()")
    y = page.evaluate("scrollY")
    page.locator("#a-BUDGET-0033 a.cite").first.click()
    page.wait_for_function("document.getElementById('back').textContent === '← 預算法'")
    target = page.evaluate("location.hash")

    page.locator(".hit-head > a").first.click()  # a second hop, to an article citing this one
    page.wait_for_function("document.getElementById('back').textContent.startsWith('← 預算法 第')")
    page.reload()  # the way back survives a reload
    page.wait_for_selector("#back:not([hidden])")
    page.click("#back")
    page.wait_for_function(f"location.hash === {json.dumps(target)}")
    page.click("#back")
    page.wait_for_function("location.hash === '#' + encodeURIComponent('預算法')")
    page.wait_for_function(f"Math.abs(scrollY - {y}) < 2")
    assert page.locator("#full-text").count() == 1


def test_no_back_button_on_the_home_page(page):
    go(page, "預算法")
    page.click("#back")  # back to the entry the visit started on
    page.wait_for_function("!location.hash.slice(1) && document.getElementById('back').hidden")
    go(page, "預算法")
    page.click('nav a[data-tab="law"]')  # forward to it through a link
    page.wait_for_function("!location.hash.slice(1) && document.getElementById('back').hidden")


def test_new_version_offers_a_reload(browser, tmp_path):
    """After a deploy the phone first shows its cached page; sw.js fetches the new
    one, notices the difference and the page offers to reload into it."""
    site = tmp_path / "web"
    shutil.copytree(WEB, site)
    server, url = serve(site)
    context = browser.new_context()  # service worker on
    page = context.new_page()
    try:
        page.goto(url + "#")
        page.wait_for_selector("details")
        page.evaluate("navigator.serviceWorker.ready")
        page.reload()  # now answered by the service worker
        page.wait_for_selector("details")
        assert page.evaluate("!!navigator.serviceWorker.controller")
        assert page.locator("#app-update").is_hidden()  # same page: nothing to offer

        index = site / "index.html"
        index.write_text(index.read_text(encoding="utf-8").replace("原始碼</a>", "原始碼</a> v2"), encoding="utf-8")
        later = os.path.getmtime(index) + 60  # the test server's Last-Modified has 1 s resolution
        os.utime(index, (later, later))
        page.reload()
        page.wait_for_selector("#app-update:not([hidden])")
        assert "v2" not in page.locator("footer").inner_text()  # still the cached page
        with page.expect_navigation():
            page.click("#app-reload")
        page.wait_for_selector("details")
        assert "v2" in page.locator("footer").inner_text()
    finally:
        context.close()
        server.shutdown()


def installed_app(browser, tmp_path):
    """A copy of the site opened once and then answered by its service worker."""
    site = tmp_path / "web"
    shutil.copytree(WEB, site)
    server, url = serve(site)
    context = browser.new_context()
    page = context.new_page()
    page.goto(url + "#")
    page.wait_for_selector("details")
    page.evaluate("navigator.serviceWorker.ready")
    page.reload()
    page.wait_for_selector("details")
    assert page.evaluate("!!navigator.serviceWorker.controller")
    return site, server, context, page


def deploy(path, old, new):
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    later = os.path.getmtime(path) + 60
    os.utime(path, (later, later))


def test_resumed_app_offers_a_reload(browser, tmp_path):
    """An installed app brought back from the background is not reloaded, so it
    checks for a newer page when it comes to the front."""
    site, server, context, page = installed_app(browser, tmp_path)
    try:
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_timeout(500)
        assert page.locator("#app-update").is_hidden()  # nothing new yet
        deploy(site / "index.html", "原始碼</a>", "原始碼</a> v2")
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_selector("#app-update:not([hidden])")
    finally:
        context.close()
        server.shutdown()


def test_new_service_worker_offers_a_reload(browser, tmp_path):
    """A deploy that also changes sw.js: the new worker caches the new page while
    installing, so it tells the pages still showing the old one."""
    site, server, context, page = installed_app(browser, tmp_path)
    try:
        deploy(site / "index.html", "原始碼</a>", "原始碼</a> v2")
        deploy(site / "sw.js", 'const CACHE = "laws-v', 'const CACHE = "laws-test-v')
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_selector("#app-update:not([hidden])")
    finally:
        context.close()
        server.shutdown()


def exported_rows(page):
    """Clicks 匯出 and parses the downloaded CSV."""
    with page.expect_download() as download:
        page.click("[data-export]")
    data = open(download.value.path(), encoding="utf-8").read()
    assert data.startswith("﻿")  # so Excel reads the Chinese
    return list(csv.reader(io.StringIO(data[1:])))


def test_export_results_as_csv(page):
    go(page, "流用 預備金")
    found = int(re.search(r"找到 (\d+) 條", page.locator("h3").first.inner_text()).group(1))
    rows = exported_rows(page)
    assert rows[0] == ["法規", "條次", "條文", "連結"]
    assert len(rows) == found + 1
    assert all("流用" in r[2] and "預備金" in r[2] for r in rows[1:])
    assert rows[1][3].endswith("#" + page.locator(".hit-head a").first.get_attribute("href").split("#")[1].split("?")[0])

    go(page, "預算法第62條")
    cited = int(re.search(r"被 (\d+) 條", page.locator(".section-head h3").inner_text()).group(1))
    assert len(exported_rows(page)) == cited + 1

    go(page, "預算法")
    total = page.locator("#full-text .law-article").count()
    assert len(exported_rows(page)) == total + 1
    page.check("#only-cited")
    shown = page.locator("#full-text .law-article.is-cited").count()
    assert 0 < shown < total
    assert len(exported_rows(page)) == shown + 1


def test_read_aloud(browser, base_url):
    """朗讀 reads an article; in a law's full text it goes on through the articles
    showing; 停止, the 朗讀全文 button and leaving the page stop it."""
    context = browser.new_context(viewport={"width": 390, "height": 800}, service_workers="block")
    # A stand-in voice: utterances wait until the test finishes them
    context.add_init_script("""
        window.spoken = [];
        window.rates = [];
        const queue = [];
        Object.defineProperty(window, "speechSynthesis", { value: {
            speak(u) { spoken.push(u.text); rates.push(u.rate); queue.push(u); },
            cancel() { queue.length = 0; },
            getVoices: () => [],
        } });
        // Ends sentence after sentence until the article being read is done
        window.finishSpeaking = () => {
            const id = speaking?.ids[speaking.i];
            while (queue.length && speaking?.ids[speaking.i] === id) queue.shift().onend(new Event("end"));
        };
    """)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base_url + "#")
    page.wait_for_selector("details")

    go(page, "預算法第62條")
    button = page.locator(".card").first.locator("[data-speak]")
    button.click()
    assert button.inner_text() == "停止"
    page.evaluate("finishSpeaking()")
    text = page.evaluate("nodes.get('BUDGET-0062').text")
    assert "".join(page.evaluate("spoken")) == "預算法 第 62 條。" + text
    assert button.inner_text() == "朗讀"
    assert set(page.evaluate("rates")) == {1}

    # Speed: steps through the rates, is remembered, and applies from the next sentence
    button.click()
    assert page.locator("#speech-bar").is_visible()
    page.click("#prefs-btn")
    rate = page.locator("#rate-btn")
    assert rate.is_visible()
    assert rate.inner_text() == "🔊 1×"
    rate.click()
    assert rate.inner_text() == "🔊 1.25×"
    assert page.evaluate("JSON.parse(localStorage.getItem('speechRate'))") == 1.25
    page.evaluate("finishSpeaking()")
    assert page.evaluate("rates.at(-1)") == 1.25
    for _ in range(4):
        rate.click()
    assert rate.inner_text() == "🔊 1×"
    page.click("#prefs-btn")  # close popover

    go(page, "預算法")
    page.evaluate("spoken.length = 0")
    page.locator("[data-speak='BUDGET-0062']").click()
    assert page.locator(".law-article.speaking").get_attribute("id") == "a-BUDGET-0062"
    assert page.evaluate("spoken[0]").startswith("預算法 第 62 條。")
    page.evaluate("finishSpeaking()")
    after = page.evaluate("document.querySelector('#a-BUDGET-0062 ~ .law-article').id")
    assert page.locator(".law-article.speaking").get_attribute("id") == after
    assert page.evaluate("spoken.at(-1)").startswith("第 ")  # no law name again
    assert page.locator("[data-speak-all]").inner_text() == "停止朗讀"
    page.locator("[data-speak-all]").click()
    assert page.locator(".law-article.speaking").count() == 0
    assert page.locator("[data-speak-all]").inner_text() == "朗讀全文"
    assert page.locator("#speech-bar").is_hidden()

    page.locator("[data-speak-all]").click()
    assert page.locator(".law-article.speaking").get_attribute("id") == "a-BUDGET-0001"
    go(page, "預算法第1條")
    assert page.evaluate("speaking") is None
    context.close()
    assert errors == []


def test_clean_search_bar_and_scoped_search(page):
    go(page, "基金")
    assert page.input_value("#q") == ""
    assert "收支辦法" in page.locator("#search-scope").inner_text()

    go(page, "其他")
    assert page.input_value("#q") == ""
    assert page.locator("#search-scope").is_hidden()

    go(page, "預算法")
    assert page.input_value("#q") == ""
    assert "預算法" in page.locator("#search-scope").inner_text()
    page.fill("#q", "流用")
    page.press("#q", "Enter")
    page.wait_for_selector(".search-summary")
    assert "在《預算法》中找到" in page.locator("h3").first.inner_text()

    assert page.locator("#q-clear").is_visible()
    page.click("#search-broaden .scope-x")
    page.wait_for_function("location.hash === '#' + encodeURIComponent('流用')")

    go(page, "附屬單位預算執行要點")  # a long name is cut short, the × beside it is not
    assert page.evaluate("""() => {
        const x = document.querySelector("#search-scope .scope-x").getBoundingClientRect();
        return x.width > 0 && x.right <= document.getElementById("search-scope").getBoundingClientRect().right;
    }""")
    page.click("#search-scope")
    assert page.locator("#search-scope").is_hidden()


def test_each_keyword_can_be_removed(page):
    go(page, "預算法 預算 流用 -執行")
    remove = lambda word: page.click(f'.search-terms a.term:has-text("{word}") .scope-x')
    at = lambda query: page.wait_for_function(f"location.hash === '#' + encodeURIComponent({json.dumps(query)})")
    assert page.locator(".search-terms a.term").count() == 3
    remove("-執行")
    at("預算法 預算 流用")
    remove("流用")
    at("預算法 預算")
    page.click(".search-terms a.term .scope-x")  # the last one: the law itself
    at("預算法")
    page.wait_for_selector("#full-text")
    go(page, "流用")
    page.click(".search-terms a.term .scope-x")
    page.wait_for_function("!location.hash.slice(1) && !document.getElementById('q').value")


def test_section_filters_counter_and_reset(page):
    go(page, "基金")
    total = int(page.locator("#section-count").inner_text())
    assert total > 50
    page.select_option("select[name=t]", "作業基金")
    filtered = page.locator("#section-count").inner_text()
    assert "/" in filtered
    shown = int(filtered.split("/")[0].strip())
    assert 0 < shown < total
    assert page.locator("#section-reset").is_visible()
    page.click("#section-reset")
    assert int(page.locator("#section-count").inner_text()) == total
    page.fill("#q", "文化發展基金收支保管及運用辦法")
    assert page.locator("#section-count").inner_text() == f"1 / {total}"
    assert "文化發展基金" in page.locator("#section-list a:visible").first.inner_text()


def test_inlaw_filter_and_empty_state(page):
    go(page, "預算法")
    total = page.locator("#full-text .law-article").count()
    page.fill("#q", "預備金")
    shown = page.locator("#full-text .law-article:visible").count()
    assert 0 < shown < total
    assert page.locator("#full-text mark").count() > 0

    page.fill("#q", "絕對不會出現的測試字詞xyz")
    assert page.locator("#full-text-empty").is_visible()
    page.click("#full-text-reset")
    assert page.locator("#full-text .law-article:visible").count() == total


def test_article_outgoing_and_incoming_filter(page):
    go(page, "預算法第62條")
    assert page.locator(".outgoing-box").is_visible()
    go(page, "預算法第34條")
    if page.locator(".cite-filter").count() > 0:
        all_cards = page.locator(".cite-card:visible").count()
        page.click(".cite-filter [data-cite-scope='ext']")
        ext_cards = page.locator(".cite-card:visible").count()
        assert 0 < ext_cards < all_cards


def test_search_facet_filter_chips(page):
    go(page, "流用 預備金")
    assert page.locator(".facet-bar [data-facet]").count() > 1
    first_law_chip = page.locator(".facet-bar [data-facet]:not([data-facet=''])").first
    target_code = first_law_chip.get_attribute("data-facet")
    expected_count = int(re.search(r"\((\d+)\)", first_law_chip.inner_text()).group(1))
    first_law_chip.click()
    assert page.locator("#search-hits .card").count() == expected_count
    assert all(
        c == target_code
        for c in page.evaluate("[...document.querySelectorAll('#search-hits .card')].map(el => el.dataset.lawCode)")
    )


def test_saved_drawer_and_preferences_popover(page):
    page.click("#prefs-btn")
    assert page.locator("#prefs-menu").is_visible()
    page.click("[data-theme-opt='dark']")
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"
    assert page.evaluate("JSON.parse(localStorage.getItem('theme'))") == "dark"
    page.click("#prefs-btn")

    go(page, "預算法")
    page.locator(".side [data-fav]").click()
    assert page.locator("#fav-badge").inner_text() == "1"
    page.click("#drawer-btn")
    assert page.locator("#saved-drawer").is_visible()
    assert "預算法" in page.locator("#drawer-body").inner_text()
