"""抽取各會計制度「交易事項分錄釋例」→ web/entries.json（每筆 = 一個項次的原始版面文字）。

用法: python3 src/build_entries.py "<會計制度(全) 資料夾>"
ponytail: 不拆借/貸欄位，保留 pdftotext -layout 原文；各制度表格版面差異大，拆欄位要逐格式寫規則。
"""
import hashlib, json, re, subprocess, sys, tempfile, unicodedata
from collections import Counter
from datetime import date
from pathlib import Path

HEAD = re.compile(r'分\s*錄\s*[釋舉]\s*例\s*$')   # 標題列以「釋例」結尾（目錄列後面有 …… 頁碼）
# 行首編號：1、（一）、(1)、一、 ；ponytail: 不還原階層，每個編號一筆
DR = r'[(（]借[)）]|借\s*(?:[:：]|\.\.)|(?<!\S)借\s+(?=\S)'
# 貸方前不可緊接中文字：原住民基金辦法的「應不予核貸:」曾被當成貸方行（借方不限，OCR 常把說明黏到「借:」前）
CR = r'[(（]貸[)）]|(?<![\u4e00-\u9fff])貸\s*(?:[:：]|\.\.)|(?<!\S)貸\s+(?=\S)'
# 每頁重複的表頭（「交易事項 會計分錄 記帳憑證」「會計科目 預算科目」…）；單獨的「科目」常是科目名稱斷行，保留
HDR = re.compile(r'^(總分類帳|明細分類帳|明細|分類帳|序時簿|登入帳簿|日記帳|記帳|預算科目及|交易事項|交易項目|帳務處理|借|貸|方|例|次|會計事項|會計項目|會計分錄|預算分錄|分錄|記帳憑證|憑證|備註|會計科目|預算科目|項次|例次|編號|說明|借方|貸方|摘要|會計|預算|事項|科目)+$')
is_hdr = lambda l: bool(f := re.sub(r'\s', '', l)) and f != '科目' and HDR.match(f) is not None
PAGE = re.compile(r'\s*[-–—]?\s*\d{1,4}\s*[-–—]?\s*')   # 頁碼「119」「–119–」
STOP = re.compile(r'^\s*\S*帳務處理流程實例\s*$')
FORM = re.compile(r'^\s*格式\s*\d+\s*$')
SEC = re.compile(r'^\s*([壹貳參参肆伍陸柒捌玖拾][、､].{0,30}?)\s*$')   # 壹、期初類；柒～拾也可能是同一附錄的小節（中華郵政附錄五）
ITEM = re.compile(r'^\s{0,14}(\d{1,3}(?=\s|[.、])|[（(]\s*(?:\d+-\d+[a-z]?|[\d一二三四五六七八九十]+)\s*[）)]|[一二三四五六七八九十]+(?:[、.．]|\s+(?=\S)))')   # 「二. 預(暫)付款項…」（特06-2）
END = re.compile(r'^\s*附\s*錄\s*([一二三四五六七八九十\d]+)\s*([、､：:].*|\s\S.*|附\s*件.*)?$|^\s*(柒|捌|玖|拾)、')


# 掃描檔：只 OCR 分錄釋例那幾頁（PDF 頁碼），結果快取在 data/ocr/，重建時不必再跑
OCR_PAGES = {'作02-2 實施平均地權基金會計制度-1120104': (134, 148)}   # 149 是備抵呆帳計算表，非分錄
OCR_DIR = Path(__file__).resolve().parent.parent / 'data/ocr'

# 例次垂直置中、列間無空行的格線表：文字版面切不出項次，改用 pdfplumber 依格線取儲存格
# （需 pdfplumber：uv run --with pdfplumber python3 src/build_entries.py …）
TABLE_FILES = {'作06-1 科技產業園區作業基金會計制度-提主計會議', '作06-1 產業園區開發管理基金會計制度-提主計會議',
               '作12-2 管制藥品製藥工廠作業基金會計制度-1070712',
               '作10-2 農田水利事業作業基金會計制度'}   # 例次置中於合併儲存格


def table_entries(path: Path) -> list:
    """格線表 → 項次列。表頭列「例次｜交易事項｜帳務處理｜…｜備註」；合併儲存格（None）是大類標題，作 ctx；
    無例次的列是跨頁續列，併回上一筆；表格欄數改變即段落結束。金額欄（XXX）不收。"""
    import pdfplumber
    nf = lambda s: nfkc(s or '').strip()
    out, ctx, col, ncol, started = [], '', None, 0, False
    with pdfplumber.open(path) as pdf:
        for pg in pdf.pages:
            if not started:
                t = nf(pg.extract_text())
                if not ('分錄釋例' in t and '例次' in t):
                    continue
                started = True
            tabs = pg.extract_tables()
            if not tabs or (col and len(tabs[0][0]) != ncol):
                break
            for raw in tabs[0]:
                row = [nf(c) for c in raw]
                if row[0] == '例次':
                    ncol = len(row)
                    col = {k: i for i, h in enumerate(row) for k in ('交易事項', '帳務處理', '會計分錄', '備註') if k in h.replace('\n', '')}
                    col['ent'] = col.get('帳務處理', col.get('會計分錄'))
                    continue
                if col is None or not any(row):
                    continue
                no, desc, ent = row[0].replace('\n', ''), row[col['交易事項']].replace('\n', ''), row[col['ent']]
                rem = row[col['備註']].replace('\n', '') if '備註' in col else ''
                if raw[col['ent']] is None or (no and not ent):   # 一、國庫與基金間之撥充與解繳事項
                    ctx = desc or ctx   # 「十二」被拆成數列，空列不覆蓋
                    continue
                if not no and out:                                   # 跨頁續列
                    o = out[-1]
                    o['desc'] += desc; o['_ent'] += '\n' + ent if ent else ''; o['_rem'] += rem
                    continue
                out.append({'no': no, 'ctx': ctx, 'desc': desc, '_ent': ent, '_rem': rem})
    for o in out:   # 借行頂格、貸行縮 2、續行再縮 2，與文字版面那邊的呈現一致
        ls, side = [], None
        for l in o.pop('_ent').split('\n'):
            l = re.sub(r'^貨(?=\s*[:：])', '貸', l)   # 原檔錯字「貨:應付保管款」（作06-1 未兌現支票）
            if re.match(DR, l): side, ind = 'd', ''
            elif re.match(CR, l): side, ind = 'c', '  '
            else: ind = {'d': '  ', 'c': '    '}.get(side, '')
            ls.append(ind + l)
        o['cols'] = ['\n'.join(ls)] + ([r] if (r := o.pop('_rem')) else [])
        o['text'] = '\n'.join([f"{o['no']} {o['desc']}"] + o['cols'])
        o['dr'], o['cr'] = sides(o['cols'][0])
    return out


GRID_FILES = {'特15-1 金融監督管理基金會計制度-1091229'}
GCOLS = [58, 86, 198, 339, 488, 546]   # 特15-1 版面固定：項次｜交易事項｜會計報表科目｜預決算科目｜憑證


