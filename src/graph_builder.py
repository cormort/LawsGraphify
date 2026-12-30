"""Knowledge Graph Builder for Laws Graphify

This script loads all target laws from data/laws_json, runs the citation resolver
on every article to identify references (edges), and compiles them into a single
knowledge graph JSON file (nodes & edges).
"""

from collections import defaultdict
import hashlib
import json
import os
import re
from datetime import date

import yaml
from citation_resolver import extract_short_names, parse_citations, load_aliases, normalize_text, register_alias

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


KIND_ORDER = ["憲法與法律", "命令", "特種基金", "行政規則", "廢止"]
# Funds governed by a law rather than a 收支保管及運用辦法
FUND_LAWS = {"軍事教育條例", "國防醫學大學軍事教育基金管理及監督辦法", "國立大學校院校務基金設置條例",
             "國立大學校院校務基金管理及監督辦法", "國民年金法", "國民年金保險基金管理運用及監督辦法",
             "國立高級中等學校校務基金設置條例", "教育部所屬機構作業基金設置條例",
             "警察消防海巡移民空勤人員及協勤民力安全基金設置管理條例", "警察消防海巡移民空勤人員及協勤民力安全基金設置管理辦法"}


def law_kind(name, source):
    """Rough 法律 / 命令 / 行政規則 split for the home page grouping."""
    if source == "dgbas":
        return "行政規則"
    if name.endswith("收支保管及運用辦法") or name in FUND_LAWS:
        return "特種基金"
    if name.endswith(("憲法", "條例", "通則")) or (name.endswith("法") and not name.endswith("辦法")):
        return "憲法與法律"
    return "命令"


def write_law_files(graph, out_dir):
    """One file per law plus index.json with each file's hash, so the phone app
    downloads only the laws that changed. A law's file holds its articles and the
    citations they make."""
    os.makedirs(out_dir, exist_ok=True)
    law_of = {n["id"]: n["law_code"] for n in graph["nodes"]}
    nodes_by_law = defaultdict(list)
    for n in graph["nodes"]:
        nodes_by_law[n["law_code"]].append(n)
    edges_by_law = defaultdict(list)
    for e in graph["edges"]:
        edges_by_law[law_of[e["source"]]].append(e)

    laws = []
    for law in graph["laws"]:
        code = law["code"]
        body = json.dumps({
            "nodes": nodes_by_law[code],
            "edges": edges_by_law[code],
        }, ensure_ascii=False, separators=(",", ":"))
        with open(os.path.join(out_dir, f"{code}.json"), "w", encoding="utf-8") as f:
            f.write(body)
        laws.append({**law, "hash": hashlib.sha1(body.encode()).hexdigest()[:12]})
    keep = {f"{law['code']}.json" for law in laws} | {"index.json", "bundles"}
    for name in os.listdir(out_dir):
        if name not in keep:
            os.remove(os.path.join(out_dir, name))
    index = {k: v for k, v in graph.items() if k not in ("nodes", "edges")}
    with open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as f:
        json.dump({**index, "laws": laws}, f, ensure_ascii=False, indent=1)
    write_law_bundles(out_dir)


BUNDLE_GROUP = 24   # 首次載入：每 24 部法規一個 bundle，8–12 個請求取代 260 個


def write_law_bundles(out_dir):
    """把手機第一次要下載的法規打包成少數幾個檔；之後仍以單一法規檔增量更新。"""
    index_path = os.path.join(out_dir, "index.json")
    if not os.path.exists(index_path):
        return
    with open(index_path, encoding="utf-8") as f:
        index = json.load(f)
    codes = [law["code"] for law in index.get("laws", [])]
    bundle_dir = os.path.join(out_dir, "bundles")
    os.makedirs(bundle_dir, exist_ok=True)
    bundles = []
    for n, start in enumerate(range(0, len(codes), BUNDLE_GROUP)):
        chunk = codes[start:start + BUNDLE_GROUP]
        payload = {}
        for code in chunk:
            with open(os.path.join(out_dir, f"{code}.json"), encoding="utf-8") as f:
                payload[code] = json.load(f)
        name = f"{n}.json"
        with open(os.path.join(bundle_dir, name), "w", encoding="utf-8") as f:
            json.dump({"codes": chunk, "laws": payload}, f, ensure_ascii=False, separators=(",", ":"))
        bundles.append({"file": name, "codes": chunk})
    with open(os.path.join(bundle_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"groups": len(bundles), "bundles": bundles}, f, ensure_ascii=False, separators=(",", ":"))
    keep = {"manifest.json"} | {b["file"] for b in bundles}
    for name in os.listdir(bundle_dir):
        if name not in keep:
            os.remove(os.path.join(bundle_dir, name))


DGBAS_PAGE = "https://law.dgbas.gov.tw/LawContent.aspx?id="


