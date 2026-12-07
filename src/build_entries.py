"""抽取各會計制度「交易事項分錄釋例」→ web/entries.json（每筆 = 一個項次的原始版面文字）。

用法: python3 src/build_entries.py "<會計制度(全) 資料夾>"
ponytail: 不拆借/貸欄位，保留 pdftotext -layout 原文；各制度表格版面差異大，拆欄位要逐格式寫規則。
"""
import json, re, subprocess, sys, tempfile, unicodedata
from pathlib import Path

HEAD = re.compile(r'分\s*錄\s*釋\s*例\s*$')   # 標題列以「釋例」結尾（目錄列後面有 …… 頁碼）
# 行首編號：1、（一）、(1)、一、 ；ponytail: 不還原階層，每個編號一筆
ITEM = re.compile(r'^\s{0,8}(\d{1,3}(?=\s|[.、])|[（(]\s*[\d一二三四五六七八九十]+\s*[）)]|[一二三四五六七八九十]+、)')
END = re.compile(r'^\s*附\s*錄\s*([一二三四五六七八九十\d]+)\s*([、､：:].*)?$|^\s*(柒|捌|玖|拾)、')


def text_of(p: Path) -> str:
    if p.suffix != '.pdf':  # Word 表格轉純文字會一格一行，先轉 PDF 保留版面
        out = Path(tempfile.mkdtemp())
        subprocess.run(['soffice', '--headless', '--convert-to', 'pdf', '--outdir', str(out), str(p)], capture_output=True)
        p = out / (p.stem + '.pdf')
    return subprocess.run(['pdftotext', '-layout', str(p), '-'], capture_output=True, text=True).stdout


def extract(txt: str):
    lines = unicodedata.normalize('NFKC', txt).replace('\f', '\n').splitlines()  # PDF 常用 CJK 相容字
    # 標題是短行；排除本文「…格式、會計科目及交易事項分錄釋例，如為…」之類提及
    heads = [i for i, l in enumerate(lines) if (HEAD.search(l) and len(l.strip()) <= 40
             and not re.search(r'[,，。]', l)) or l.strip().startswith('為應不同觀點')]
    if not heads:
        return []
    # 取第一個有實質分錄的標題段（頁首重複的標題留在段內）
    best = []
    for h in heads:
        seg = []
        lab = re.findall(r'附\s*錄\s*([一二三四五六七八九十\d]+)', ' '.join(lines[max(0, h - 2):h + 1]))
        for l in lines[h + 1:]:
            m = END.match(l)
            if m and not (lab and m[1] == lab[-1]):   # 同一附錄的頁首重複標題不算結束
                break
            seg.append(l)
        if sum('借' in l for l in seg) >= 3:
            best = seg
            break
    items, cur, ctx = [], None, {}
    for l in best:
        if re.fullmatch(r'\s*\d{1,4}\s*', l):   # 頁碼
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
    out = []
    for it in items:
        body = '\n'.join(it['lines']).rstrip()
        body = re.sub(r'\n(\s*\n)+', '\n', body)
        if re.search(r'借|轉帳|傳票|分錄', body):   # 只留有分錄內容者（國軍用科目代號欄，無「借」字）
            out.append({'no': it['no'], 'ctx': it['ctx'], 'text': body})
    return out


def main(root):
    rows = []
    for p in sorted(Path(root).rglob('*')):
        if p.suffix.lower() not in ('.pdf', '.doc', '.docx'):
            continue
        name = re.sub(r'-\d{7}$|，提主計會議$', '', p.stem)
        its = extract(text_of(p))
        print(f'{len(its):4d}  {p.name}', file=sys.stderr)
        rows += [{'src': name, **it} for it in its]
    Path(__file__).resolve().parent.parent.joinpath('web/entries.json').write_text(
        json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    print(len(rows), 'entries', file=sys.stderr)


if __name__ == '__main__':
    assert ITEM.match('  3 收到利息收入  借：銀行存款') and ITEM.match(' （1）   收到') and not ITEM.match('   95')
    main(sys.argv[1])