def grid_entries(path: Path) -> list:
    """借貸字與科目分在兩格、每行一列的格線表（特15-1）：依直線分欄，依跨項次欄的橫線分筆、跨說明欄的橫線分子項。"""
    import pdfplumber
    out, ctx, head = [], '', None
    with pdfplumber.open(path) as pdf:
        for pg in pdf.pages:
            t = ''.join(c['text'] for c in pg.chars).replace(' ', '')
            if '項次' not in t or '會計報表適用科目' not in t:
                continue
            hs = [e for e in pg.edges if e['orientation'] == 'h']
            main = {round(e['top']) for e in hs if abs(e['x0'] - GCOLS[0]) < .8 and e['x1'] > GCOLS[1] - 2}
            sub = sorted({round(e['top']) for e in hs if abs(e['x0'] - GCOLS[1]) < .8 and e['x1'] > GCOLS[2] - 2} | main)
            chars = [c for c in pg.chars if c['text'].strip()]
            ytitle = max(c['bottom'] for c in chars if c['text'] == '適')   # 表頭「…適用科目」
            seen = False
            for a, z in zip(sub, sub[1:]):
                if a < ytitle - 1:
                    continue
                cs = [c for c in chars if a <= (c['top'] + c['bottom']) / 2 < z]
                if not cs:
                    continue
                first, seen = not seen, True
                col = [[] for _ in range(5)]
                for j in range(5):   # 各欄分別依字的中線分行（括號、XX 的 top 略有高低，容差 5pt）
                    rows = []
                    for c in sorted((c for c in cs if GCOLS[j] - 1 <= c['x0'] < GCOLS[j + 1] - 1), key=lambda c: (c['top'] + c['bottom']) / 2):
                        y = (c['top'] + c['bottom']) / 2
                        if rows and y - rows[-1][0] < 5:
                            rows[-1][1].append(c)
                        else:
                            rows.append((y, [c]))
                    for _, r in rows:
                        r.sort(key=lambda c: c['x0'])
                        s = nfkc(''.join(c['text'] for c in r))
                        if col[j] and col[j][-1][1] in ('借', '貸'):   # 借貸字置中在兩行之間 → 接下一行
                            x0, lab = col[j].pop()
                            col[j].append((x0, lab + s))
                        elif s in ('借', '貸') and col[j] and col[j][-1][1][0] not in '借貸':   # …或上一行（上一行還沒有借貸字）
                            x0, t = col[j].pop()
                            col[j].append((x0, s + t))
                        elif col[j] and (s[0] in '(（' or col[j][-1][1].count('(') > col[j][-1][1].count(')')):   # 「(折價」「攤銷)」折行
                            x0, t = col[j].pop()
                            col[j].append((x0, t + s))
                        else:
                            col[j].append((r[0]['x0'], s))
                no, desc = ''.join(s for _, s in col[0]), ''.join(s for _, s in col[1])
                if no and not no[0].isdigit():   # 壹 期初類
                    ctx, head = desc, None
                    continue
                if not col[2]:                   # 子項的共同標題（3 接國庫…）
                    head = {'no': no, 'desc': desc}
                    continue
                if not no and not desc and out:   # 無例次、無說明的列：跨頁或格內續列
                    out[-1]['_ent'] += col[2]; out[-1]['_bud'] += col[3]; out[-1]['_v'] += ''.join(s for _, s in col[4])
                    continue
                m = re.match(r'[(（]\d+[)）]', desc)
                if a in main and not m:
                    head = None
                if m or a in main or not out:
                    out.append({'no': m[0] if m else no, 'ctx': ctx, 'head': head,
                                'desc': desc[len(m[0]):] if m else desc, '_ent': [], '_bud': [], '_v': ''})
                    if head and not head['no'] and no:
                        head['no'] = no
                else:
                    out[-1]['desc'] += desc
                o = out[-1]
                if no and o['head'] and not o['head']['no']:   # 置中的例次落在子項中段
                    o['head']['no'] = no
                o['_ent'] += col[2]; o['_bud'] += col[3]; o['_v'] += ''.join(s for _, s in col[4])
    fmt = lambda ls: '\n'.join(('' if s[0] == '借' else '  ' if s[0] == '貸' else '    ') + (s[0] + ' ' + s[1:] if s[0] in '借貸' else s) for _, s in ls)
    for o in out:
        h = o.pop('head')
        o['ctx'] = ' > '.join(filter(None, [o['ctx'], h and f"{h['no']} {h['desc']}".strip()]))
        o['cols'] = [fmt(o.pop('_ent')), fmt(o.pop('_bud'))] + ([v] if (v := o.pop('_v')) else [])
        o['text'] = '\n'.join([f"{o['no']} {o['desc']}"] + o['cols'])
        o['dr'], o['cr'] = sides(o['cols'][0])
    return out


# 條文內嵌分錄（無「分錄釋例」表頭，直接「…其分錄如下：\n借：…\n貸：…」）
INLINE_FILES = {'營05-1 中央存款保險股份有限公司會計制度-1071228'}
_ITEM_IN = re.compile(r'^\s*([一二三四五六七八九十0]+、|\([一二三四五六七八九十]+\)|\d+\.(?!\d)|\(\d+\)|[A-Z]\.(?![A-Z\d]))')
_ENT_IN = re.compile(r'^\s*(?:[(（]\d+[)）])?(?:借或貸|借|貸)\s*[:：]')


def inline_entries(path: Path) -> list:
    """條文內嵌分錄 → 項次列。依條／款／目／細目層級建立 ctx，切出說明與分錄。"""
    lv = lambda no: 0 if no.endswith('、') else 3 if no.startswith('(') and no[1].isdigit() else 1 if no.startswith('(') else 2 if no[0].isdigit() else 4
    items, cur, ctx = [], None, {}
    for l in nfkc(text_of(path)).replace('\f', '\n').splitlines():
        if PAGE.fullmatch(l) or re.match(r'^\s*第[一二三四五六七八九十]+[章節]\s', l):
            continue
        if m := _ITEM_IN.match(l):
            no = m[1]
            k = lv(no)
            for j in list(ctx):
                if j >= k:
                    del ctx[j]
            cur = {'no': no, 'lines': [l], 'ctx': [ctx[j] for j in sorted(ctx)]}
            ctx[k] = cur
            items.append(cur)
        elif cur:
            cur['lines'].append(l)

    def ctx_label(it):
        ls = [x.strip() for x in it['lines'] if x.strip()]
        out = []
        for i, x in enumerate(ls):
            if _ENT_IN.match(x):
                break
            out.append(x[len(it['no']):].strip() if i == 0 and x.startswith(it['no']) else x)
        return ''.join(out).rstrip(':：')

    out = []
    for it in items:
        ls = [x for x in it['lines'] if x.strip()]
        k = next((i for i, x in enumerate(ls) if _ENT_IN.match(x)), None)
        if k is None:
            continue
        desc = ''.join(
            (x.strip()[len(it['no']):].strip() if i == 0 and x.strip().startswith(it['no']) else x.strip())
            for i, x in enumerate(ls[:k])
        )
        ent_ls = list(ls[k:])
        if k == 0 and ent_ls[0].lstrip().startswith(it['no']):
            s = ent_ls[0].lstrip()
            ent_ls[0] = ' ' * (len(ent_ls[0]) - len(s) + len(it['no'])) + s[len(it['no']):]
        ind = min((len(x) - len(x.lstrip()) for x in ent_ls), default=0)
        col0 = '\n'.join(x[ind:] for x in ent_ls)
        dr, cr, targets = [], [], []
        for x in ent_ls:
            t = x.strip()
            if m := re.match(r'^(借或貸|借|貸)\s*[:：]\s*(.+)$', t):
                targets = [dr, cr] if m[1] == '借或貸' else [dr] if m[1] == '借' else [cr]
                for dst in targets:
                    dst.append(m[2].strip())
            elif t == '或' or '。' in t:
                targets = []
            elif targets:
                for dst in targets:
                    dst[-1] += t
        out.append({
            'no': it['no'],
            'ctx': ' > '.join(filter(None, (ctx_label(c) for c in it['ctx']))),
            'desc': desc,
            'text': '\n'.join(ls),
            'cols': [col0],
            'dr': dr,
            'cr': cr,
        })
    return out



# 不寫借貸、以縮排分借貸的格線表（債務基金：例次｜會計事項｜會計分錄｜預算分錄），交易事項與科目間沒有空白，
# 文字版面切不開 → 依直線分欄，各分錄欄內頂格為借、縮排為貸
INDENT_FILES = {'債01-1 中央政府債務基金會計制度附錄-1091229'}


def indent_entries(path: Path) -> list:
    import pdfplumber
    out = []
    with pdfplumber.open(path) as pdf:
        for pg in pdf.pages:
            t = nfkc(''.join(c['text'] for c in pg.chars))
            if not ('例次' in t and '分' in t and '預' in t) or '編號' in t:
                continue
            xs = sorted({round(e['x0']) for e in pg.edges if e['orientation'] == 'v'})
            bd = [x for i, x in enumerate(xs) if not i or x - xs[i - 1] > 6]   # 合併相近的直線 → 欄界
            if len(bd) < 4:
                continue
            rows = {}
            for c in pg.chars:
                rows.setdefault(round(c['top'] / 4), []).append(c)
            body = False
            for k in sorted(rows):
                cs = sorted((c for c in rows[k] if c['text'].strip()), key=lambda c: c['x0'])
                cell = [[c for c in cs if lo - 3 <= c['x0'] < hi - 3] for lo, hi in zip(bd, bd[1:] + [9999])]
                txt = [nfkc(''.join(c['text'] for c in cc)).replace(' ', '') for cc in cell]
                if '例次' in ''.join(txt):   # 表頭（下一列「會計｜預算」也是表頭）→ 等到第一個例次
                    body = False; continue
                body = body or bool(txt[0])
                if not body or not any(txt[1:]) or PAGE.fullmatch(''.join(txt)):
                    continue
                if txt[0] and out and out[-1]['no'] == '十' and out[-1]['_n'] == 1:   # 「十一」直書成兩行
                    out[-1]['no'] += txt[0]; txt[0] = ''
                if txt[0]:
                    out.append({'no': txt[0], 'ctx': '', 'desc': '', '_ent': [], '_bud': [], '_n': 0})
                if not out:
                    continue
                o = out[-1]
                o['_n'] += 1
                o['desc'] += txt[1]
                for j, key in ((2, '_ent'), (3, '_bud')):
                    if j < len(cell) and txt[j]:
                        o[key].append((cell[j][0]['x0'], txt[j]))
    for o in out:
        del o['_n']
        cols = []
        for key in ('_ent', '_bud'):
            ls = o.pop(key)
            base = min((x for x, _ in ls), default=0)
            cols.append('\n'.join(('  ' if x > base + 4 else '') + s for x, s in ls))
        ent = o['cols'] = cols
        side = lambda cr: [s for s in ent[0].split('\n') if s.startswith('  ') == cr]
        o['dr'], o['cr'] = side(False), [s.strip() for s in side(True)]
        o['text'] = '\n'.join([f"{o['no']} {o['desc']}"] + o['cols'])
    return out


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
OCR_FIX = [(r'(?m)^(\s*\d{1,2})[「|]', r'\1 '), (r'(?m)^.*第\s*\d+\s*頁\s*[,，]\s*共.*$', ''), (r'[發貧貨](?=\s*:)', '貸'), (r'傳[栗飄村標]', '傳票'), (r'[腊瞻]餘', '賸餘'), (r'[「|](?=\s*[借貸])', ' ')]