def dgbas_index():
    """Normalized name -> DGBAS id (written by fetch_laws.py), or {} if not crawled."""
    path = os.path.join(BASE_DIR, "data", "dgbas_index.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_alias_config():
    with open(os.path.join(BASE_DIR, "config", "law_aliases.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def configured_links(cfg=None):
    """Code -> URL from law_aliases.yaml's links: laws published elsewhere (行政院,
    人事總處, 立法院) that are linked rather than fetched."""
    return (cfg if cfg is not None else load_alias_config()).get("links") or {}


def categories(laws, links, cfg=None):
    """Tab -> group -> codes from law_aliases.yaml, for the home page tabs. A law
    the config leaves out (funds and abolished ones aside) goes to 其他／未分類."""
    raw_cats = (cfg if cfg is not None else load_alias_config()).get("categories") or {}
    abolished = {law["code"] for law in laws if law["kind"] == "廢止"}
    cats = {tab: {grp: [c for c in codes if c not in abolished] for grp, codes in groups.items()} for tab, groups in raw_cats.items()}
    listed = {code for groups in cats.values() for codes in groups.values() for code in codes}
    shown = [law["code"] for law in laws if law["kind"] not in ("特種基金", "廢止")] + [l["code"] for l in links]
    unlisted = [code for code in shown if code not in listed]
    if unlisted:
        print(f" ! 沒有分類，放「其他／未分類」（請補進 law_aliases.yaml 的 categories）：{', '.join(unlisted)}")
        cats.setdefault("其他", {})["未分類"] = unlisted
    return cats


def attachment_only(name_to_code, laws, dgbas, cfg=None):
    """Targets with no article text the query page links to the original of
    instead: DGBAS rules published only as attachments, and configured links."""
    have = {law["code"] for law in laws}
    links, elsewhere = {}, configured_links(cfg)
    for name, code in name_to_code.items():
        url = elsewhere.get(code) or (DGBAS_PAGE + dgbas[name] if name in dgbas else None)
        if code not in have and url:
            links.setdefault(code, {"code": code, "name": name, "url": url})
    return sorted(links.values(), key=lambda link: link["name"])


def load_meta():
    path = os.path.join(BASE_DIR, "data", "meta.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return {"moj_updated": json.load(f).get("moj_updated", "")}


def original_offsets(text):
    """Maps each normalized-text index to its index in the original text.

    normalize_text works character by character for statute text (full-width
    -> half-width), so offsets map 1:1 or 1:n. Returns None if that ever fails,
    and the caller then drops the spans rather than linking the wrong words.
    """
    norm = normalize_text(text)
    if norm == text:
        return list(range(len(text) + 1))
    starts = []
    for i, char in enumerate(text):
        starts.extend([i] * len(normalize_text(char)))
    if len(starts) != len(norm):
        return None
    return starts + [len(text)]


def fund_gazette():
    """Law name -> the 行政院公報 items fetch_gazette.py found for it, or {} if not fetched."""
    path = os.path.join(BASE_DIR, "data", "fund_gazette.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def with_gazette(history, items):
    """Each 沿革 entry gets its gazette 令 (matched by 文號, else by date): the
    link and, where the gazette carries one, the 修正總說明."""
    entries = []
    for entry in history:
        flat = re.sub(r"\s", "", entry["text"]).upper()
        item = (next((i for i in items if i["number"] and i["number"].upper() in flat), None)
                or next((i for i in items if i["date"] == entry["date"]), None))
        entry = dict(entry)
        if item:
            entry["gazette"] = item["url"]
            if item["summary"]:
                entry["summary"] = item["summary"]
        entries.append(entry)
    return entries


def build_graph():
    # 1. Load aliases and map law names to codes
    name_to_code = load_aliases()
    alias_cfg = load_alias_config()

    laws_dir = os.path.join(BASE_DIR, "data", "laws_json")
    if not os.path.exists(laws_dir):
        print(f"Directory {laws_dir} does not exist. Please run the download script first.")
        return

    # Files name their code; register each real name (this year's 編製辦法 is
    # configured as "中華民國○年度…") so citations of it resolve
    law_files = {}
    for filename in sorted(os.listdir(laws_dir)):
        if filename.endswith(".json"):
            with open(os.path.join(laws_dir, filename), encoding="utf-8") as f:
                law_data = json.load(f)
            law_files[filename] = law_data
            if law_data.get("code"):
                register_alias(law_data["name"], law_data["code"])

    nodes = []
    edges = []
    laws = []
    dgbas = dgbas_index()
    gazette = fund_gazette()

    print("Building Knowledge Graph from extracted laws...")

    # Iterate through all populated law files
    for filename, law_data in law_files.items():
        try:

            law_name = law_data.get("name", "")
            law_code = law_data.get("code") or name_to_code.get(normalize_text(law_name))

            if not law_code:
                # Fall back to the name itself so unmapped laws never collide
                law_code = law_name
                print(f" Warning: Law '{law_name}' code not found in aliases. Defaulting to '{law_code}'")

            print(f" -> Processing {law_name} ({law_code}) with {len(law_data.get('content', []))} articles...")

            # Real article order, so 前條/次條 can land on 之N sub-articles
            article_order = [(art.get("num", 0), art.get("sub_num"))
                             for art in law_data.get("content", []) if art.get("num")]
            # "(以下簡稱處理辦法)" defined in one article applies to the whole document
            short_names = {}
            for art in law_data.get("content", []):
                short_names.update(extract_short_names(art.get("article", "")))

            law = {
                "code": law_code,
                "name": law_name,
                "kind": "廢止" if law_data.get("abolished") else law_kind(law_name, law_data.get("source")),
                "count": len(article_order),
            }
            for key in ("published", "amended", "abolished", "history"):
                if law_data.get(key):
                    law[key] = law_data[key]
            if law.get("history") and law_name in gazette:
                law["history"] = with_gazette(law["history"], gazette[law_name])
            # The original page, where the attachments an article names can be downloaded
            if law_data.get("source") == "dgbas" and normalize_text(law_name) in dgbas:
                law["url"] = DGBAS_PAGE + dgbas[normalize_text(law_name)]
            laws.append(law)
            chapter = None
            for art in law_data.get("content", []):
                main_no = art.get("num", 0)
                sub_no = art.get("sub_num")
                zh_no = art.get("zh", "")
                text = art.get("article", "")

                # num 0 = chapter heading ("第 一 章 總則"), not an article;
                # it is attached to the next article for the table of contents
                if not main_no:
                    chapter = re.sub(r"\s+", " ", text).strip() or chapter
                    continue

                # Format current node ID
                node_id = f"{law_code}-{main_no:04d}"
                if sub_no is not None:
                    node_id += f"-{sub_no:03d}"

                # Add node
                nodes.append({
                    "id": node_id,
                    "law_name": law_name,
                    "law_code": law_code,
                    "article_zh": zh_no,
                    "article_num": main_no,
                    "article_sub_num": sub_no,
                    "text": text,
                    **({"chapter": chapter} if chapter else {}),
                })
                chapter = None

                # Parse citations to generate edges
                # E.g. "62" or "62-1" as current coordinates
                curr_coord = f"{main_no}"
                if sub_no is not None:
                    curr_coord += f"-{sub_no}"

                parsed_edges = parse_citations(text, current_law_code=law_code, current_article_no=curr_coord,
                                               article_order=article_order,
                                               local_aliases=short_names)
                if not parsed_edges:
                    continue
                # An article citing the same target twice is still one edge;
                # every place it is cited is kept in "spans" (original text)
                offsets = original_offsets(text)
                merged = {}
                for edge in parsed_edges:
                    start, end = edge.pop("span")
                    key = (edge["target"], edge["sub_ref"], edge["kind"])
                    if key not in merged:
                        merged[key] = {**edge, "spans": []}
                        edges.append(merged[key])
                    if offsets:
                        span = [offsets[start], offsets[end - 1] + 1]
                        if span not in merged[key]["spans"]:
                            merged[key]["spans"].append(span)

        except Exception as e:
            print(f" Error processing file {filename}: {e}")

    # Output consolidated graph
    links = attachment_only(name_to_code, laws, dgbas, alias_cfg)
    graph_data = {
        "nodes": nodes,
        "edges": edges,
        # name -> code, so the query page understands 憲法 / 政府採購法 etc.
        "aliases": name_to_code,
        "laws": sorted(laws, key=lambda law: (KIND_ORDER.index(law["kind"]), law["name"])),
        "links": links,
        "categories": categories(laws, links, alias_cfg),
        "built": date.today().isoformat(),
        # MOJ open data's own date, written by fetch_laws.py
        **load_meta(),
    }

    # web/ copy is what the dashboard fetches (compact JSON for fast download)
    data_graph_path = os.path.join(BASE_DIR, "data", "laws_graph.json")
    web_graph_path = os.path.join(BASE_DIR, "web", "laws_graph.json")
    with open(data_graph_path, "w", encoding="utf-8") as out_f:
        json.dump(graph_data, out_f, ensure_ascii=False, indent=2)
    with open(web_graph_path, "w", encoding="utf-8") as out_f:
        json.dump(graph_data, out_f, ensure_ascii=False, separators=(",", ":"))
    output_graph_path = web_graph_path

    write_law_files(graph_data, os.path.join(BASE_DIR, "web", "laws"))

    print(f"\nGraph compiled successfully!")
    print(f" - Total Nodes (Articles): {len(nodes)}")
    print(f" - Total Edges (Citations): {len(edges)}")
    print(f" - Saved to {output_graph_path}")


if __name__ == "__main__":
    # Ensure correct search path for imports if needed
    import sys
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    build_graph()