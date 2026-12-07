"""稽核 entries.json：逐制度對照原檔分錄釋例段，列出可能的抽取問題。

用法: python3 src/audit_entries.py "<會計制度(全) 資料夾>" > audit.md
只讀不寫 entries.json。檢查：
  漏行   段落內有內容的行沒出現在任何一筆（被濾掉的項次、第一個項次前的內容）
  未拆欄 沒有 cols
  缺貸方 有借方科目卻沒有貸方（或反之），常是拆欄切錯或項次切太細
  過長   單筆超過 40 行，可能多筆併成一筆
另全庫不變式（必須為 0）：拆欄後字元與原文相同、借貸科目皆出自原文
"""
import json, re, sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build_entries as b

flat = lambda s: re.sub(r'\s', '', s)


def _in_cols(s, cs):
    """s 是否完整出現在任一欄（允許跨行折行時中間夾入他欄文字，每段至少 2 字或為末段）。"""
    for c in cs:
        i, pos = 0, 0
        while i < len(s):
            k = len(s)
            while k > i and s[i:k] not in c[pos:]:
                k -= 1
            if k == i or (k - i < 2 and k < len(s)):
                break
            pos = c.index(s[i:k], pos) + (k - i)
            i = k
        if i == len(s):
            return True
    return False


def invariants(rows):
    """拆欄不得增刪字（項次標記除外）；dr/cr 科目必須是原文子字串。回傳違反的 (src, no)。"""
    from collections import Counter
    bad = []
    ov = lambda r: any(r['src'].startswith(o['src']) and r['no'] == o.get('newno', o['no']) and flat(r['text']).startswith(o['key']) for o in b.OVERRIDES)
    for r in rows:
        t = flat(r['text'])
        if ov(r):   # 人工對圖校正，本來就與原文抽字不同
            continue
        if 'cols' in r:
            a, c = Counter(t), Counter(flat(r['desc'] + ''.join(r['cols'])))
            mk = Counter(flat(r['no']) * 2 + '.、．') + Counter({ch: 9 for ch in '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳'})
            mk += Counter({ch: 99 for ch in '收入支出轉帳分錄說明傳票現借付款憑單()（）或會計預算科目12'}) if '傳' in r['text'] and '票' in r['text'] or '憑單' in r['text'] or r['src'] in b.VOUCOL or '預算科目' in r['text'] else Counter()   # 說明欄去掉的憑證字樣（只容許單向少字）
            mk += Counter({ch: 99 for w in ('例次', '項次', '分類', '交易事項', '會計事項', '支出類', '收入類', '其他類', '固定資產類', '長期投資、固定資產及無形資產類', '固定資產部分', '無形資產部分', '固定資產部份', '無形資產部份', '使用') if all(x in t for x in w) for ch in w})   # clean_desc 去掉的表頭字（直書時不相鄰）
            mk += Counter('組織與' * 3) if r['src'].startswith('營04-1') else Counter()   # 頁緣直書章名殘字
            mk += Counter(flat(m[0])) if (m := re.search(b.NOTEW, r['text'], re.S)) else Counter()   # clean_desc 去掉的表末註記
            if +(+(a - c) - mk) or +(+(c - a) - Counter(flat(r['no']) + '.、．')):
                bad.append((r['src'], r['no'], '字元不符'))
        for x in (r.get('dr') or []) + (r.get('cr') or []):
            cs = [flat(re.sub(r'\S*傳票|\s簿(?=\s|$)', '', c, flags=re.M)) for c in r.get('cols', [])]
            # 兩欄科目交錯時折行只在欄內連續；右欄字插在折行之間時（「…[利息收入」「帳」「]」）逐段比
            if flat(x) not in t and not any(flat(x) in c for c in cs) and not _in_cols(flat(x), cs):
                bad.append((r['src'], r['no'], f'科目不在原文：{x}'))
    return bad