def _doc_to_pdf(p: Path, out: Path) -> Path:
    """Word → PDF。用私有 LibreOffice 設定檔，免預設 profile 不可寫（sandbox、無 home）時轉檔失敗。"""
    profile = out / 'lo-profile'
    profile.mkdir()
    r = subprocess.run(['soffice', f'-env:UserInstallation={profile.as_uri()}', '--headless',
                        '--convert-to', 'pdf', '--outdir', str(out), str(p)], capture_output=True, text=True)
    pdf = out / (p.stem + '.pdf')
    if not pdf.exists():
        raise RuntimeError(f'LibreOffice 轉檔失敗：{p.name}\n{r.stderr.strip()[-800:]}')
    return pdf


def _pdftotext(p: Path) -> str:
    r = subprocess.run(['pdftotext', '-layout', str(p), '-'], capture_output=True, text=True)
    if not r.stdout.strip():
        raise RuntimeError(f'pdftotext 沒有輸出：{p.name}\n{r.stderr.strip()[-800:]}')
    return r.stdout


def text_of(p: Path) -> str:
    if p.stem in OCR_PAGES:
        cache = OCR_DIR / (p.stem + '.txt')
        if not cache.exists():
            a, b = OCR_PAGES[p.stem]
            OCR_DIR.mkdir(parents=True, exist_ok=True)
            cache.write_text('\f'.join(ocr_layout(p, n) for n in range(a, b + 1)), encoding='utf-8')
        return cache.read_text(encoding='utf-8')
    stem = p.stem
    tmp = None
    if p.suffix != '.pdf':  # Word 表格轉純文字會一格一行，先轉 PDF 保留版面
        tmp = tempfile.TemporaryDirectory(prefix='entries-conv-')
        p = _doc_to_pdf(p, Path(tmp.name))
    try:
        txt = _pdftotext(p)
    finally:
        if tmp:
            tmp.cleanup()
    for x, y in TEXT_FIX.get(stem, []):
        if x not in txt:   # 原檔換版（或 LibreOffice 字型對應改變）就要重看
            raise RuntimeError(f'{stem}：TEXT_FIX 的原文片段找不到，請重看轉出的 PDF 再修正規則')
        txt = txt.replace(x, y)
    return txt


# LibreOffice 轉 PDF 時少數行的中文字沒畫出來（只剩「─ XX」），依 Word 原檔 document.xml 補回
TEXT_FIX = {'作15-1 原住民族綜合發展基金會計制度，提主計會議': [
    ('借：XX 成本(費用)\n                                         ─ XX\n                                                ─\n',
     '借：XX 成本(費用)\n                                           貸：備抵呆帳─應收 XX\n                                               備抵呆帳─催收款項\n'),
    ('借：備抵呆帳─應收 XX\n                                            ─\n',
     '借：備抵呆帳─應收 XX\n                                             備抵呆帳─催收款項\n')],
    # 原檔行首多一個「.」（「. （6）出售、毀損…」），不修正會併入 (5)
    '作08-1 國軍退除役官兵安置基金會計制度-1130625': [('. （6）出售、毀損、死亡等事項', '  （6）出售、毀損、死亡等事項')],
    # 原檔項次後多一個「3」（「二十二3上年度決算…」），不修正會把五個例次併成一筆
    '特07-1 航港建設基金會計制度-1091229': [(f'{n}3', f'{n} ') for n in ('二十二', '二十三', '二十四', '二十五', '二十八')]}


# Word 符號字型的私用區碼：Wingdings 0x81–0x8A、Wingdings 2 0x6A–0x73 都是 ①–⑩；0x20 是空白。不轉的話網頁顯示成方塊
PUA = {**{0xF081 + i: chr(0x2460 + i) for i in range(10)}, **{0xF06A + i: chr(0x2460 + i) for i in range(10)}, 0xF020: ' ', ord('绌'): '絀', ord('貣'): '起', ord('卺'): '取'}   # 简体「绌」（特04-1）
# NFKC 會把 ①② 變成 1、2（失去圈號，還可能被當成項次），圈號區塊不正規化
nfkc = lambda s: re.sub(r'[^\u2460-\u24ff]+', lambda m: unicodedata.normalize('NFKC', m[0]), s).translate(PUA)


