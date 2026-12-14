/* 會計制度分錄釋例 — Application Logic */

const $ = id => document.getElementById(id);
const esc = s => s.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const flat = s => s.replace(/\s+/g, '');
const KIND = [
  ['作', '作業基金'],
  ['特', '特別收入基金'],
  ['營', '營業基金'],
  ['債', '債務基金'],
  ['信', '信託基金'],
];
const CAP = 300;
const SKELETON = '<div class="skeleton" aria-hidden="true">' +
  '<div class="skel-card"></div><div class="skel-card"></div><div class="skel-card"></div></div>';
let rows = [];
let allAccounts = new Set();
let activeKind = '';
let activeCtx = '';
let limit = CAP;
let meta = null;
let loading = false;
let recent = [];

function loadRecent() {
  try { recent = JSON.parse(localStorage.getItem('entriesRecent')) || []; } catch { recent = []; }
}
function rememberSrc(s) {
  if (!s) return;
  recent = [s, ...recent.filter(x => x !== s)].slice(0, 6);
  try { localStorage.setItem('entriesRecent', JSON.stringify(recent)); } catch {}
}

function renderMeta() {
  const el = $('meta');
  if (!el) return;
  const n = rows.length.toLocaleString();
  const docs = new Set(rows.map(r => r.src)).size;
  el.textContent = [
    meta?.generated ? `資料更新：${meta.generated}` : '',
    `${docs} 個制度檔・${n} 筆`,
    meta?.no_entries?.length ? `另有 ${meta.no_entries.length} 個制度檔沒有分錄內容` : '',
  ].filter(Boolean).join('・');
}

async function fetchJson(url, fresh) {
  const get = (u, opt) => fetch(u, opt).then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); });
  if (fresh) return get(`${url}?fresh=${Date.now()}`, { cache: 'no-store' });
  try {
    return await get(url);
  } catch {
    return await get(`${url}?fresh=${Date.now()}`, { cache: 'no-store' });
  }
}

async function loadEntries(fresh = false) {
  if (loading) return;
  loading = true;
  $('out').setAttribute('aria-busy', 'true');
  $('out').innerHTML = SKELETON + '<p class="empty-state">資料載入中…</p>';
  try {
    const [data, m] = await Promise.all([
      fetchJson('entries.json', fresh),
      fetchJson('entries_meta.json', fresh).catch(() => null),
    ]);
    meta = m;
    rows = data.map(r => ({
      ...r,
      hay: flat(r.src + r.ctx + r.text),
      drf: flat((r.dr || []).join('')),
      crf: flat((r.cr || []).join('')),
      topCtx: r.ctx ? r.ctx.split(' > ')[0] : '',
    }));
    allAccounts = new Set(rows.flatMap(r => [...(r.dr || []), ...(r.cr || [])]));
    loadRecent();
    const dates = Object.fromEntries(rows.map(r => [r.src, r.date]));
    $('src').length = 1;
    Object.keys(dates).sort().forEach(s => {
      const label = prettySrc(s).full;
      $('src').add(new Option(dates[s] ? `${label}（${dates[s]}）` : label, s));
    });
    renderMeta();
    fromHash();
  } catch (e) {
    console.error('loadEntries failed:', e);
    $('out').innerHTML = `<p class="empty-state">無法載入分錄資料，請檢查網路後重試。<br>` +
      `<small style="color:var(--faint)">${esc(String(e?.message || e))}</small><br>` +
      `<button type="button" class="back-btn" id="retry-load" style="margin-top:8px">重試</button></p>`;
  } finally {
    loading = false;
    $('out').setAttribute('aria-busy', 'false');
  }
}
loadEntries();

function checkDataUpdate() {
  if (!meta?.hash) return;
  fetch('entries_meta.json?fresh=1', { cache: 'no-store' })
    .then(r => (r.ok ? r.json() : null))
    .then(m => { if (m?.hash && m.hash !== meta.hash) $('upd').hidden = false; })
    .catch(() => {});
}
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') checkDataUpdate();
});

function fromHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  $('q').value = p.get('q') || '';
  $('src').value = p.get('src') || '';
  activeKind = p.get('kind') || '';
  activeCtx = p.get('ctx') || '';
  $('q-clear').hidden = !$('q').value;
  limit = CAP;
  if ($('src').value) rememberSrc($('src').value);
  render();
}

function go(push) {
  const params = new URLSearchParams();
  if ($('q').value) params.set('q', $('q').value);
  if ($('src').value) params.set('src', $('src').value);
  if (activeKind && !$('src').value) params.set('kind', activeKind);
  if (activeCtx && $('src').value) params.set('ctx', activeCtx);
  const s = params.toString();
  const h = s ? '#' + s : '';
  if (h !== location.hash) history[push ? 'pushState' : 'replaceState'](null, '', h || location.pathname + location.search);
  $('q-clear').hidden = !$('q').value;
  limit = CAP;
  if ($('src').value) rememberSrc($('src').value);
  render();
}
addEventListener('popstate', fromHash);

// 支援：借:xxx、貸:xxx、科目:xxx、-排除、a|b（或）
function parse(q) {
  return q.trim().split(/\s+/).filter(Boolean).map(raw => {
    const neg = raw.startsWith('-') && raw.length > 1;
    const t = neg ? raw.slice(1) : raw;
    const m = t.match(/^(借|貸|科目)[:：](.+)$/);
    const side = m ? (m[1] === '借' ? 'drf' : m[1] === '貸' ? 'crf' : 'acc') : 'hay';
    const alts = (m ? m[2] : t).split('|').map(flat).filter(Boolean);
    return { neg, side, alts };
  }).filter(x => x.alts.length);
}

function matchRow(r, terms) {
  return terms.every(({ neg, side, alts }) => {
    const ok = side === 'acc'
      ? alts.some(w => r.drf.includes(w) || r.crf.includes(w))
      : alts.some(w => r[side].includes(w));
    return neg ? !ok : ok;
  });
}

function splitSrcName(s) {
  const i = s.indexOf(' ');
  return i > 0 ? [s.slice(0, i), s.slice(i + 1)] : ['', s];
}

function docLinks(src, compact) {
  const fs = meta?.files?.[src];
  if (!fs?.length) return '';
  return fs.map(p => {
    const href = p.split('/').map(encodeURIComponent).join('/');
    const base = p.split('/').pop();
    const ext = base.slice(base.lastIndexOf('.') + 1).toUpperCase();
    const label = fs.length > 1
      ? base.replace(/\.[^.]+$/, '').replace(/^\d+\s*/, '')
      : (compact ? `原檔 (${ext})` : `下載原檔 (${ext})`);
    return `<a class="doc-dl" href="${href}" target="_blank" rel="noopener" download="${esc(base)}" title="下載 ${esc(base)}">${esc(label)}</a>`;
  }).join('');
}

function prettySrc(s) {
  const [code, title] = splitSrcName(s);
  const t = title.replace(/附錄(\d*)交易事項分錄釋例$/, (_, n) => `（附錄${n} 分錄釋例）`)
    .replace(/附錄$/, '（附錄）');
  return { code, title: t, full: [code, t].filter(Boolean).join(' ') };
}