def main(root):
    rows = json.load(open(Path(__file__).parent.parent / 'web/entries.json'))
    inv = invariants(rows)
    print(f'# 不變式違反：{len(inv)}', *inv[:50], sep='\n', file=sys.stderr)
    by = defaultdict(list)
    for r in rows:
        by[r['src']].append(r)
    print('# 分錄釋例稽核\n')
    total = defaultdict(int)
    for p in sorted(Path(root).rglob('*')):
        if p.suffix.lower() not in ('.pdf', '.doc', '.docx'):
            continue
        stem = p.stem if not p.stem[:2].isdigit() else p.parent.name
        name = re.sub(r'-\d{7}$|(-核定)?[-，]提主計會議$', '', stem)
        seg = []
        if p.stem not in b.TABLE_FILES | b.INDENT_FILES | b.GRID_FILES | b.INLINE_FILES:   # 格線表／內嵌分錄非表格段落，不比漏行
            try:
                b.extract(b.text_of(p), seg)
            except Exception as e:   # 單檔轉檔／規則失敗不中斷整份稽核
                total['讀取失敗'] += 1
                msg = f'{type(e).__name__}: {e}'
                print(f'## {p.name}｜⚠ 讀取失敗，跳過\n\n`{msg[:500]}`\n')
                print(f'{p.name}｜讀取失敗：{msg[:200]}', file=sys.stderr)
                continue
        es = by.get(name, [])
        hay = flat(''.join(e['text'] + e['ctx'] for e in es))
        # 第一個項次前是表前說明（「為應不同觀點…」），不算漏行
        first = next((i for i, l in enumerate(seg) if b.ITEM.match(l)), len(seg))
        seg = seg[first:]
        seg = seg[:next((i for i, l in enumerate(seg) if b.STOP.match(l)), len(seg))]   # build 在此停止
        keep, skip = [], False   # 段內「附錄六附件」之後到下個項次是附件表格，build 也丟掉
        for l in seg:
            skip = (skip or bool(b.END.match(l) or b.FORM.match(l))) and not b.ITEM.match(l)
            if not skip:
                keep.append(l)
        seg = keep
        lost = [l.strip() for l in seg if l.strip() and not b.PAGE.fullmatch(l)
                and not b.is_hdr(l) and not b.SEC.match(l) and not b.HEAD.search(l)
                and not all(flat(x).lstrip('.、．') in hay for x in re.split(r'\s{2,}', b.ITEM.sub('', l)) if x.strip())]   # 上層標題存在 ctx（不含標號）；借行移給子項時同一行拆在兩筆，逐欄比
        issues = {
            '漏行': lost,
            '未拆欄': [e['no'] for e in es if 'cols' not in e],
            '缺貸方': [e['no'] for e in es if e.get('dr') and not e.get('cr')],
            '缺借方': [e['no'] for e in es if e.get('cr') and not e.get('dr')],
            '過長': [f"{e['no']}({e['text'].count(chr(10)) + 1}行)" for e in es if e['text'].count('\n') >= 40],
        }
        for k, v in issues.items():
            total[k] += len(v)
        if not es and not seg:
            if re.search(r'(?<!\S)[借貸]\s*[:：]', b.text_of(p)):
                print(f'## {p.name}｜0 筆｜⚠ 含借貸字樣但未抽到\n')
            continue
        bad = {k: v for k, v in issues.items() if v}
        print(f"## {p.name}｜{len(es)} 筆｜段落 {len(seg)} 行" + ('' if bad else '｜✓'))
        for k, v in bad.items():
            show = v[:8] if k == '漏行' else v[:20]
            print(f"- **{k}** {len(v)}：" + ('' if k == '漏行' else '、'.join(map(str, show))))
            if k == '漏行':
                for l in show:
                    print(f'  - `{l[:70]}`')
        print()
        print(f'{len(es):4d} {sum(map(len, issues.values())):4d}  {p.name}', file=sys.stderr)
    print('## 合計\n\n' + '\n'.join(f'- {k}：{v}' for k, v in total.items()))


if __name__ == '__main__':
    main(sys.argv[1])