def extract(txt: str, seg_out: list | None = None):
    """seg_out：給稽核用，放入選中的分錄釋例段原始行。"""
    lines = nfkc(txt).replace('\f', '\n').splitlines()  # PDF 常用 CJK 相容字
    # 最左欄直書類別「一、收 / 入類」「四、/其他/類」（特12-1、特14-1）：抹成空白，讓後面的例次當項次
    # ponytail: 類別名稱不進 ctx；要分類查詢時再補
    cat = -99
    for i, l in enumerate(lines):
        if m := re.match(r'\s?[一二三四五六七八九十]+、[\u4e00-\u9fff]{0,3}(?=\s+(?:\d{1,3}\s|[(（]))', l):
            lines[i], cat = ' ' * m.end() + l[m.end():], i
        elif i - cat <= 8 and (m := re.match(r'\s?[\u4e00-\u9fff]{1,3}(?=\s{2,}\S|\s*$)', l)):
            lines[i] = ' ' * m.end() + l[m.end():]
    # 圈號拆成兩行：「○」在上、數字在下（作03-3、作04-1）：「○」後的說明移到數字那行（歸該子項），「○」去掉
    for i in range(len(lines) - 1):
        if (m := re.match(r'(\s*)○(.*)$', lines[i])) and (n := re.match(r'(\s*)(\d{1,2})(?=\s|$)', lines[i + 1])) \
                and abs(len(m[1]) - len(n[1])) <= 1 and 1 <= int(n[2]) <= 20:
            rest, nxt = m[2].strip(), lines[i + 1]
            gap = len(nxt) - len(nxt[n.end():].lstrip()) - n.end()
            if rest and not nxt[n.end():].strip():   # 數字獨佔一行（作03-3、作04-1 ○2／○9）→ 說明直接接在數字後
                lines[i], lines[i + 1] = '', nxt[:n.end()] + ' ' + rest
            elif rest and len(rest) + 2 <= gap:   # 塞進數字後的空白，不動到右邊的借貸欄位置
                lines[i], lines[i + 1] = '', nxt[:n.end()] + ' ' + rest + nxt[n.end() + 1 + len(rest):]
            else:
                lines[i] = m[1] + ' ' + m[2]
    # 標題是短行；排除本文「…格式、會計科目及交易事項分錄釋例，如為…」之類提及
    heads = [i for i, l in enumerate(lines) if HEAD.search(l) and len(l.strip()) <= 40
             and not re.search(r'[,，。]|如附錄|相關分錄', l)]
    # 無標題者（如藥害救濟）以表前說明「為應不同觀點…」為起點，排在真標題之後
    heads += [i for i, l in enumerate(lines) if l.strip().startswith('為應不同觀點')]
    segs, labs = [], []
    if not heads:
        # 沒有「分錄釋例」標題也收：文件裡有實際分錄（借:／貸:）就從最近的項次起收，直到附錄或格式表
        first = next((i for i, l in enumerate(lines) if re.search(r'(?:借|貸|借或貸)\s*[:：]', l)), None)
        if first is None:
            return []
        start = next((i for i in range(first, max(-1, first - 60), -1) if ITEM.match(lines[i])), first)
        seg = []
        for l in lines[start:]:
            if seg and (END.match(l) or FORM.match(l)):
                break
            seg.append(l)
        segs.append(seg)
        labs.append(None)
    for h in heads:
        seg = []
        lab = re.findall(r'附\s*錄\s*([一二三四五六七八九十\d]+)', ' '.join(lines[max(0, h - 2):h + 1]))
        rest = lines[h + 1:]
        for k, l in enumerate(rest):
            m = END.match(l)
            mark = m and (m.group(1) or m.group(3))
            if m and not (lab and mark == lab[-1]):   # 同一附錄的頁首重複標題不算結束
                # 附錄五裡的「柒、接受委託代辦…」是同一附錄的小節，後面確實還有分錄才繼續；
                # 其他文件的柒～拾是正文篇章，後面沒有借貸行就照舊結束
                sub = mark in ('柒', '捌', '玖', '拾')
                if not (sub and lab and any(re.search(DR + '|' + CR, x) for x in rest[k + 1:k + 21])):
                    break
            seg.append(l)
        segs.append(seg)
        labs.append(lab[-1] if lab else None)

    def table_hdr(seg):  # 表頭有「分錄」＋「交易／會計事項」（目錄列會帶「釋例」字樣，排除）
        hdr = re.sub(r'\s', '', ''.join(seg[:8]))
        return '分錄' in hdr and not re.search(r'[釋舉]例', hdr) and re.search(r'[交會]計?易?事項', hdr) is not None

    ndr = lambda seg: sum(bool(re.search(DR, l)) for l in seg)
    # 先取第一個有「借」的段（頁首重複的標題留在段內）；沒有再取有表頭的段
    if heads:
        best = next((g for g in segs if ndr(g) >= 3), None) or next((g for g in segs if len(g) > 20 and table_hdr(g)), [])
    else:   # 無標題的備援段：即使只有一、兩筆也收
        best = segs[0] if ndr(segs[0]) else []
    # 故宮、債務基金等以縮排表借貸、不寫「借」字
    nodr = bool(best) and table_hdr(best) and ndr(best) <= 3
    if not nodr:   # 段尾若接了別的附錄（用途別科目表等）卻沒有獨立的「附錄X」行：截到最後一個借貸行後
        last = max((i for i, l in enumerate(best) if re.search(DR + '|' + CR, l)), default=len(best))
        tail = next((i for i in range(last + 1, len(best)) if ITEM.match(best[i]) or SEC.match(best[i])), len(best))
        best = best[:tail]
    own = labs[next((i for i, g in enumerate(segs) if g is best), 0)] if best else None   # 本段所屬附錄編號
    if seg_out is not None:
        seg_out.extend(best)
    items, cur, ctx = [], None, []   # ctx：(標號型態, 縮排, 項次或字串) 的堆疊
    for l in best:
        mv = []
        # 單獨一行、靠左的數字是置中的例次（作03-2「 1」），不是頁碼（頁碼置中、縮排深）；
        # 其上方緊鄰、未帶借貸的說明行（「取得改建基地購置土地:」）屬於它
        # 上一行以「○」起頭者是「○」＋數字拼成的圈號（作11-1 ①給付核定時），不在此列
        prev = next((x for x in reversed(cur['lines']) if x.strip()), '') if cur else ''
        if cur and re.fullmatch(r' {0,3}\d{1,2}', l) and not prev.strip().startswith('○'):
            k = len(cur['lines'])
            while k > 1 and not re.search(DR + '|' + CR, x := cur['lines'][k - 1]) \
                    and (not x.strip() or 3 <= len(x) - len(x.lstrip()) <= len(l) - len(l.lstrip()) + 4):
                k -= 1
            mv, cur['lines'] = [x for x in cur['lines'][k:] if x.strip()], cur['lines'][:k]
            l += ' '
        elif PAGE.fullmatch(l) or is_hdr(l) or HEAD.search(l):   # 頁碼、頁首表頭、頁首重複的「附錄五 交易事項分錄釋例」（不可當 END，否則跨頁續行被丟）
            continue
        if (m := END.match(l)) and own and m[1] == own:   # 頁首重複的「附錄五」不是段尾
            continue
        if sm := SEC.match(l):          # 壹、期初類；附錄五的柒～拾也是小節標題
            ctx = [('SEC', -1, sm[1].strip())]
            continue
        if STOP.match(l) and items:   # 作15-1 分錄釋例後的「補助類型交易事項帳務處理流程實例」：日期式範例表，不是例次
            break
        if FORM.match(l) or (END.match(l) and items):   # 「格式 5」「附錄 4 會計簿籍之格式」：後面是表格範例，丟到下個項次為止
            cur = None
            continue
        m = ITEM.match(l)
        # 「(1)支領時   貸:銀行存款」：標號落在上一筆的貸方行上，仍屬上一筆（否則貸方會被切走）
        if m and cur and re.search(CR, l) and not re.search(DR, l) \
                and any(re.search(DR, x) for x in cur['lines']) and not any(re.search(CR, x) for x in cur['lines']):
            m = None
        # 「6   借 金融監督管理收入」：置中的例次落在子項（1）借方各行中間，本行只有借方 → 仍屬子項（特15-1）
        if m and cur and re.match(r'\s*(' + DR + ')', l[m.end():]) and mark_type(re.sub(r'\s', '', m[1])) != mark_type(cur['no']) \
                and any(re.search(DR, x) for x in cur['lines']) and not any(re.search(CR, x) for x in cur['lines']):
            m = None
        if m:
            no = re.sub(r'\s', '', m[1])
            # 層級依出現順序：同型態標號出現過就回到那層（有的制度 1 在 (一) 之上，有的相反）
            # 同型態且縮排相近（±3）才算同層；數字標號可能在兩層重複出現（2 → (一) → 1）
            t, ind = mark_type(no), len(l) - len(l.lstrip())
            sib = next((i for i in range(len(ctx) - 1, -1, -1) if ctx[i][0] == t and abs(ctx[i][1] - ind) <= 3), None)
            if sib is not None:
                del ctx[sib:]
            else:   # 新層：縮排比自己深的舊層收掉
                while ctx and ctx[-1][0] != 'SEC' and ctx[-1][1] > ind + 1:
                    ctx.pop()
            # 存項次本身，輸出時才取其完整說明（標題常斷成數行）
            cur = {'no': no, 'lines': [l] + mv, 'ctx': [v for _, _, v in ctx]}
            ctx.append((t, ind, cur))
            items.append(cur)
        elif cur:
            cur['lines'].append(l)
    # 垂直置中：子項的借行排在子項標號之上，落進上一筆（「4 收到…款項 借:銀行存款」「(一)收到時 貸:暫收…」）
    # 上一筆只有借、下一筆第一個借貸行是貸 → 從第一個借行起移給下一筆（同一行左側的說明留在原筆）
    first_lab = lambda ls: next((('D' if re.search(DR, x) else 'C') for x in ls if re.search(DR + '|' + CR, x)), None)
    # 例次置中的格線表（作10-2、特03-3）：本筆貸行之後又出現借行 → 那是下一筆的第一行，整行（含左側說明）移過去
    for it, nx in zip(items, items[1:]):
        crs = [i for i, x in enumerate(it['lines']) if re.search(CR, x)]
        dang = [i for i, x in enumerate(it['lines']) if re.search(DR, x) and (not crs or i > crs[-1])]
        if first_lab(nx['lines']) == 'C' and dang:
            k = dang[0]
            l, pos = it['lines'][k], re.search(DR, it['lines'][k]).start() if not crs else 0
            mv = [' ' * pos + l[pos:]] + it['lines'][k + 1:]
            h = 1 if re.fullmatch(r'\s*\d{1,2}\s*', nx['lines'][0]) else 0   # 只有標號的行留在最前
            nx['lines'] = nx['lines'][:h] + mv + nx['lines'][h:]
            it['lines'] = it['lines'][:k] + ([l[:pos].rstrip()] if l[:pos].strip() else [])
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
        # 只留有分錄內容者；上層標題若右欄另有備註（畜產「1.賒購或每月底…詳見例次8」）也留，否則備註會遺失
        remark = any(re.search(r'\S\s{6,}\S', l.strip()) for l in it['lines'])
        # 「一、期初開帳及調整會計分錄」「(十)給付款項之帳務處理分錄:」只是大類標題（已在子項 ctx）；有第二欄（備註、同左）者保留
        head = ITEM.sub('', body).strip()
        title_only = '\n' not in body and not re.search(r'\S\s{2,}\S', head) and re.search(r'分錄(如下)?[:：]?$', head) is not None
        if not title_only and ((nodr and '\n' in body) or remark or re.search(DR + '|' + CR + r'|轉帳|傳票|分錄|不作|免作|註記|備忘|備查|比照', body)):
            out.append({'no': it['no'], 'ctx': ' > '.join(label(v) for v in it['ctx']), 'text': body, **(split_cols(body, it['no'], cuts) or {})})
    return out


def mark_type(no: str) -> str:
    """項次標號型態：一、／一／（一）／1／1.／(1)"""
    return ('cn、' if no.endswith('、') else 'cn' if no[0] in '一二三四五六七八九十'
            else 'p' + ('n' if no[1].isdigit() else 'c') if no[0] in '(（'
            else 'n.' if no.endswith(('.', '、')) else 'n')


