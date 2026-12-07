"""抽取各會計制度「交易事項分錄釋例」→ web/entries.json（每筆 = 一個項次的原始版面文字）。

用法: python3 src/build_entries.py "<會計制度(全) 資料夾>"
ponytail: 不拆借/貸欄位，保留 pdftotext -layout 原文；各制度表格版面差異大，拆欄位要逐格式寫規則。
"""
import json, re, subprocess, sys, tempfile, unicodedata
from pathlib import Path

HEAD = re.compile(r'分\s*錄\s*[釋舉]\s*例\s*$')   # 標題列以「釋例」結尾（目錄列後面有 …… 頁碼）
# 行首編號：1、（一）、(1)、一、 ；ponytail: 不還原階層，每個編號一筆
DR = r'[(（]借[)）]|借\s*[:：]|(?<!\S)借\s+(?=\S)'
CR = DR.replace('借', '貸')
# 每頁重複的表頭（「交易事項 會計分錄 記帳憑證」「會計科目 預算科目」…）；單獨的「科目」常是科目名稱斷行，保留
HDR = re.compile(r'^(交易事項|會計事項|會計分錄|預算分錄|分錄|記帳憑證|憑證|備註|會計科目|預算科目|項次|例次|編號|說明|借方|貸方|摘要|會計|預算|事項|科目)+$')
is_hdr = lambda l: bool(f := re.sub(r'\s', '', l)) and f != '科目' and HDR.match(f) is not None
ITEM = re.compile(r'^\s{0,14}(\d{1,3}(?=\s|[.、])|[（(]\s*[\d一二三四五六七八九十]+\s*[）)]|[一二三四五六七八九十]+(?:、|\s(?=\S)))')
END = re.compile(r'^\s*附\s*錄\s*([一二三四五六七八九十\d]+)\s*([、､：:].*)?$|^\s*(柒|捌|玖|拾)、')


# 掃描檔：只 OCR 分錄釋例那幾頁（PDF 頁碼），結果快取在 data/ocr/，重建時不必再跑
OCR_PAGES = {'作02-2 實施平均地權基金會計制度-1120104': (134, 149)}
OCR_DIR = Path(__file__).resolve().parent.parent / 'data/ocr'