function formatEntry(s, hl, accounts) {
  const accSpan = (text, html) =>
    `<span class="acc" role="button" tabindex="0" data-acc="${esc(text)}" title="點擊反查此科目" aria-label="反查科目：${esc(text)}">${html}</span>`;
  return s.split('\n').map(line => {
    const m = line.match(/^(\s*[(（]?)(借或貸|借|貸)([)）]?\s*[:：]?\s*)(\S.*)$/);
    if (!m) {
      const t = line.trim();
      return accounts?.has(t) ? accSpan(t, hl(line)) : hl(line);
    }
    const [, lead, lab, sep, rest] = m;
    const cls = lab === '貸' ? 'cr' : 'dr';
    const sp = rest.search(/\s{2,}/);
    const accPart = sp > 0 ? rest.slice(0, sp) : rest;
    const tail = sp > 0 ? rest.slice(sp) : '';
    const cleanAcc = accPart.replace(/\s+\S*傳票.*$/, '').replace(/\s+同左$/, '').trim();
    const accHtml = cleanAcc.length >= 2 && !/^[(（]?不[做作]/.test(cleanAcc)
      ? accSpan(cleanAcc, hl(accPart))
      : hl(accPart);
    return `${esc(lead)}<span class="${cls}">${esc(lab)}</span>${esc(sep)}${accHtml}${hl(tail)}`;
  }).join('\n');
}

const ENTRY_LAB_RE = /^\s*((?:[\u2460-\u2473]|[(（]\d+[)）])\s*)?(?:[(（](借|貸)[)）]|(借或貸|借|貸)(?:\s*[:：]|\s+))\s*(\S.*)$/;

function renderEntryCol(s, hl, accounts) {
  const rawLines = s.split('\n');
  if (!rawLines.some(l => ENTRY_LAB_RE.test(l))) {
    return `<pre>${formatEntry(s, hl, accounts)}</pre>`;
  }
  const accSpan = (text, html) =>
    `<span class="acc" role="button" tabindex="0" data-acc="${esc(text)}" title="點擊反查此科目" aria-label="反查科目：${esc(text)}">${html}</span>`;
  const accList = accounts ? [...accounts] : [];
  const items = [];
  let curSide = null;

  for (const raw of rawLines) {
    const t = raw.trim();
    if (!t) continue;
    const m = raw.match(ENTRY_LAB_RE);
    if (m) {
      const prefix = (m[1] || '').trim();
      const lab = m[2] || m[3];
      const rest = m[4].trim();
      const sp = rest.search(/\s{2,}/);
      const text = sp > 0 ? rest.slice(0, sp) : rest;
      const tail = sp > 0 ? rest.slice(sp).trim() : '';
      curSide = lab === '貸' ? 'cr' : 'dr';
      items.push({ type: lab === '借或貸' ? 'both' : curSide, prefix, lab, text, tail });
      continue;
    }
    const isNote = t === '或' || /[:：]$/.test(t) || /^[(（]?不[做作]/.test(t) || /^註[:：]/.test(t) ||
      (/^[(（]/.test(t) && /[，,。]/.test(t));
    if (isNote || !curSide) {
      items.push({ type: 'note', text: t });
      if (t === '或' || /[:：]$/.test(t)) curSide = null;
      continue;
    }
    const sp = t.search(/\s{2,}/);
    const part = sp > 0 ? t.slice(0, sp) : t;
    const tail = sp > 0 ? t.slice(sp).trim() : '';
    const prev = items[items.length - 1];
    if (prev && prev.type !== 'note' && !prev.tail) {
      const joined = prev.text + part;
      const known = accounts?.has(joined) || allAccounts.has(joined) || accList.some(a => a.startsWith(joined));
      const unclosed = (prev.text.split('(').length > prev.text.split(')').length) ||
        (prev.text.split('（').length > prev.text.split('）').length) ||
        (prev.text.split('[').length > prev.text.split(']').length);
      const dangling = /[-─－—/、]$/.test(prev.text) || /^[)）\]]/.test(part) ||
        (part.length === 1 && /[\u4e00-\u9fff]/.test(part));
      if (known || unclosed || dangling) {
        prev.text = joined;
        if (tail) prev.tail = tail;
        continue;
      }
    }
    items.push({ type: curSide, prefix: '', lab: '', text: part, tail });
  }

  return `<div class="entry-lines">` + items.map(it => {
    if (it.type === 'note') return `<div class="el-note">${hl(it.text)}</div>`;
    const cls = it.type === 'cr' ? 'el el-cr' : 'el el-dr';
    const labCls = it.type === 'cr' ? 'cr' : 'dr';
    const labHtml = it.lab
      ? `<span class="el-lab">${it.prefix ? esc(it.prefix) : ''}<span class="${labCls}">${esc(it.lab)}</span>：</span>`
      : `<span class="el-lab" aria-hidden="true"></span>`;
    const cleanAcc = it.text.replace(/\s+\S*傳票.*$/, '').replace(/\s+同左$/, '').trim();
    const txtHtml = cleanAcc.length >= 2 && !/^[(（]?不[做作]/.test(cleanAcc)
      ? accSpan(cleanAcc, hl(it.text))
      : hl(it.text);
    const remHtml = it.tail ? `<span class="el-rem">${hl(it.tail)}</span>` : '';
    return `<div class="${cls}">${labHtml}<span class="el-txt">${txtHtml}${remHtml}</span></div>`;
  }).join('') + `</div>`;
}

function render() {
  const terms = parse($('q').value);
  const src = $('src').value;
  if (!terms.length && !src) return overview();

  const baseHits = rows.filter(r => (!src || r.src === src) && matchRow(r, terms));

  let filterBar = '';
  let hits = baseHits;
  if (!src) {
    const kCounts = Object.fromEntries(KIND.map(([k]) => [k, baseHits.filter(r => r.src.startsWith(k)).length]));
    const activeKinds = KIND.filter(([k]) => kCounts[k] > 0);
    if (activeKind && !kCounts[activeKind]) activeKind = '';
    if (activeKinds.length > 1) {
      filterBar = `<div class="filter-tabs" role="group" aria-label="基金類別篩選">` +
        `<button type="button" class="filter-btn" data-kind="" aria-pressed="${!activeKind}">全部<span>${baseHits.length}</span></button>` +
        activeKinds.map(([k, label]) =>
          `<button type="button" class="filter-btn" data-kind="${k}" aria-pressed="${activeKind === k}">${label}<span>${kCounts[k]}</span></button>`
        ).join('') + `</div>`;
    }
    if (activeKind) hits = baseHits.filter(r => r.src.startsWith(activeKind));
  } else {
    const ctxOrder = [];
    const ctxCounts = {};
    for (const r of baseHits) {
      if (!r.topCtx) continue;
      if (!(r.topCtx in ctxCounts)) ctxOrder.push(r.topCtx);
      ctxCounts[r.topCtx] = (ctxCounts[r.topCtx] || 0) + 1;
    }
    if (activeCtx && !ctxCounts[activeCtx]) activeCtx = '';
    if (ctxOrder.length >= 2 && ctxOrder.length <= 16) {
      filterBar = `<div class="filter-tabs" role="group" aria-label="章節大類篩選">` +
        `<button type="button" class="filter-btn" data-ctx="" aria-pressed="${!activeCtx}">全部<span>${baseHits.length}</span></button>` +
        ctxOrder.map(c =>
          `<button type="button" class="filter-btn" data-ctx="${esc(c)}" title="${esc(c)}" aria-pressed="${activeCtx === c}">${esc(c)}<span>${ctxCounts[c]}</span></button>`
        ).join('') + `</div>`;
    }
    if (activeCtx) hits = baseHits.filter(r => r.topCtx === activeCtx);
  }

  $('n').textContent = `${hits.length.toLocaleString()} 筆`;

  const words = terms.filter(x => !x.neg).flatMap(x => x.alts);
  const re = words.length
    ? new RegExp(words.map(t => [...t].map(c => c.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s*')).join('|'), 'g')
    : null;
  const hl = s => {
    if (!re) return esc(s);
    let out = '', last = 0;
    for (const m of s.matchAll(re)) {
      out += esc(s.slice(last, m.index)) + `<mark>${esc(m[0])}</mark>`;
      last = m.index + m[0].length;
    }
    return out + esc(s.slice(last));
  };

  const shown = hits.slice(0, limit);
  const grpCounts = {};
  for (const r of shown) grpCounts[r.src] = (grpCounts[r.src] || 0) + 1;
  const multiGrp = !src && Object.keys(grpCounts).length > 1;

  const bar = `<div class="view-bar">
    <button type="button" class="back-btn" id="back-ov">← 全部會計制度</button>
    <div class="view-bar-right">${multiGrp ? '<button type="button" class="text-btn" id="toggle-all" data-collapsed="0">全部收合</button>' : ''}</div>
  </div>${filterBar}`;

  if (!hits.length) {
    $('out').innerHTML = bar + '<p class="empty-state">查無符合的分錄釋例。<br><button type="button" class="back-btn" id="reset" style="margin-top:8px">清除搜尋條件</button></p>';
    return;
  }

  const wide = Math.max(1, ...shown.map(r => (r.cols?.[0]?.trim() ? r.cols.length : 1)));
  const colName = vals => {
    const s = vals.join(' ');
    if (/傳\s*票/.test(s)) return '記帳憑證';
    if (/預\s*算/.test(s)) return '預算科目';
    if (/備\s*註|說\s*明/.test(s)) return '備註';
    return '其他欄位';
  };
  const extraHeads = Array.from({ length: wide - 1 }, (_, i) =>
    `<th scope="col">${colName(shown.map(r => r.cols?.[0]?.trim() ? (r.cols[i + 1] || '') : ''))}</th>`).join('');
  let html = bar + `<table class="ent${wide === 1 ? ' single-col' : ''}"><thead><tr><th scope="col">項次</th><th scope="col">交易事項</th><th scope="col">會計分錄</th>${extraHeads}</tr></thead><tbody>`;
  let last = '';
  let grpIdx = -1;
  shown.forEach((r, idx) => {
    if (r.src !== last) {
      last = r.src;
      grpIdx++;
      const dateStr = r.date ? ((/^\d/.test(r.date) ? '核定 ' : '') + r.date) : '';
      const ocrStr = r.ocr ? '・掃描檔 OCR，請對照原檔' : '';
      const metaStr = [dateStr + ocrStr, multiGrp ? `${grpCounts[r.src]} 筆` : ''].filter(Boolean).join('・');
      const srcLabel = prettySrc(r.src).full;
      const dl = docLinks(r.src, false);
      html += `<tr class="grp" data-grp="${grpIdx}"><th colspan="${2 + wide}"><div class="grp-row">` +
        (multiGrp
          ? `<button type="button" class="grp-toggle" data-toggle-grp="${grpIdx}" aria-expanded="true"><span class="grp-caret">▾</span><span>${esc(srcLabel)}${metaStr ? `<span class="grp-meta">${esc(metaStr)}</span>` : ''}</span></button>` +
            `<span class="grp-actions">${dl}<button type="button" class="grp-focus" data-focus-src="${esc(r.src)}">只看此制度</button></span>`
          : `<span>${esc(srcLabel)}${metaStr ? `<span class="grp-meta">${esc(metaStr)}</span>` : ''}</span>${dl ? `<span class="grp-actions">${dl}</span>` : ''}`) +
        `</div></th></tr>`;
    }
    const ctx = r.ctx ? `<span class="ctx">${hl(r.ctx)}</span>` : '';
    if (r.cols?.[0]?.trim()) {
      html += `<tr data-grp-row="${grpIdx}">
        <td class="no">${esc(r.no)}</td>
        <td class="desc">${ctx}${hl(r.desc || '')}<div class="row-actions"><details class="raw"><summary>檢視原文</summary><pre>${formatEntry(r.text, hl)}</pre></details><button type="button" class="copy-btn" data-copy="${idx}">複製分錄</button></div></td>
        <td class="entry-cell">${renderEntryCol(r.cols[0] || '', hl, new Set([...(r.dr || []), ...(r.cr || [])]))}</td>` +
        Array.from({ length: wide - 1 }, (_, i) => {
          const val = r.cols[i + 1];
          return `<td class="${val ? 'extra-cell' : 'empty'}">${val ? renderEntryCol(val, hl) : ''}</td>`;
        }).join('') + `</tr>`;
    } else {
      html += `<tr data-grp-row="${grpIdx}">
        <td class="no">${esc(r.no)}</td>
        <td class="desc">${ctx}</td>
        <td class="entry-cell" colspan="${wide}"><pre>${formatEntry(r.text, hl)}</pre></td>
      </tr>`;
    }
  });
  html += '</tbody></table>' +
    (shown.length < hits.length
      ? `<p class="cap-note">顯示 ${shown.length.toLocaleString()}／${hits.length.toLocaleString()} 筆　<button type="button" class="back-btn" id="more">顯示更多</button></p>`
      : '');
  $('out').innerHTML = html;
  $('out')._shown = shown;
}

function overview() {
  const by = {};
  for (const r of rows) (by[r.src] ??= { date: r.date, n: 0, ocr: r.ocr }).n++;
  for (const s of meta?.no_entries || []) {
    if (!by[s]) by[s] = { date: meta?.dates?.[s] || '', n: 0, ocr: 0 };
  }
  const names = Object.keys(by).sort();
  const withEntries = names.filter(s => by[s].n > 0).length;
  $('n').textContent = `${withEntries} 制度・${rows.length.toLocaleString()} 筆`;

  const counts = Object.fromEntries(KIND.map(([k]) => [k, names.filter(s => s.startsWith(k)).length]));
  const kindTabs = `<div class="filter-tabs" role="group" aria-label="基金類別篩選">` +
    `<button type="button" class="filter-btn" data-kind="" aria-pressed="${!activeKind}">全部<span>${names.length}</span></button>` +
    KIND.map(([k, label]) => counts[k]
      ? `<button type="button" class="filter-btn" data-kind="${k}" aria-pressed="${activeKind === k}">${label}<span>${counts[k]}</span></button>`
      : '').join('') +
    `</div>`;

  const sections = KIND
    .filter(([k]) => !activeKind || activeKind === k)
    .map(([k, label]) => {
      const list = names.filter(s => s.startsWith(k));
      if (!list.length) return '';
      return `<section class="ov-section"><h2>${label}<span>${list.length}</span></h2><table class="ov"><tbody>` +
        list.map(s => {
          const { code, title } = prettySrc(s);
          const dateTxt = by[s].date ? ((/^\d/.test(by[s].date) ? '核定 ' : '') + esc(by[s].date)) : '—';
          const titleHtml = by[s].n > 0
            ? `<a href="#src=${encodeURIComponent(s)}" data-src="${esc(s)}">${code ? `<span class="ov-code">${esc(code)}</span>` : ''}${esc(title)}</a>`
            : `<span class="ov-plain">${code ? `<span class="ov-code">${esc(code)}</span>` : ''}${esc(title)}</span>`;
          return `<tr>
            <td>${titleHtml}${by[s].ocr ? '<span class="ov-note">OCR</span>' : ''}</td>
            <td class="ov-date">${dateTxt}</td>
            <td class="ov-num">${by[s].n > 0 ? `${by[s].n} 筆` : '無分錄'}</td>
            <td class="ov-dl">${docLinks(s, true)}</td>
          </tr>`;
        }).join('') + `</tbody></table></section>`;
    }).join('');

  const recentNames = recent.filter(x => by[x]).slice(0, 6);
  const recentBar = recentNames.length
    ? `<div class="recent-bar"><span>最近查看</span>` + recentNames.map(s => {
        const { code, title } = prettySrc(s);
        return `<a href="#src=${encodeURIComponent(s)}" data-src="${esc(s)}">${esc(code ? `${code} ${title}` : title)}</a>`;
      }).join('') + `</div>`
    : '';
  const missing = (meta?.no_entries || []).map(s => prettySrc(s).code).filter(Boolean);
  const noNote = missing.length
    ? `<p class="cap-note">註：${missing.join('、')} 等 ${missing.length} 個制度檔沒有分錄內容，已於上表標註「無分錄」並提供原檔下載。</p>`
    : '';

  $('out').innerHTML = recentBar + kindTabs + sections + noNote;
}

$('out').addEventListener('click', e => {
  const srcLink = e.target.closest('[data-src]');
  if (srcLink) {
    e.preventDefault();
    $('src').value = srcLink.dataset.src;
    activeCtx = '';
    go(true);
    scrollTo(0, 0);
    return;
  }
  const focusSrc = e.target.closest('[data-focus-src]');
  if (focusSrc) {
    $('src').value = focusSrc.dataset.focusSrc;
    activeKind = '';
    activeCtx = '';
    go(true);
    scrollTo(0, 0);
    return;
  }
  const kindBtn = e.target.closest('[data-kind]');
  if (kindBtn) {
    activeKind = kindBtn.dataset.kind;
    go(false);
    return;
  }
  const ctxBtn = e.target.closest('[data-ctx]');
  if (ctxBtn) {
    activeCtx = ctxBtn.dataset.ctx;
    go(false);
    return;
  }
  if (e.target.closest('#back-ov')) {
    $('q').value = '';
    $('src').value = '';
    activeKind = '';
    activeCtx = '';
    go(true);
    scrollTo(0, 0);
    return;
  }
  const accEl = e.target.closest('[data-acc]');
  if (accEl) {
    $('src').value = '';
    activeKind = '';
    activeCtx = '';
    $('q').value = `科目:${accEl.dataset.acc}`;
    go(true);
    scrollTo(0, 0);
    return;
  }
  if (e.target.closest('#more')) {
    limit += CAP;
    render();
    return;
  }
  if (e.target.closest('#reset')) {
    $('q').value = '';
    $('src').value = '';
    activeKind = '';
    activeCtx = '';
    go(true);
    return;
  }
  if (e.target.closest('#retry-load')) {
    loadEntries(true);
    return;
  }
  const grpBtn = e.target.closest('[data-toggle-grp]');
  if (grpBtn) {
    const id = grpBtn.dataset.toggleGrp;
    const hdr = grpBtn.closest('tr.grp');
    const collapsed = hdr.classList.toggle('collapsed');
    grpBtn.setAttribute('aria-expanded', String(!collapsed));
    document.querySelectorAll(`tr[data-grp-row="${id}"]`).forEach(tr => tr.classList.toggle('grp-hidden', collapsed));
    return;
  }
  const toggleAll = e.target.closest('#toggle-all');
  if (toggleAll) {
    const collapse = toggleAll.dataset.collapsed === '0';
    toggleAll.dataset.collapsed = collapse ? '1' : '0';
    toggleAll.textContent = collapse ? '全部展開' : '全部收合';
    document.querySelectorAll('tr.grp').forEach(tr => {
      tr.classList.toggle('collapsed', collapse);
      tr.querySelector('.grp-toggle')?.setAttribute('aria-expanded', String(!collapse));
    });
    document.querySelectorAll('tr[data-grp-row]').forEach(tr => tr.classList.toggle('grp-hidden', collapse));
    return;
  }
  const copyBtn = e.target.closest('[data-copy]');
  if (copyBtn) {
    const r = $('out')._shown?.[Number(copyBtn.dataset.copy)];
    if (!r) return;
    const head = r.src + (r.date ? `（${r.date}）` : '');
    const text = [head, r.ctx, `${r.no} ${r.desc || ''}`.trim(), ...(r.cols || [r.text])].filter(Boolean).join('\n');
    navigator.clipboard?.writeText(text).then(() => {
      copyBtn.textContent = '已複製';
      copyBtn.classList.add('copied');
      setTimeout(() => { copyBtn.textContent = '複製分錄'; copyBtn.classList.remove('copied'); }, 1500);
    });
  }
});

let timer;
$('q').addEventListener('input', () => {
  $('q-clear').hidden = !$('q').value;
  clearTimeout(timer);
  timer = setTimeout(() => go(false), 150);
});
$('q-clear').addEventListener('click', () => {
  $('q').value = '';
  go(false);
  $('q').focus();
});
$('src').addEventListener('change', () => {
  activeKind = '';
  activeCtx = '';
  go(true);
});
$('upd').addEventListener('click', e => {
  if (e.target.closest('#upd-reload')) location.reload();
});

document.addEventListener('keydown', e => {
  const acc = e.target.closest?.('[data-acc]');
  if (acc && (e.key === 'Enter' || e.key === ' ')) {
    e.preventDefault();
    acc.click();
  } else if (e.key === '/' && document.activeElement !== $('q') && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName)) {
    e.preventDefault();
    $('q').focus();
    $('q').select();
  } else if (e.key === 'Escape' && document.activeElement === $('q')) {
    if ($('q').value) { $('q').value = ''; go(false); }
    else $('q').blur();
  }
});

const toTop = $('to-top');
addEventListener('scroll', () => { toTop.style.display = scrollY > 400 ? 'inline-flex' : 'none'; }, { passive: true });
toTop.addEventListener('click', () => scrollTo({ top: 0, behavior: 'smooth' }));

navigator.serviceWorker?.addEventListener('message', e => {
  if (e.data === 'app-updated') $('upd').hidden = false;
});
navigator.serviceWorker?.register('sw.js').catch(() => {});