def label(it) -> str:
    """上層項次的說明：各行左欄（借、或 2 格以上空白之前）接起來，去掉標號。"""
    if isinstance(it, str):
        return it
    ls = [ITEM.sub('', it['lines'][0], count=1).lstrip().lstrip('.、．')] + it['lines'][1:]   # 先去標號，「(二)   保險費…」標號後的大空白才不會切掉說明
    return re.sub(r'\s*同左$', '', ''.join(re.split(r'\s{2,}|' + DR, l.strip())[0] for l in ls).lstrip('.、． '))   # 只隔一格的預算欄「同左」（特11-1）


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
    dr, cr, cur, rcol, last = [], [], None, None, 0
    for l in col.split('\n'):
        t = l.strip()
        ind = len(l) - len(l.lstrip())
        t = re.sub(r'^\S*傳票\s+(?=[借貸])', '', t)   # 「收入傳票 借:銀行存款」（特02-2）
        t = re.sub(r'^(?:[(（]\d+[)）]|\d+[.、]?)\s*(?=[(（]?[借貸])', '', t)   # 「(1)借:庫存現金」
        lab = None
        # 允許前面黏 1–3 字（欄切在借貸左邊時帶進的說明尾字，如 OCR 的「減借:」）
        if (m := re.search(r'(' + DR + r')\s*', t)) and m.start() <= 3:
            cur, lab = dr, m
        elif (m := re.search(r'(' + CR + r')\s*', t)) and m.start() <= 3:
            cur, lab = cr, m
        if lab:
            t = t[lab.end():].lstrip()
            # 借貸行右側若有備註，記下備註欄起點；之後從那附近起頭的續行是備註（備註欄未切開時），不是科目
            if (r := re.search(r'\S\s{2,}(?=\S)', t)):
                rcol = len(l) - len(t) + r.end()
            elif rcol is not None and len(l) > rcol and l[rcol - 1] == ' ' and l[rcol - 2] != ' ':   # 同一備註欄只隔一格（作16-1「…應付保證 忘科目」）
                t = t[:len(t) - (len(l) - rcol)].rstrip()
            else:
                rcol = None
        elif rcol is not None and ind >= rcol - 2:   # 「費、課業輔導費及其他等。」
            continue
        elif cur is not None and t and ind < last - 2 and t[0] not in '-─－—]' and re.search(r'[,，。:：;；○]|[時後]$|^[註並(（]', re.split(r'\s{2,}', t)[0]):   # 比科目起點更靠左的無借貸行是子標題或註（作11-1「票據兌現時」），不是科目
            cur = None
        elif cur and t and not lab and ind >= last + len(cur[-1]) + 2 and t[0] not in '-─－—]' and cur[-1][-1] not in '-─－—' \
                and (re.search(r'[,，。:：;；、○\d]', t) or len(t) >= 10) and re.split(r'[-(（\s]', t)[0] not in STD:   # 起點在上一科目字尾之後的無借貸行是未切開的備註欄（作13-1「,應依該等交易…」）
            continue
        t = re.sub(r'^(\d{6,})\s{2,}(?=[^\d\s])', r'\1 ', t)   # 營04-1「180203    郵政票券印製費」：代號與名稱同欄
        t = re.split(r'\s{2,}', t)[0].strip()   # 右側備註不要
        t = re.sub(r'\s+(?:日記|序時|帳簿|簿$).*$', '', t)   # 只隔一格的「記帳簿」欄（特17-2「…用途別科目] 日記」）
        t = re.sub(r'\s+\S*傳(?:票.*)?$', '', t)   # 只隔一格的記帳憑證欄（作01-1「…-不動 分錄轉帳傳票」）
        if '分錄' in t or re.match(r'[(（]?不[做作]', t) or t.endswith((':', '：')):   # 「署本部:」「每月底或年終調整:」是步驟標題   # 說明文字（「不做評價分錄」「普通事故給付組分錄」）不是科目
            last = -99   # 其後的「-非流動」不可接到更前面的科目
            continue
        if re.fullmatch(r'[(（]\d[)）](?:會計|預算)科目', t):   # 特05-1 分錄小標「(2)預算科目」
            continue
        t = re.sub(r'\s+同左$', '', t)   # 只隔一格的預算欄「同左」（特07-1）
        if t == '備' and cur and abs(ind - last) <= 1:   # 對齊科目起點的「備」是折行字尾（「…機械及設」「備」），留給 join_wraps
            pass
        elif t in ('備', '註', '備註') or re.fullmatch(r'[簿帳○.。\u2460-\u24ff─－—-]', t):   # 直書欄名「備註」、帳簿欄單字、圈號殘片
            continue
        if cur is not None and t and t != '同左' and not t.endswith('適用科目'):   # 頁首重複的欄名「會計報表適用科目」
            # 折行的長科目「…評價調整」「-流動」；縮排更深的「-印花稅」是簡寫子目，不併
            # ponytail: 單一字折行字尾（「…-XX-小」「猪」）不接回：與他欄直書字無法以位置區分，接錯比斷開更糟
            if not lab and cur and (t[0] == ']' or cur[-1][-1] in '-─－—' or t[0] in '-─－—' and ind <= last + 2 and cur[-1][0] not in '-─－—'):
                cur[-1] += t
            else:
                cur.append(t)
                last = l.find(t)   # 科目文字起點
    return dr, cr


def split_cols(text: str, no: str, cuts=None):
    """依「借」出現的欄位位置（或表格欄間空白 cuts），把版面文字切成 交易事項 + 一或多個分錄欄。
    ponytail: 以字元索引對齊（pdftotext -layout 一字一格），對不齊的少數制度會退回原文。"""
    lines = text.split('\n')
    pos = sorted({m.start() for l in lines for m in re.finditer(r'(?:[(（]\d+[)）])?(?:' + DR + ')', l)})   # 含「(1)借:」的標號
    if pos:
        # 借、貸位置一起分群（相距 >8 格才算新欄），欄起點取群內最左：有的制度貸方比借方還靠左（訓儲替代役）
        allp = sorted(set(pos) | {m.start() for l in lines for m in re.finditer(CR, l)})
        starts = [allp[0]] + [b for a, b in zip(allp, allp[1:]) if b - a > 8]
        starts = [c for c in starts if any(c <= p_ < c + 9 for p_ in pos)] or starts[:1]   # 只留有借的欄
        if allp[0] < pos[0] <= allp[0] + 10 and starts[0] != allp[0]:   # 貸比第一個借更靠左 9–10 格（醫療藥品 75）：同一欄
            starts = [allp[0]] + [c for c in starts if c > pos[0]]
        vch = sorted({m.start(1) for l in lines for m in re.finditer(r'\s{2,}(\S{0,4}傳票)', l)})
        if vch and vch[0] > starts[-1] + 6 and vch[-1] - vch[0] <= 6:   # 傳票欄在最後一個分錄欄右側且對齊
            starts.append(vch[0])
        cut = [max(0, c - 1) for c in starts]
    elif cuts:
        cut = list(cuts)
    else:
        return None
    cut += [None]
    # 說明折行超過分錄欄起點（「…廠房及設   貸:」）：跨在切點上的字歸說明，該行切點右移到字尾
    lab = re.compile(r'(?:[(（]\d+[)）])?(?:' + DR + '|' + CR + ')')
    def c0(l, c):
        sp = c == cut[0]   # 單空格分散字只出現在交易事項欄；傳票、備註欄間可能只隔一格
        if c and len(l) > c and (l[c - 1] != ' ' or (sp and c > 1 and l[c - 2] != ' ' and l[c] != ' ' and not lab.match(l, c))):
            # 單一空格不斷字（分散對齊「累 積 餘 貸:」），兩格以上才是欄間
            while c < len(l) and (l[c:c + 2] != '  ' if sp else l[c] != ' ') and not lab.match(l, c) and not (l[c] == ' ' and lab.match(l, c + 1)): c += 1
        return c
    def adj(l):   # 每行各自的切點；右移後不可越過下一欄切點（否則字被重複或吞掉）
        cs = [c0(l, c) for c in cut[:-1]]
        for k in range(1, len(cs)):
            cs[k] = max(cs[k], cs[k - 1])
        return cs + [None]
    c0s = [adj(l) for l in lines]
    desc = ''.join(l[:c[0]].strip() for l, c in zip(lines, c0s))
    desc = desc[len(no):].strip() if desc.startswith(no) else desc
    desc = desc.lstrip('.、． ')
    if pos and not desc:   # 「1.一般保險費開單:」在借行上方且與分錄欄同縮排
        first = next(i for i, l in enumerate(lines) if re.search(DR, l))
        desc = ''.join(l.strip() for l in lines[:first])
        desc = (desc[len(no):].strip() if desc.startswith(no) else desc).lstrip('.、． ')
        lines = lines[first:]
        c0s = c0s[first:]
    cols = []
    for k, a in enumerate(cut[:-1]):
        seg = [(' ' * (c[k] - a) + l[c[k]:c[k + 1]]).rstrip() if len(l) > a else '' for l, c in zip(lines, c0s)]
        while seg and not seg[0].strip(): seg.pop(0)       # 欄內空行保留，讓傳票對齊所屬的借行
        while seg and not seg[-1].strip(): seg.pop()
        ind = min((len(x) - len(x.lstrip()) for x in seg if x.strip()), default=0)
        cols.append('\n'.join(x[ind:] for x in seg))
    if not cols[0].strip():   # 欄界對不上這一列（故宮少數列）：不要輸出空白分錄欄，退回原文
        return None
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