def ocr_layout(pdf: Path, page: int) -> str:
    """tesseract TSV → 依 x 座標排回 pdftotext -layout 式的等寬版面（一個中文字一格）。"""
    png = Path(tempfile.mkdtemp()) / 'p'
    subprocess.run(['pdftoppm', '-r', '250', '-gray', '-png', '-singlefile', '-f', str(page), '-l', str(page), str(pdf), str(png)], check=True)
    tsv = subprocess.run(['tesseract', f'{png}.png', '-', '-l', 'chi_tra', '--psm', '6', 'tsv'],
                         capture_output=True, text=True).stdout.splitlines()[1:]
    words = [(int(c[6]), (c[2], c[3], c[4]), c[11].replace('|', '').strip())
             for c in (r.split('\t') for r in tsv) if len(c) == 12 and c[11].strip()]
    words = [w for w in words if w[2]]
    widths = sorted(int(c[8]) / len(c[11].strip()) for c in (r.split('\t') for r in tsv)
                    if len(c) == 12 and len(c[11].strip()) >= 2)
    cw = widths[len(widths) // 2] if widths else 40    # 每字寬（像素）取中位數
    lines = {}
    for x, key, t in words:
        lines.setdefault(key, []).append((x, t))
    out = []
    for key in sorted(lines, key=lambda k: tuple(map(int, k))):
        row = ''
        for x, t in sorted(lines[key]):
            col = round(x / cw)
            if col < 5 and not t.isdigit():   # 左側裝訂邊的印章、直書雜訊
                continue
            row += ' ' * max(0, col - len(row)) + t
        out.append(row)
    txt = '\n'.join(out)
    txt = re.sub(r'(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])', '', txt)   # 單字間的單一空白
    for a, b in OCR_FIX:
        txt = re.sub(a, b, txt)
    return txt


# 本批掃描檔常見誤認；表格框線常被認成「、|
OCR_FIX = [(r'(?m)^(\s*\d{1,2})[「|]', r'\1 '), (r'(?m)^.*第\s*\d+\s*頁\s*,\s*共.*$', ''), (r'[發貧貨](?=\s*:)', '貸'), (r'傳[栗飄村標]', '傳票'), (r'[腊瞻]餘', '賸餘'), (r'[「|](?=\s*[借貸])', ' ')]


def text_of(p: Path) -> str:
    if p.stem in OCR_PAGES:
        cache = OCR_DIR / (p.stem + '.txt')
        if not cache.exists():
            a, b = OCR_PAGES[p.stem]
            OCR_DIR.mkdir(parents=True, exist_ok=True)
            cache.write_text('\f'.join(ocr_layout(p, n) for n in range(a, b + 1)), encoding='utf-8')
        return cache.read_text(encoding='utf-8')
    if p.suffix != '.pdf':  # Word 表格轉純文字會一格一行，先轉 PDF 保留版面
        out = Path(tempfile.mkdtemp())
        subprocess.run(['soffice', '--headless', '--convert-to', 'pdf', '--outdir', str(out), str(p)], capture_output=True)
        p = out / (p.stem + '.pdf')
    return subprocess.run(['pdftotext', '-layout', str(p), '-'], capture_output=True, text=True).stdout


def extract(txt: str):
    lines = unicodedata.normalize('NFKC', txt).replace('\f', '\n').splitlines()  # PDF 常用 CJK 相容字
    # 標題是短行；排除本文「…格式、會計科目及交易事項分錄釋例，如為…」之類提及
    heads = [i for i, l in enumerate(lines) if HEAD.search(l) and len(l.strip()) <= 40
             and not re.search(r'[,，。]|如附錄|相關分錄', l)]
    # 無標題者（如藥害救濟）以表前說明「為應不同觀點…」為起點，排在真標題之後
    heads += [i for i, l in enumerate(lines) if l.strip().startswith('為應不同觀點')]
    if not heads:
        return []
    segs = []
    for h in heads:
        seg = []
        lab = re.findall(r'附\s*錄\s*([一二三四五六七八九十\d]+)', ' '.join(lines[max(0, h - 2):h + 1]))
        for l in lines[h + 1:]:
            m = END.match(l)
            if m and not (lab and m[1] == lab[-1]):   # 同一附錄的頁首重複標題不算結束
                break
            seg.append(l)
        segs.append(seg)

    def table_hdr(seg):  # 表頭有「分錄」＋「交易／會計事項」（目錄列會帶「釋例」字樣，排除）
        hdr = re.sub(r'\s', '', ''.join(seg[:8]))
        return '分錄' in hdr and not re.search(r'[釋舉]例', hdr) and re.search(r'[交會]計?易?事項', hdr) is not None

    ndr = lambda seg: sum(bool(re.search(DR, l)) for l in seg)
    # 先取第一個有「借」的段（頁首重複的標題留在段內）；沒有再取有表頭的段
    best = next((g for g in segs if ndr(g) >= 3), None) or next((g for g in segs if len(g) > 20 and table_hdr(g)), [])
    # 故宮、債務基金等以縮排表借貸、不寫「借」字
    nodr = bool(best) and table_hdr(best) and ndr(best) <= 3
    items, cur, ctx = [], None, {}
    for l in best:
        if re.fullmatch(r'\s*\d{1,4}\s*', l) or is_hdr(l):   # 頁碼、頁首表頭
            continue
        m = ITEM.match(l)
        if m:
            no = re.sub(r'\s', '', m[1])
            lv = 0 if no.endswith('、') else 1 if no[0] in '(（' and not no[1].isdigit() else 2 if no[0].isdigit() else 3
            # 上層標題：同層以下清掉，留下較高層的描述（如「（二）購入金融資產作長期投資」）
            ctx = {k: v for k, v in ctx.items() if k < lv}
            cur = {'no': no, 'lines': [l], 'ctx': ' > '.join(ctx[k] for k in sorted(ctx))}
            ctx[lv] = re.split(r'\s{2,}|借', l.strip()[len(m[1].strip()):].strip())[0][:30]
            items.append(cur)
        elif cur:
            cur['lines'].append(l)
    # 無「借」字的表格：用整段的欄間空白切欄；第一欄若只是項次（很窄）就併入交易事項
    # 只看表格開頭 60 行（故宮表後接收支保管辦法全文）。至少要切出 交易事項｜分錄｜其他 三欄才採用：
    # 債務基金的交易事項與分錄欄間沒有空白，只找得到一條欄界，硬切會把科目切進說明
    cuts = gutters([l for l in best[:60] if l.strip() and (not ITEM.match(l) or len(l.strip()) > 6)], ratio=.8) if nodr else None
    if cuts and cuts[0] <= 8:
        cuts = cuts[1:]
    if cuts and len(cuts) < 2:
        cuts = None
    out = []
    for it in items:
        body = '\n'.join(it['lines']).rstrip()
        body = re.sub(r'\n(\s*\n)+', '\n', body)
        # 只留有分錄內容者（國軍用科目代號欄、故宮以縮排表借貸，都沒有「借」字）
        if (nodr and '\n' in body) or re.search(DR + r'|轉帳|傳票|分錄', body):
            out.append({'no': it['no'], 'ctx': it['ctx'], 'text': body, **(split_cols(body, it['no'], cuts) or {})})
    return out


def gutters(lines, min_gap=2, ratio=.9):
    """各行都空白的欄位（≥min_gap 格）→ 欄起點；給不寫「借」字的表格用。"""
    lines = [l for l in lines if l.strip()]
    w = max(map(len, lines), default=0)
    blank = [sum(len(l) <= i or l[i] == ' ' for l in lines) >= ratio * len(lines) for i in range(w)]
    starts, run = [], 0
    for i, b in enumerate(blank):
        if b:
            run += 1
        else:
            if run >= min_gap and i > run:
                starts.append(i)
            run = 0
    return starts


def sides(col: str):
    """會計分錄欄 → (借方科目, 貸方科目)；續行歸前一側。"""
    dr, cr, cur = [], [], None
    for l in col.split('\n'):
        t = l.strip()
        if m := re.match(r'(' + DR + r')\s*', t):
            cur, t = dr, t[m.end():]
        elif m := re.match(r'(' + CR + r')\s*', t):
            cur, t = cr, t[m.end():]
        if cur is not None and (t := re.split(r'\s{2,}', t)[0].strip()):   # 右側備註不要
            cur.append(t)
    return dr, cr


def split_cols(text: str, no: str, cuts=None):
    """依「借」出現的欄位位置（或表格欄間空白 cuts），把版面文字切成 交易事項 + 一或多個分錄欄。
    ponytail: 以字元索引對齊（pdftotext -layout 一字一格），對不齊的少數制度會退回原文。"""
    lines = text.split('\n')
    pos = sorted({m.start() for l in lines for m in re.finditer(DR, l)})
    if pos:
        starts = [pos[0]] + [b for a, b in zip(pos, pos[1:]) if b - a > 8]   # 相距 >8 格才算新欄
        vch = sorted({m.start(1) for l in lines for m in re.finditer(r'\s{2,}(\S{0,4}傳票)', l)})
        if vch and vch[0] > starts[-1] + 6 and vch[-1] - vch[0] <= 6:   # 傳票欄在最後一個分錄欄右側且對齊
            starts.append(vch[0])
        cut = [max(0, c - 1) for c in starts]
    elif cuts:
        cut = list(cuts)
    else:
        return None
    cut += [None]
    desc = ''.join(l[:cut[0]].strip() for l in lines)
    desc = desc[len(no):].strip() if desc.startswith(no) else desc
    desc = desc.lstrip('.、． ')
    if pos and not desc:   # 「1.一般保險費開單:」在借行上方且與分錄欄同縮排
        first = next(i for i, l in enumerate(lines) if re.search(DR, l))
        desc = ''.join(l.strip() for l in lines[:first])
        desc = desc[len(no):].strip() if desc.startswith(no) else desc
        lines = lines[first:]
    cols = []
    for a, b in zip(cut, cut[1:]):
        seg = [l[a:b].rstrip() if len(l) > a else '' for l in lines]
        while seg and not seg[0].strip(): seg.pop(0)       # 欄內空行保留，讓傳票對齊所屬的借行
        while seg and not seg[-1].strip(): seg.pop()
        ind = min((len(x) - len(x.lstrip()) for x in seg if x.strip()), default=0)
        cols.append('\n'.join(x[ind:] for x in seg))
    out = {'desc': desc, 'cols': cols}
    if pos:
        dr, cr = sides(cols[0])
        out.update(dr=dr, cr=cr)
    return out


def doc_date(stem: str) -> str:
    """檔名尾的核定日期 -1091229 → 109.12.29；提主計會議版無核定日期。"""
    if m := re.search(r'-(\d{3})(\d{2})(\d{2})$', stem):
        return '.'.join(m.groups())
    return '提主計會議版' if '提主計會議' in stem else ''


def main(root):
    rows = []
    for p in sorted(Path(root).rglob('*')):
        if p.suffix.lower() not in ('.pdf', '.doc', '.docx'):
            continue
        name = re.sub(r'-\d{7}$|(-核定)?[-，]提主計會議$', '', p.stem if not p.stem[:2].isdigit() else p.parent.name)  # 分冊檔用資料夾名
        date = doc_date(p.stem if not p.stem[:2].isdigit() else p.parent.name)
        its = extract(text_of(p))
        print(f'{len(its):4d}  {p.name}', file=sys.stderr)
        rows += [{'src': name, 'date': date, **it, **({'ocr': 1} if p.stem in OCR_PAGES else {})} for it in its]
    Path(__file__).resolve().parent.parent.joinpath('web/entries.json').write_text(
        json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    print(len(rows), 'entries', file=sys.stderr)


if __name__ == '__main__':
    assert is_hdr('  交易事項   會計分錄   記帳憑證') and is_hdr('會 計 科 目  預 算 科 目') and not is_hdr('   科目') and not is_hdr('不作分錄')
    r = split_cols('1  投資時   借:應收股利        分錄轉帳傳票\n           貸:投資收益\n         借:銀行存款        收入傳票\n           貸:應收股利', '1')
    assert r['cols'][1].split() == ['分錄轉帳傳票', '收入傳票'] and r['cols'][1].count('\n') == 2 and r['dr'] == ['應收股利', '銀行存款'], r
    assert sides('借:銀行存款\n  應收利息\n 貸:利息收入      備註') == (['銀行存款', '應收利息'], ['利息收入'])
    assert not re.search(DR, '借保人因解散') and re.search(DR, '(借)應收保費') and re.search(DR, '貸    應收帳款'.replace('貸', '借'))
    assert gutters(['1.  現銷    銀行存款', '          製成品']) == [4, 10]
    assert doc_date('特03-1 新住民發展基金會計制度-1091229') == '109.12.29' and doc_date('作03-1 x，提主計會議') == '提主計會議版'
    r = split_cols('  3 收到利息收入        借：銀行存款      借：銀行存款\n                   貸：應收利息      貸：應收利息', '3')
    assert r['desc'] == '收到利息收入' and len(r['cols']) == 2 and r['cols'][0].startswith('借：銀行存款'), r
    assert ITEM.match('  3 收到利息收入  借：銀行存款') and ITEM.match(' （1）   收到') and ITEM.match('一 收到總預算') and not ITEM.match('一般') and not ITEM.match('   95')
    main(sys.argv[1])