CATW = r'(?<=[\u4e00-\u9fff])(?:(?:支出|收入|其他|固定資產|長期投資、固定資產及無形資產|產)類|(?:固定資產|無形資產)部[分份])$'   # 下一大類的直書類別名（特04-2「…支出支出類」）
NOTEW = r'註\s*[:：]\s*交易事項所使用之會計科目.*$'   # 表末通則註記，不屬該例次
HDRW = r'(?:\s*(?:例\s*次|項\s*次|分\s*類|交\s*易\s*事\s*項|會\s*計\s*事\s*項))+$'
VOU = r'(?:收入|支出|轉帳|收支|分錄)\s*(?:說\s*明)?\s*傳\s*票'   # 記帳憑證欄字樣
VOU2 = r'[(（]?付款憑單[)）]?'
VOUCOL = {'作03-1 國軍生產及服務作業基金會計制度'}   # 憑證欄只寫「轉帳」「支出」，欄頭直書「說明傳票」
VOU3 = r'\s(?:或\s*)?(?:轉帳|支出|收入|現轉|現收|現支)(?:說)?|\s*說?\s+明傳(?:\s+票借?)?|\s借(?=\s|$)'


def clean_desc(rows):
    """說明欄混入的記帳憑證欄字樣（「收到利息 收入傳票」）去掉。"""
    for e in rows:
        if e.get('desc'):
            d = re.sub(VOU2, ' ', re.sub(VOU, ' ', e['desc']))
            d = re.sub(r'[(（]\d[)）](?:會計|預算)科目', ' ', d)
            d = re.sub(NOTEW, '', d)
            d = re.sub(HDRW, '', d)   # 跨頁重複的表頭字（「例次」「分類 項次 交易事項」「會 計 事 項」）
            d = re.sub(r'\s(?:收入|支出|轉帳)傳(?!\s*票)|\s票$|\s票(?![據券])(?=[\u4e00-\u9fff])', ' ', d) if '票' in e.get('text', '') else d   # 直書憑證欄斷在說明折行間（特09-1「審 轉帳傳定…。 票」）   # 特05-1 分錄欄小標落在說明欄
            if e.get('src') in VOUCOL:
                d = re.sub(VOU3, '', d)
            if e.get('no'):   # 例次落在說明折行中間（特03-3「購置固定資7 產」、作08-1「資產調 (6)撥」）
                d = re.sub(r'(?<=[\u4e00-\u9fff、，,])\s*' + re.escape(e['no']) + r'\s+(?=[\u4e00-\u9fff])' if e['no'].isdigit()
                           else r'(?<=[\u4e00-\u9fff、，,])\s+' + re.escape(e['no']) + r'(?=[\u4e00-\u9fff])', '', d)
            # 右欄的圈號夾入說明（作08-2「…相 ②關費用」）：前面已出現過的圈號、前有空白者才去
            d = re.sub(r'(?<=[\u4e00-\u9fff、，,])\s+([\u2460-\u2473])(?=[\u4e00-\u9fff(（])', lambda m: '' if m[1] in d[:m.start()] else m[0], d)
            d = re.sub(r'(?<=[\u4e00-\u9fff])使$', '', d.rstrip())   # 直書表頭「使用會計科目」殘字（特04-1）
            d = re.sub(r'\s{2,}', ' ', d).strip()
            # 分散對齊或折行留下的字間空白（「每 月 及 年 度」）：中文不留空白，查詢才找得到
            d = re.sub(r'(?<=[\u4e00-\u9fff、，,。:：;；()（）「」]) (?=[\u4e00-\u9fff、，,。:：;；()（）「」])', '', d)
            if e.get('no', '').isdigit():   # 說明尾黏著自己的項號（特03-3「呆帳之估列15」）
                d = re.sub(r'(?<=[\u4e00-\u9fff])' + e['no'] + '$', '', d)
            e['desc'] = re.sub(CATW, '', d)
        if e.get('src', '').startswith('營04-1'):   # 頁緣直書章名「組織與…」殘字
            e['ctx'] = e['ctx'].replace('組織與', ''); e['desc'] = (e.get('desc') or '').replace('組織與', '') or e.get('desc')
            for k in ('dr', 'cr'):
                if e.get(k):
                    e[k] = [x for x in e[k] if x != '組織與']
            edge = re.compile(r'(?m)^[ \t]*組織與[ \t]*\n?')
            e['text'] = edge.sub('', e['text'])
            if e.get('cols'):
                e['cols'] = [edge.sub('', c) for c in e['cols']]
        if e.get("ctx"):   # 上層標題同樣去字間空白（特12-1「購 置 或 建 造 -分次驗收」）
            # 帶自身分錄的母項當上層標題時連分錄一起進來（「購置土地○1 預先支付土地款時:貸:銀行存款」）：截到子項標記或借貸前
            e["ctx"] = ' > '.join(re.split(r'○|①|\(1\)|[借貸]:', x)[0].rstrip(':：') or x if re.search(r'[借貸]:', x) else x for x in e["ctx"].split(' > '))
            e["ctx"] = ' > '.join((x.split('○')[0].rstrip(':：') or x.replace('○', '').strip()) if '○' in x else x for x in e["ctx"].split(' > '))   # 「購置動產及設備○1 預付…」只留母項名
            e["ctx"] = re.sub(r'(?<=之處理)[一二三四五六七八九]$|(?<=之處理)[一二三四五六七八九](?= > )', '', e["ctx"])   # 直書「十\n五」項號殘字（作09-1「代管資產之處理五」）
            e["ctx"] = re.sub(r"(?<=[\u4e00-\u9fff、，,。:：;；()（）「」-]) +(?=[\u4e00-\u9fff、，,。:：;；()（）「」-])", "", e["ctx"])


# 全名從未完整出現的折行科目：相鄰兩段經人工（agy 判讀＋覆核）確認應接回
WRAP_PAIRS = {tuple(l.split('\t')) for l in (Path(__file__).parent / 'wrap_pairs.tsv').read_text(encoding='utf-8').splitlines() if l}


# 作業基金標準科目簡表（收支餘絀表、平衡表、用途別科目名稱；取自 accounting-report-validator）
STD = set(json.loads((Path(__file__).parent / 'std_accounts.json').read_text(encoding='utf-8')))


def std_wrap(a: str, b: str) -> bool:
    """a 末段＋b 首段才是標準科目名（「…-不動」「產、廠房及設備折舊」）。"""
    x, y = re.split(r'[-─－—]', a)[-1], re.split(r'[-─－—]', b)[0]
    return x + y in STD and x not in STD and y not in STD


CODE = re.compile(r'\s*\d{2}[\dX]{2,}\s*$')


def fill_unlabeled(rows):
    """沒有「借:」「貸:」字樣的分錄欄：
    作03-1 借、貸各占一欄，科目代號行與名稱行交錯；作14-1 借方齊頭、貸方縮一格。"""
    for e in rows:
        cs = e.get('cols') or []
        if e.get('dr') or e.get('cr') or not cs or not cs[0].strip():
            continue
        ls = [l for l in cs[0].split('\n') if l.strip()]
        if len(cs) >= 2 and any(CODE.match(l) for l in ls):
            nm = lambda c: [l.strip() for l in c.split('\n') if l.strip() and not CODE.match(l) and not re.fullmatch(r'[借貸方票\s]+', l)]   # 直書欄名「借方」「貸方」「傳票」殘字
            e['dr'], e['cr'] = nm(cs[0]), nm(cs[1])
        elif not re.search(r'[,，。:：詳]', cs[0]):
            ind = [len(l) - len(l.lstrip()) for l in ls]
            k = next((i for i, n in enumerate(ind) if n > ind[0]), 0)
            if k and all(n > ind[0] for n in ind[k:]):
                e['dr'], e['cr'] = [l.strip() for l in ls[:k]], [l.strip() for l in ls[k:]]


def lift_desc(rows):
    """說明折行落在分錄欄（「…履約保證金(」「品)或保固期滿…」在借字欄位上）：分錄欄首個借貸行之前、與借貸行對齊的行歸說明。"""
    for e in rows:
        c = e.get('cols')
        if not (c and e.get('desc')):
            continue
        ls = c[0].split('\n')
        k = next((i for i, l in enumerate(ls) if re.search(DR + '|' + CR, l)), 0)
        ind = len(ls[k]) - len(ls[k].lstrip()) if k else 0
        if k and all(l.strip() and abs(len(l) - len(l.lstrip()) - ind) <= 2 and not re.search(DR + '|' + CR, l)
                     and not re.fullmatch(r'[(（]?[\d一二三四五六七八九十]+[)）.、]?', l.strip()) for l in ls[:k]) \
                and not e['desc'].rstrip().endswith((':', '：')):   # 「…之處理:」後的「署本部:」是步驟標題   # 分錄欄重複的例次「(4)」不是說明
            e['desc'] += ''.join(l.strip() for l in ls[:k]); c[0] = '\n'.join(ls[k:])


def fold_parents(rows):
    """沒有分錄的母項（「1. 收到學雜費收入」）後面接從 1 起編的子項 → 母項併入子項的 ctx。"""
    out, i = [], 0
    while i < len(rows):
        e, nx = rows[i], rows[i + 1] if i + 1 < len(rows) else None
        one = lambda x: re.sub(r'[.、]', '', x['no']).lstrip('0') == '1'
        if nx and nx['src'] == e['src'] and one(nx) and not (e.get('dr') or e.get('cr')) \
                and not ''.join(e.get('cols') or []).strip():
            # 母項說明可能沒切出來（只在 text），取首行第一段（右側是備註欄）
            head = e.get('desc') or next((x for x in re.split(r'\s{2,}', e['text'].split('\n')[0]) if x.strip()), '')
            head, j, k = re.sub(r'^\s*' + re.escape(e['no']) + r'[.、]?\s*', '', head).strip(), i + 1, 1
            if '。' in head:   # 「調整增加滯納金時,則前項分錄借貸相反。」是一筆，不是標題
                out.append(e); i += 1
                continue
            fl = lambda x: re.sub(r'\s', '', x)
            if fl(e['text']).replace(fl(head), '', 1).lstrip(fl(e['no'])).strip('.、'):
                out.append(e)   # 母項帶備註（「辦理學雜費收款之過程…」）：保留，說明補上標題
                if not e.get('desc'):
                    e['desc'] = head
            head = f"{e['no']} {head}" if head and head not in (nx.get('ctx') or '') else ''
            while j < len(rows) and rows[j]['src'] == e['src'] and rows[j]['no'].strip('.、').lstrip('0') == str(k):
                rows[j]['ctx'] = ' > '.join(filter(None, [rows[j].get('ctx'), head])); j += 1; k += 1
            i += 1
            continue
        out.append(e); i += 1
    rows[:] = out


CJ = r'[\u4e00-\u9fff、()（）\-－—─]'


def tidy_acc(rows):
    """科目字樣整理：分散對齊的字間空白（「銀 行 存 款」）去掉；右側備註欄字接在科目後（「財產交易短絀 生短絀時」）
    而空白前那段是別筆用過的科目 → 只留科目。ponytail: 以全庫科目當字典，全庫沒出現過的科目不動。"""
    sp = lambda x: re.sub(rf'(?<={CJ}) +(?={CJ})', '', x) if len(re.findall(rf'(?={CJ} {CJ})', x)) >= 3 else x
    for e in rows:
        for s in ('dr', 'cr'):
            if e.get(s):
                e[s] = [sp(x) for x in e[s]]
    k = Counter(x for e in rows for s in ('dr', 'cr') for x in e.get(s) or [])
    for e in rows:
        for s in ('dr', 'cr'):
            L = e.get(s) or []
            for i, x in enumerate(L):
                h = re.split(r'\s+', x)[0]
                if h != x and len(h) >= 3 and not re.search(r'[X×x○]$', h) and not re.match(r'\s*[-－—─(（]', x[len(h):].lstrip()) and k[h] and re.search(r'[一-鿿]$', x):
                    L[i] = h
    for e in rows:   # 折行的括號註記接回上一科目（「業務成本與費用」「(相關科目)」）
        for s in ('dr', 'cr'):
            L, out = e.get(s) or [], []
            for x in L:
                if out and re.match(r'[(（]', x):
                    out[-1] += x
                else:
                    out.append(x)
            if L:
                e[s] = out


def join_wraps(rows):
    """折行斷成兩個的科目（「累計折舊-土地改良」「物」）：接起來的全名在別筆出現過才接。
    ponytail: 以全庫科目當字典；全庫只出現在折行處的科目接不回。"""
    while True:
        k = Counter(x for e in rows for s in ('dr', 'cr') for x in e.get(s) or [])
        seg = Counter(p for x in k.elements() for p in re.split(r'[-─－—]', x) if p)   # 科目的各段（「固定資產折舊」）
        segw = lambda x, y: (m := re.split(r'[-─－—]', x)[-1]) and (n_ := re.split(r'[-─－—]', y)[0]) \
            and seg[m + n_] >= 2 and seg[m + n_] > max(seg[m], seg[n_])   # 「…攤銷-固」「定資產折舊」
        n = 0
        for e in rows:
            for s in ('dr', 'cr'):
                L = e.get(s) or []
                i = 0
                while i < len(L) - 1:
                    j = L[i] + L[i + 1]
                    if k[j] and k[L[i]] <= 3 * k[j] or (L[i], L[i + 1]) in WRAP_PAIRS or std_wrap(L[i], L[i + 1]) or segw(L[i], L[i + 1]) \
                            or L[i].count('(') > L[i].count(')') and L[i + 1].count(')') > L[i + 1].count('(') \
                            or L[i].count('[') > L[i].count(']') \
                            or re.fullmatch(r'[(（][^()（）]*部分[)）]', L[i + 1]) and L[i].count('(') == L[i].count(')'):   # 科目下的括號註記「(以前年度應收款項高估部分)」   # 「…[××計畫-購置」「機械及設備/」…「置雜項設備]」   # 「…(資產」「明細科目)」
                        L[i:i + 2] = [j]; n += 1
                    i += 1
        if not n:
            for e in rows:   # 直書表頭「使用會計科目」的單字（特04-1）
                for s in ('dr', 'cr'):
                    if e.get(s):
                        e[s] = [x for x in e[s] if x not in ('使', '用', '使用')]
            for e in rows:   # 上標註記「註」黏在科目尾（特05-1「固定資產註」）：去掉後是別筆出現過的科目才去
                for s in ('dr', 'cr'):
                    if e.get(s):
                        e[s] = [x[:-1] if x.endswith('註') and k[x[:-1]] else x for x in e[s]]
            for e in rows:   # 沒接上的「備」是直書欄名殘字
                for s in ('dr', 'cr'):
                    if e.get(s) and '備' in e[s]:
                        e[s] = [x for x in e[s] if x != '備']
            return


OVERRIDES = json.loads((Path(__file__).parent / 'overrides.json').read_text(encoding='utf-8'))


def apply_overrides(rows):
    """版面無法以規則處理的少數例次（備註欄只隔一格又折行）：依原文人工校正的欄位。key 為該筆原文去空白的開頭。"""
    for o in OVERRIDES:
        hit = [e for e in rows if e['src'].startswith(o['src']) and e['no'] == o['no'] and re.sub(r'\s', '', e['text']).startswith(o['key']) and o.get('inctx', '') in e['ctx']]   # inctx：同文同號時以上層標題區分
        assert len(hit) == 1, (o['src'], o['no'], o['key'], len(hit))   # 原文改版就找不到，要重看
        hit[0].update({k: v for k, v in o.items() if k in ('desc', 'ctx', 'cols', 'dr', 'cr')})
        if 'newno' in o: hit[0]['no'] = o['newno']


def main(root):
    rows, counts, files, dates = [], Counter(), {}, {}
    root = Path(root)
    for p in sorted(root.rglob('*')):
        if p.suffix.lower() not in ('.pdf', '.doc', '.docx'):
            continue
        stem_for_meta = p.stem if not p.stem[:2].isdigit() else p.parent.name
        name = re.sub(r'-\d{7}$|(-核定)?[-，]提主計會議$', '', stem_for_meta)  # 分冊檔用資料夾名
        files.setdefault(name, []).append('accounting_docs/' + p.relative_to(root).as_posix())
        dates.setdefault(name, doc_date(stem_for_meta))
        its = table_entries(p) if p.stem in TABLE_FILES else indent_entries(p) if p.stem in INDENT_FILES \
            else grid_entries(p) if p.stem in GRID_FILES else inline_entries(p) if p.stem in INLINE_FILES \
            else extract(text_of(p))
        print(f'{len(its):4d}  {p.name}', file=sys.stderr)
        counts[name] += len(its)
        rows += [{'src': name, 'date': dates[name],
                  **it, **({'ocr': 1} if p.stem in OCR_PAGES else {})} for it in its]
    fill_unlabeled(rows); lift_desc(rows); fold_parents(rows); tidy_acc(rows); join_wraps(rows); clean_desc(rows)
    _w = [{'no': '15', 'desc': '呆帳之估列15', 'ctx': '', 'text': ''}]; clean_desc(_w); assert _w[0]['desc'] == '呆帳之估列', _w
    _o = [{'ctx': '貳 > 購置動產及設備○1 預付訂購 > ○ 提列準備金', 'text': ''}]; clean_desc(_o); assert _o[0]['ctx'] == '貳 > 購置動產及設備 > 提列準備金', _o
    _u = [{'ctx': '代管資產之處理五 > x', 'text': ''}]; clean_desc(_u); assert _u[0]['ctx'] == '代管資產之處理 > x', _u
    _t = [{'ctx': '貳 > 購置土地○1 預先支付土地款時:貸:銀行存款', 'text': ''}]; clean_desc(_t); assert _t[0]['ctx'] == '貳 > 購置土地', _t
    assert rows, f"{root} 抽不到分錄，不覆寫 entries.json"
    apply_overrides(rows)
    web = Path(__file__).resolve().parent.parent / 'web'
    body = json.dumps(rows, ensure_ascii=False)
    web.joinpath('entries.json').write_text(body, encoding='utf-8')
    meta = {
        'generated': date.today().isoformat(),
        'hash': hashlib.sha1(json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()[:12],
        'count': len(rows),
        'sources': dict(sorted(counts.items())),
        'no_entries': sorted(name for name, n in counts.items() if not n),
        'files': dict(sorted(files.items())),
        'dates': dict(sorted(dates.items())),
    }
    web.joinpath('entries_meta.json').write_text(
        json.dumps(meta, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(len(rows), 'entries', file=sys.stderr)


if __name__ == '__main__':
    v = [{'dr': ['銀 行 存 款', '財產交易短絀 生短絀時', '累計折舊-XX 設備', '備抵呆帳 — 應收帳款']}, {'cr': ['財產交易短絀']}]
    w = [{'dr': ['業務成本與費用', '(相關科目)']}]; tidy_acc(w); assert w[0]['dr'] == ['業務成本與費用(相關科目)'], w
    tidy_acc(v); assert v[0]['dr'] == ['銀行存款', '財產交易短絀', '累計折舊-XX 設備', '備抵呆帳 — 應收帳款'], v
    t = [{'dr': ['累計折舊-土地改良', '物']}, {'dr': ['累計折舊-土地改良物']}, {'cr': ['存入保證金', '應付代收款']}]
    u = [{'desc': '收到利息   收入傳票收到'}]; clean_desc(u); assert u[0]['desc'] == '收到利息收到'
    assert std_wrap('管理費用及總務費用-退', '休及卹償金') and not std_wrap('銀行存款', '應付費用')
    v = [{'cols': ['在製品\n進項稅額\n 銀行存款']}]; fill_unlabeled(v); assert v[0]['cr'] == ['銀行存款'] and len(v[0]['dr']) == 2
    w = [{'desc': '退還保留款(', 'cols': ['品)或保固金(品)\n借:銀行存款']}]; lift_desc(w); assert w[0]['desc'] == '退還保留款(品)或保固金(品)' and w[0]['cols'][0] == '借:銀行存款', w
    t.append({'cr': ['設備(資產', '明細科目)'], 'x': ['資產[購置', '機械/', '設備]'], 'dr': ['攤銷-固', '定資產折舊', '固定資產折舊-x', '固定資產折舊']}); join_wraps(t); assert t[-1]['dr'][0] == '攤銷-固定資產折舊' and t[-1]['cr'] == ['設備(資產明細科目)'], t[-1]
    t.append({'dr': ['資產[購置', '機械/', '設備]', '存入保證金註', '其他支出', '(以前年度低估', '部分)']}); join_wraps(t); assert t[-1]['dr'] == ['資產[購置機械/設備]', '存入保證金', '其他支出(以前年度低估部分)'], t[-1]
    assert t[0]['dr'] == ['累計折舊-土地改良物'] and len(t[2]['cr']) == 2
    assert END.match('附錄六附件') and not END.match('   如附錄五附件)')
    assert is_hdr('交 易 事 項          帳 務 處 理    備註') and is_hdr('   借     貸') and PAGE.fullmatch('    –119–') and ITEM.match('五    應收款項') and ITEM.match('(3-2a) 分配後') and is_hdr('  交易事項   會計分錄   記帳憑證') and is_hdr('會 計 科 目  預 算 科 目') and is_hdr('例次       會計項目           會計科目           預算科目') and not is_hdr('   科目') and not is_hdr('不作分錄')
    r = split_cols('1  投資時   借:應收股利        分錄轉帳傳票\n           貸:投資收益\n         借:銀行存款        收入傳票\n           貸:應收股利', '1')
    assert r['cols'][1].split() == ['分錄轉帳傳票', '收入傳票'] and r['cols'][1].count('\n') == 2 and r['dr'] == ['應收股利', '銀行存款'], r
    r = split_cols('  3   政府撥入收入。                 借:銀行存款                      借:銀行存款\n                          貸:公庫撥款收入                     貸:公庫撥款收入', '3')
    assert r['cols'][0].split()[-1] == '貸:公庫撥款收入' and r['cr'] == ['公庫撥款收入'], r
    assert [mark_type(x) for x in ('一、', '一', '(一)', '(1)', '1', '1.')] == ['cn、', 'cn', 'pc', 'pn', 'n', 'n.']
    assert END.match('            附錄 4    會計簿籍之格式(示範)') and FORM.match('格式 1')
    assert sides('減借:資產\n  貸:累積賸餘') == (['資產'], ['累積賸餘'])
    assert sides('(1)借:庫存現金\n 貸:收入') == (['庫存現金'], ['收入'])
    assert label({'no': '3', 'lines': ['3.   推廣教育計畫', '     ○收到各種']}) == '推廣教育計畫○收到各種'
    assert is_hdr('例 交 易 事 項        記 帳 憑 證          帳 務 處 理   備       註')
    assert label({'no': '(二)', 'lines': ['(二)   保險費開單數之調整:']}) == '保險費開單數之調整:'
    assert sides('借:銀行存款\n  應收利息\n 貸:利息收入      備註') == (['銀行存款', '應收利息'], ['利息收入'])
    assert not re.search(CR, '應不予核貸:') and not re.search(DR, '借保人因解散') and re.search(DR, '(借)應收保費') and re.search(DR, '貸    應收帳款'.replace('貸', '借'))
    assert gutters(['1.  現銷    銀行存款', '          製成品']) == [4, 10]
    assert doc_date('特03-1 新住民發展基金會計制度-1091229') == '109.12.29' and doc_date('作03-1 x，提主計會議') == '提主計會議版'
    r = split_cols('  3 收到利息收入        借：銀行存款      借：銀行存款\n                   貸：應收利息      貸：應收利息', '3')
    assert r['desc'] == '收到利息收入' and len(r['cols']) == 2 and r['cols'][0].startswith('借：銀行存款'), r
    assert ITEM.match('  3 收到利息收入  借：銀行存款') and ITEM.match(' （1）   收到') and ITEM.match('一 收到總預算') and not ITEM.match('一般') and not ITEM.match('   95')
    u = [{'no': '7', 'desc': '購置固定資7 產、7 無形6月7日', 'src': ''}, {'no': '(6)', 'desc': '②委辦相 ②關費用調 (6)撥使', 'src': ''}, {'no': '1', 'desc': '上述結案支出類 說 明傳 借 或現轉 註:交易事項所使用之會計科目,應依實際。 (1)會計科目 會 計 事 項', 'src': '作03-1 國軍生產及服務作業基金會計制度'}]; clean_desc(u); assert [x['desc'] for x in u] == ['購置固定資產、無形6月7日', '②委辦相關費用調撥', '上述結案'], u
    u = [{'no': '1', 'desc': '每 月 及 年 度 BOT 之 X'}]; clean_desc(u); assert u[0]['desc'] == '每月及年度 BOT 之 X', u
    assert sides('借:應收票據\n     貸:暫收款\n票據兌現時\n借:銀行存款\n     貸:應收票據') == (['應收票據', '銀行存款'], ['暫收款', '應收票據'])
    assert sides('借:資產科目\n                      ,應依該等交易所適用之企業會\n  貸:遞延收入\n借:××收入\n             本期短絀') == (['資產科目', '××收入', '本期短絀'], ['遞延收入'])
    main(sys.argv[1])
