/* 회사 요약자료(A4) — 2026-12-27 사용자 요청 시안. 회사 JSON(data/c/*.json)만으로 만들며 추정값을 넣지 않는다.
   buildBrief(d, {photos:[{src,cap}], photoSrc, seg:{unit,cols,rows,src}, date}) → 인쇄용 HTML 문서 문자열 */
(function (root) {
  const E = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  let DV = 1e8, FX = null;   // 외화 공시사는 백만 단위 외화로 표시(사이트 화면과 같음)
  const UW = () => FX ? '백만 ' + FX : '억원';
  const krw = f => { const a = DV, b = FX; DV = 1e8; FX = null; try { return f(); } finally { DV = a; FX = b; } };
  const N = v => v == null ? 'N/A' : (x => x === 0 ? '-' : x < 0 ? '(' + Math.abs(x).toLocaleString('ko-KR') + ')' : x.toLocaleString('ko-KR'))(Math.round(v / DV));
  const P1 = v => v == null ? 'N/A' : (v < 0 ? '(' + Math.abs(v).toFixed(1) + ')' : v.toFixed(1));
  const X2 = v => v == null ? 'N/A' : v.toFixed(1) + 'x';
  const W = v => { if (v == null) return '-'; const n = Math.round(Math.abs(v) / DV), s = v < 0 ? '−' : ''; if (FX) return s + n.toLocaleString('ko-KR') + ' ' + UW(); if (n < 10000) return s + n.toLocaleString('ko-KR') + '억원'; const j = Math.floor(n / 10000), e = n % 10000; return s + j.toLocaleString('ko-KR') + '조' + (e ? ' ' + e.toLocaleString('ko-KR') + '억원' : '원'); };
  const cut = (t, n) => { t = String(t || '').trim(); if (t.length <= n) return t; const k = t.slice(0, n); const p = Math.max(k.lastIndexOf('. '), k.lastIndexOf('다.'), k.lastIndexOf('음.')); return p > n * 0.5 ? k.slice(0, p + (k[p] === '.' ? 1 : 2)) : k + '…'; };
  const DT = v => { v = String(v || ''); return /^\d{8}$/.test(v) ? `${v.slice(0, 4)}-${v.slice(4, 6)}-${v.slice(6)}` : v; };
  /* AI 문장의 '790,572백만원(약 79,057억)' 같은 괄호 환산을 원문 금액으로 다시 계산 */
  const UF = t => String(t || '').replace(/([\d,]{4,})\s*(백만원|천원)\s*\((약\s*)?([\d,.]+)\s*억(원)?\)/g, (m, a, u, y, b, w) => { const v = Number(a.replace(/,/g, '')) * (u === '백만원' ? 1e6 : 1e3) / 1e8, o = Number(b.replace(/,/g, '')); return Math.abs(v - o) <= Math.max(1, v * .01) ? m : `${a}${u}(약 ${Math.round(v).toLocaleString('ko-KR')}억${w || ''})`; });
  const neg = v => v != null && v < 0 ? ' class="neg"' : '';
  const FS = { CFS: '연결', OFS: '별도' };

  const CSS = `@page{size:A4;margin:13mm 12mm 14mm}
*{box-sizing:border-box;-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;background:#fff;color:#16181d;font:9.6pt/1.5 "Malgun Gothic","Apple SD Gothic Neo","Noto Sans KR","Noto Sans CJK KR",sans-serif}
.doc{max-width:186mm;margin:0 auto}
header{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:2.2pt solid #1b2b45;padding-bottom:2.5mm;margin-bottom:3.5mm}
h1{font-size:19pt;line-height:1.15;margin:0;color:#1b2b45}header .r{text-align:right;font-size:8pt;color:#50586a;line-height:1.45}header .s{font-size:8.6pt;color:#50586a;margin-top:1mm}
h2.pb,h3.pb{margin-top:0}h2{font-size:12pt;margin:6mm 0 2mm;padding-left:2.4mm;border-left:3.2pt solid #1b2b45;line-height:1.25;color:#1b2b45;break-after:avoid}
h3{font-size:9.8pt;margin:3.4mm 0 1.2mm;break-after:avoid}h3 small,h2 small{font-weight:400;font-size:8pt;color:#5a6272;margin-left:1.5mm}
p{margin:0 0 1.6mm}.key{display:grid;grid-template-columns:repeat(5,1fr);border:.6pt solid #aeb6c4;margin-bottom:3mm}.key div{padding:1.8mm 2.2mm;border-right:.6pt solid #d4d9e2}.key div:last-child{border:0}
.key b{display:block;font-size:12.5pt;line-height:1.25;color:#1b2b45;white-space:nowrap}.key span{font-size:7.8pt;color:#5a6272}.key .bad b{color:#b3261e}
table{width:100%;border-collapse:collapse;font-size:8.4pt;line-height:1.36;border-top:1pt solid #1b2b45;border-bottom:.8pt solid #1b2b45}
th{background:#e4e7ed;font-weight:700;padding:.9mm 1.5mm;text-align:center;border-bottom:.6pt solid #9aa3b3}td{padding:.75mm 1.5mm;border-bottom:.4pt solid #d8dce4;vertical-align:top}
tr{break-inside:avoid}td.n,th.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}td.l{white-space:nowrap}.neg{color:#b3261e}
tr.t td{font-weight:700;background:#f1f3f7}tr.g td{font-weight:700}td.i{padding-left:4mm}td.i2{padding-left:7mm;color:#4a5160}tr.h td{background:#e4e7ed;font-weight:700}
.kv th{width:20mm;text-align:left;white-space:nowrap}.kv td{width:73mm}.pl{table-layout:fixed;font-size:8.2pt}.pl td{padding:.5mm 1.5mm}.pl tr.r td{color:#5a6272}.pl tr.hd th{padding:.6mm 1.5mm;border-top:.6pt solid #9aa3b3}.pl tr.hd th:first-child{text-align:left}.two{display:grid;grid-template-columns:1fr 1fr;gap:4mm;align-items:start}
.cur{background:#f7f3e6}.src{font-size:7.6pt;color:#5a6272;line-height:1.4;margin-top:1mm}.ph{display:grid;grid-template-columns:repeat(4,1fr);gap:2.5mm;margin:1.5mm 0}
.ph figure{margin:0;break-inside:avoid}.ph .im{height:30mm;border:.5pt solid #cfd5df;background:#f5f6f8;display:flex;align-items:center;justify-content:center;overflow:hidden}.ph img{max-width:100%;max-height:100%;object-fit:contain}.ph .cv img{width:100%;height:100%;object-fit:cover}
.ph figcaption{font-size:7.8pt;text-align:center;margin-top:.8mm;line-height:1.3}ul{margin:0;padding-left:4.2mm}li{margin-bottom:.9mm}
.ib{gap:3.5mm}.ib table{font-size:7.8pt;line-height:1.22}.ib td{padding:.42mm 1.2mm}.ib th{padding:.6mm 1.2mm;vertical-align:middle;line-height:1.15}.ib th small{font-weight:400}.ib .nm{width:31mm;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.ib .i .nm{width:28.2mm}.ib .i2 .nm{width:25.2mm}.sm{font-size:7.8pt}.sm th,.sm td{padding:.6mm 1.1mm}.key small{display:block;font-size:7.6pt;color:#5a6272;white-space:nowrap}
.bz td:first-child{width:29mm;text-align:left!important;background:#f1f3f7}.bz td:first-child small{display:block;font-weight:400;font-size:7pt;color:#5a6272}.mu{color:#5a6272}.nt td:first-child{white-space:nowrap;text-align:center;font-weight:700}.sv-bad{color:#b3261e}.sv-warn{color:#9a5b00}.sv-info,.sv-fact{color:#3a5a8a}.sv-good{color:#1f6b45}
svg{display:block;width:100%;height:auto;border:.5pt solid #d4d9e2}.pb{break-before:page}footer{margin-top:5mm;border-top:.6pt solid #aeb6c4;padding-top:1.5mm;font-size:7.6pt;color:#5a6272;line-height:1.45}
.bar{position:sticky;top:0;z-index:2;background:#1b2b45;padding:8px;text-align:center}.bar button{font:700 14px inherit;font-family:inherit;padding:8px 20px;border:0;border-radius:6px;background:#fff;color:#1b2b45;cursor:pointer}@media print{.bar{display:none}}
@media screen{h2.pb{margin-top:9mm}h3.pb{margin-top:6mm}body{background:#dfe3ea}.doc{background:#fff;padding:13mm 12mm;margin:16px auto;max-width:210mm;box-shadow:0 1px 6px rgba(0,0,0,.18)}}
td,th{word-break:keep-all;overflow-wrap:break-word}
@media screen and (max-width:720px){.doc{padding:18px 12px;margin:0;box-shadow:none}body{background:#fff;-webkit-text-size-adjust:100%}.two{grid-template-columns:minmax(0,1fr)}.key{grid-template-columns:repeat(2,minmax(0,1fr))}.ph{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.ph .im{height:130px}.doc table:not(.pl):not(.kv){display:block;overflow-x:auto;-webkit-overflow-scrolling:touch}.doc table:not(.pl):not(.kv) tbody{display:table;width:100%}.pl{font-size:7.6pt}.pl td,.pl th{padding:3px 4px}.pl th.n{white-space:normal}header{display:block}header .r{text-align:left;margin-top:6px}.kv,.kv tbody,.kv tr{display:block}.kv tr{display:grid;grid-template-columns:74px minmax(0,1fr)}.kv th,.kv td{width:auto}.nt td:first-child{white-space:normal;min-width:62px}.sg td:first-child{min-width:52px}}`;

  const tick = m => { const p = Math.pow(10, Math.floor(Math.log10(m || 1))); return [1, 2, 2.5, 5, 10].map(k => k * p).find(k => k >= m) || m; };

  /* 매출액·영업이익·EBITDA 숫자 표(별도·연결). 2026-12-27 사용자 요청으로 막대그래프 없이 표만 */
  function tblPL(sets) {
    const lab = [...new Set(sets.flatMap(x => x.rows.map(r => r.label)))].sort(), n = lab.length;
    const cell = v => v == null ? '<td class="n">N/A</td>' : `<td class="n${v < 0 ? ' neg' : ''}">${N(v)}</td>`, pct = (a, b) => a == null || !b ? '<td class="n">N/A</td>' : `<td class="n${a < 0 ? ' neg' : ''}">${a < 0 ? '(' + (-a / b * 100).toFixed(1) + ')' : (a / b * 100).toFixed(1)}</td>`;
    const tb = S => { const M = lab.map(l => S.rows.find(r => r.label === l) || {}), row = (t, f, c) => `<tr class="${c}"><td>${t}</td>${M.map(f).join('')}</tr>`;
      return `<tr class="hd"><th>${S.name} (${UW()})</th>${lab.map(l => `<th class="n">${E(l)}</th>`).join('')}</tr>` + row('매출액', r => cell(r.rev), 'g') + row('영업이익', r => cell(r.op), 'g') + row('영업이익률(%)', r => pct(r.op, r.rev), 'r') + row('EBITDA', r => cell(r.eb), 'g') + row('EBITDA 마진(%)', r => pct(r.eb, r.rev), 'r'); };
    return `<table class="pl"><colgroup><col style="width:22%">${lab.map(() => `<col style="width:${78 / n}%">`).join('')}</colgroup>${sets.map(tb).join('')}</table>`;
  }
  /* 차입금 추이: 유동·비유동 누적 막대 + 순차입금 */
  function chartDebt(cols) {
    const w = 700, h = 200, T = 30, B = 24, L = 10, R = 10, n = cols.length, gw = (w - L - R) / n, base = h - B;
    const cur = c => Object.values(c.k).reduce((a, k) => a + (k['유동'] || 0), 0), mx = Math.max(...cols.map(c => c.total || 0), 1), H = base - T - 16;
    let g = `<svg viewBox="0 0 ${w} ${h}" font-family="inherit" font-size="11"><rect x="12" y="8" width="9" height="9" fill="#c2703d"/><text x="25" y="16.5" fill="#3b4353">유동(1년 내)</text><rect x="106" y="8" width="9" height="9" fill="#33507d"/><text x="119" y="16.5" fill="#3b4353">비유동</text><text x="176" y="16.5" fill="#3b4353">막대 위 = 총차입금, 옆 = 유동 비중 (${UW()})</text><line x1="${L}" x2="${w - R}" y1="${base}" y2="${base}" stroke="#8b94a5"/>`;
    cols.forEach((c, i) => {
      const x = L + i * gw + gw / 2, bw = Math.min(gw * .34, 70), a = cur(c), t = c.total || 0, h1 = a / mx * H, h2 = (t - a) / mx * H;
      g += `<rect x="${x - bw / 2}" y="${base - h1}" width="${bw}" height="${h1}" fill="#c2703d"/><rect x="${x - bw / 2}" y="${base - h1 - h2}" width="${bw}" height="${h2}" fill="#33507d"/><text x="${x}" y="${base - h1 - h2 - 5}" text-anchor="middle" font-weight="700" fill="#16181d">${N(t)}</text>${t ? `<text x="${x + bw / 2 + 5}" y="${base - Math.max(h1 / 2, 6) + 4}" fill="#a5562a">${Math.round(a / t * 100)}%</text>` : ''}<text x="${x}" y="${h - 8}" text-anchor="middle" fill="#3b4353">${E(c.label)}</text>`;
    });
    return g + '</svg>';
  }

  function ibk(d, fs) {
    const X = (d.ibk_fin || {})[fs]; if (!X) return '';
    const C = X.cols, B = X.base, G = X.groups, last = C.length - 1;
    const th = `<tr><th>구분</th>${C.map((c, i) => `<th class="n${i === last ? ' cur' : ''}">${E(c.label)}${c.kind !== 'annual' ? '<br><small>누적</small>' : ''}</th>`).join('')}</tr>`;
    const tr = (l, v, c, f, td) => !v || v.every(x => x == null) ? '' : `<tr class="${c || ''}"><td class="${td || ''}"><div class="nm">${l}</div></td>${v.map(x => `<td class="n${x < 0 ? ' neg' : ''}">${(f || N)(x)}</td>`).join('')}</tr>`;
    const it = g => ((G[g] || {}).items || []).slice(0, 4).map(x => tr(E(x.nm), x.v, '', null, x.lv === 2 ? 'i2' : 'i')).join('');
    const pc = (a, b) => a.map((x, i) => x != null && b[i] ? x / b[i] * 100 : null), dv = (a, b) => a.map((x, i) => x != null && b[i] ? x / b[i] : null);
    const nd = B.borrowings.map((v, i) => v != null && B.cash && B.cash[i] != null ? v - B.cash[i] : null), isA = C.map(c => c.kind === 'annual');
    const ndE = (d.kpi[fs] || []).map(r => r.nd_ebitda);
    const bs = th + (X.nocur ? tr('자산총계', B.total_assets, 't') + it('ta') + tr('부채총계', B.total_liab, 't') + it('tl')
      : tr('자산총계', B.total_assets, 't') + tr('유동자산', G.ca.total, 'g') + it('ca') + tr('비유동자산', G.nca.total, 'g') + it('nca') + tr('부채총계', B.total_liab, 't') + tr('유동부채', G.cl.total, 'g') + it('cl') + tr('비유동부채', G.ncl.total, 'g') + it('ncl'))
      + tr('총차입금', B.borrowings, 't') + tr('자본총계', B.equity, 't') + tr('자본금', B.capital, '', null, 'i');
    const is = th + tr('매출액', B.revenue, 't') + tr('영업이익', B.op_income, 'g') + tr('EBITDA', B.ebitda) + tr('이자비용', B.int_exp) + tr('당기순이익', B.net_income) + tr('영업활동현금흐름', B.cfo)
      + `<tr class="h"><td colspan="${C.length + 1}">차입 부담</td></tr>` + tr('현금및현금성자산', B.cash) + tr('순차입금', nd) + tr('차입금의존도(%)', pc(B.borrowings, B.total_assets), '', P1) + tr('EBITDA/이자비용', dv(B.ebitda, B.int_exp), '', X2) + tr('순차입금/EBITDA', ndE.length === C.length ? ndE : null, '', X2)
      + `<tr class="h"><td colspan="${C.length + 1}">수익성·안정성 (%)</td></tr>` + tr('영업이익률', pc(B.op_income, B.revenue), '', P1) + tr('EBITDA 마진', pc(B.ebitda, B.revenue), '', P1) + (G.ca ? tr('유동비율', pc(G.ca.total || [], (G.cl || {}).total || []), '', P1) : '') + tr('부채비율', pc(B.total_liab, B.equity), '', P1);
    return `<h3>${FS[fs]} 기준 <small>단위 ${UW()}, 음수 ( )</small></h3><div class="two ib"><table>${bs}</table><table>${is}</table></div>`;
  }

  function mezz(d) {
    const mo = d.mezz_out || [], mi = d.mezz_issue || [], ps = d.price_summary || {}, evs = d.mezz_events || [], today = new Date().toISOString().slice(0, 10);
    const tmOf = t => { const m = String(t || '').match(/(\d+)\s*회|^(\d+)$/); return m ? (m[1] || m[2]) : null; };
    if (!mo.length) { const ck = d.mezz_chk; return `<p>${ck && ck.report_nm && !/^정기보고서 없음/.test(ck.report_nm) ? `미상환 메자닌 없음 (${E(String(ck.report_nm).replace(/#v\d+$/, ''))}까지 점검)` : '정기보고서가 없거나 점검 전이라 미상환 여부를 확인하지 못함 — 회사 제공 자료로 확인 필요'}</p>`; }
    const NOW = d.mezz_now, cur = o => NOW ? o.cur_amt : o.remndr_amt;   // 2026-12-30 오늘 기준 잔액(보고서 뒤 취득·전환·재매각 공시 반영)
    const rows = mo.map(o => { const tm = tmOf(o.name), i = mi.find(z => z.kind === o.kind && tm && tmOf(z.tm) === tm) || {}; const rp = evs.find(e => String(e.round) === tm && e.kind === '리픽싱' && e.price), pr = (rp && rp.price) || o.cv_prc || i.cv_prc; const gap = pr && ps.close && o.kind !== 'EB' && !o.issuer ? (ps.close / pr - 1) * 100 : null; const c0 = cur(o), gone = c0 != null && c0 < 1e6 && o.kind !== '종류주식'; const stk = gone ? null : o.remndr_stock && o.remndr_amt && c0 != null ? o.remndr_stock * Math.min(1, c0 / o.remndr_amt) : o.remndr_stock || i.stock_cnt, dil = ps.shares_out && stk && !o.issuer ? stk / ps.shares_out * 100 : null;
      return `<tr><td>${E(o.kind)}${tm ? ' ' + tm + '회' : ''}${o.issuer ? `<br><small>종속회사 ${E(o.issuer)}</small>` : ''}</td><td>${E(o.isu_dd || i.pymd || '-')}</td><td>${E(i.mtd || o.exprd_dd || '-')}</td><td class="n">${N(o.face_amt || i.face_amt || null)}</td><td class="n"><b>${o.kind === '종류주식' ? '자본' : c0 == null ? (/납입 예정/.test(o.name || '') ? '납입 예정' : '미기재') : gone ? '0' : N(c0)}</b>${NOW && o.cur_tag ? `<br><small>${E(o.cur_tag.replace('(결정 공시 기준)', ''))} ${E(o.cur_dt || '')}</small>` : ''}${NOW && o.cur_chk ? '<br><small>확인 필요</small>' : ''}</td><td class="n">${pr ? Math.round(pr).toLocaleString('ko-KR') : '-'}</td><td class="n${gap < 0 ? ' neg' : ''}">${gap == null ? '-' : (gap > 0 ? '+' : '') + gap.toFixed(0) + '%'}</td><td>${E(i.put_dt || '-')}${i.put_dt && i.put_dt <= today ? '<br><small>행사 가능</small>' : ''}</td><td class="n">${dil == null ? '-' : dil.toFixed(1) + '%'}</td></tr>`; }).join('');
    const tot = mo.filter(r => r.kind !== '종류주식' && !r.issuer).reduce((a, r) => a + (cur(r) || 0), 0);
    const st = mo.filter(r => r.kind !== '종류주식' && r.issuer).reduce((a, r) => a + (r.remndr_amt || 0), 0);
    return `<p>미상환 사채 잔액 ${tot || !st ? `<b>${W(tot)}</b>` : '<b>회사 발행분 없음</b>'}${st ? `, 종속회사 발행분 <b>${W(st)}</b>` : ''}${ps.mcap && tot ? ` (시가총액 대비 ${(tot / ps.mcap * 100).toFixed(0)}%)` : ''} · 현재가 ${ps.close ? Math.round(ps.close).toLocaleString('ko-KR') + '원 (' + E(ps.asof) + ')' : '-'}</p><table><tr><th>구분</th><th>발행일</th><th>만기</th><th class="n">발행액(억)</th><th class="n">잔액(억)</th><th class="n">전환·행사가(원)</th><th class="n">현재가 대비</th><th>조기상환청구</th><th class="n">희석률</th></tr>${rows}</table><div class="src">잔액은 ${E((mo[0].report_nm || '').replace(/#v\d+$/, ''))} 기준${NOW ? `에 이후 취득·전환 공시를 반영(${E(NOW.asof)} 현재)` : ''}.${NOW && NOW.chk >= 1e6 ? ` 이 중 ${W(NOW.chk)}은 공시만으로 확정되지 않아 회사 확인이 필요함.` : ''} 현재가 대비가 음수면 주가가 전환가보다 낮아 전환보다 상환 요구 가능성이 큼. EB와 종속회사 발행분은 대상 주식이 달라 비교하지 않음.</div>`;
  }

  function cont(d) {
    const RP = ((d.review_points || {}).points || []).filter(p => /우발|보증|약정|담보|소송|PF/.test((p.tag || '') + (p.basis || ''))), NR = ((d.notes_raw || {}).sections || []).filter(s => /우발|약정|보증|담보/.test(s.t || ''));
    let h = '';
    if (RP.length) h += `<table class="nt"><tr><th style="width:17mm">구분</th><th>내용</th><th style="width:34mm">근거</th></tr>${RP.slice(0, 7).map(p => `<tr><td class="sv-${p.severity === 'red' ? 'bad' : p.severity === 'amber' ? 'warn' : 'info'}">${E(p.tag)}</td><td>${E(UF(p.text))}</td><td>${E(p.basis || '')}</td></tr>`).join('')}</table>`;
    const U = { 1: '원', 1000: '천원', 1000000: '백만원', 100000000: '억원' }, isN = c => /^\(?-?[\d,.]+\)?%?$/.test(String(c).trim()), has = (R, w) => w.test(R.map(r => r.join(' ')).join(' '));
    const table = (t, u, head, body) => `<h3>${E(t)} <small>주석 원문, 단위 ${U[u] || '원'}</small></h3><table class="sm"><tr>${head.map(c => `<th>${E(c)}</th>`).join('')}</tr>${body.slice(0, 12).map(r => `<tr class="${/합계$|^총계$|^계$/.test(String(r[0]).trim()) ? 't' : ''}">${r.map(c => `<td class="${isN(c) || c === '-' ? 'n' : ''}">${E(cut(c, 46))}</td>`).join('')}</tr>`).join('')}</table>${body.length > 12 ? `<div class="src">이하 ${body.length - 12}행 생략 — 원문 주석 참조</div>` : ''}`;
    const PF = ['구분', '종류', '보증한도', '보증금액', '대출잔액', '3개월 이내', '3~6개월', '6~12개월', '1~2년', '2~3년', '3년 초과'], done = new Set(); let n = 0;
    for (const sec of NR.filter(x => x.fs !== 'OFS')) { let title = '', prev = false;
      for (const b of sec.blocks || []) { if (n >= 4) break; if (!b.tbl) continue; const R = b.tbl.rows.map(r => r.map(c => c == null ? '' : String(c))), first = (R[0] || []).find(x => x) || '';
        if (R.length <= 2 && Math.max(...R.map(r => r.length)) <= 2) { if (/^전기말/.test(first)) prev = true; else if (first && !/^\(|기준일/.test(first)) { title = first; prev = R.some(r => /^전기말/.test(r[0])); } continue; }
        if (prev || /제공받은/.test(title)) continue; const w = Math.max(...R.map(r => r.length));
        if (has(R.slice(0, 4), /보증한도/) && has(R.slice(0, 5), /대출잔액/) && has(R.slice(0, 5), /만기/)) {   // 금감원 표준 'PF 종합요약표' — 숫자 9칸이 고정 순서
          let g = ''; const body = []; for (const r of R) { const k = r.length - 9; if (k < 1 || !r.slice(k).every(c => isN(c) || c === '-')) continue; const lb = r.slice(0, k).filter(x => x); if (lb.length > 1) g = lb[0]; else if (!/브릿지|본PF/.test(lb[0] || '')) g = lb[0] || g; const kind = lb.length > 1 ? lb[1] : /브릿지|본PF/.test(lb[0] || '') ? lb[0] : '계'; if (r.slice(k).some(c => /[1-9]/.test(c))) body.push([g, kind, ...r.slice(k).map(c => c === '0' ? '-' : c)]); }
          const key = 'PF' + title; if (body.length && !done.has(key) && ![...done].some(x => /^PF/.test(x) && /연결기업분/.test(title))) { done.add(key); n++; h += table(title || sec.t, b.tbl.unit, PF, body); } continue; }
        const hi = R.findIndex(r => r.length === w && r.filter(x => x).length >= w - 2 && !r.some(c => isN(c) && c.length > 3)); if (hi < 0 || hi > 4 || w > 9 || w < 3) continue;
        const head = R[hi]; if (!/(보증금액|보증한도|소송가액|소송건수|담보설정)/.test(head.join(' ') + ' ' + (/제공한|채무보증/.test(title) ? R.map(r => r[0]).join(' ') : ''))) continue;
        const raw = R.slice(hi + 1), full = raw.filter(r => r.length === w), ty = head.map((_, i) => full.length ? full.filter(r => isN(r[i])).length / full.length : 0);
        const pad = r => { let best = w - r.length, bs = -1; for (let k = w - r.length; k >= 0; k--) { const sc = r.reduce((m, c, i) => m + (c === '' || c === '-' ? 0 : isN(c) ? ty[k + i] : 1 - ty[k + i]), 0); if (sc > bs + 1e-9) { bs = sc; best = k; } } return [...Array(best).fill(''), ...r, ...Array(w - r.length - best).fill('')]; };   // 병합 셀로 짧아진 행은 숫자·글자 열이 맞는 자리에 놓음
        const body = raw.map(pad), drop = head.map((c, i) => !c && i < w - 1 && body.every(r => !r[i] || /(종류|유형|분류)$/.test(r[i]))), f = r => r.filter((_, i) => !drop[i]); const key = title + head.join(); if (done.has(key)) continue; done.add(key); n++; h += table(title || sec.t, b.tbl.unit, f(head).map(c => c || '구분'), body.map(f)); } }
    return h || '<p>최신 정기보고서 주석에서 지급보증·우발채무 내용을 확인하지 못함 — 감사보고서 주석 또는 회사 제공 자료로 확인 필요</p>';
  }

  function buildBrief(d, o) {
    o = o || {}; const c = d.company, ps = d.price_summary || {}, sh = d.shareholders || {}, a = (d.audit || [])[0], s = (b0 => b0 && b0._kind === 'combined' ? b0 : (d.rating_summary && d.rating_summary.summary) || b0 || {})((d.business || {}).summary), rt = d.rating_cur;
    const bx = d.brief || {}; if (!o.photos && (bx.photos || []).length) o = { ...o, photos: bx.photos, photoSrc: `출처: ${(d.company || {}).corp_name} 홈페이지(${bx.host})` };
    if (!o.seg && bx.seg) { const g = bx.seg, it = g.rows.some(r => r.item), f1 = v => v == null ? 'N/A' : v === 0 ? '-' : (v < 0 ? '(' : '') + Math.round(Math.abs(v)).toLocaleString('ko-KR') + (v < 0 ? ')' : ''), pc1 = v => v == null || !g.total[0] ? '-' : (v / g.total[0] * 100).toFixed(1) + '%', ys = g.years.map((_, i) => i).reverse(); let last = null;
      o = { ...o, seg: { lab: it ? 2 : 1, note: `${g.basis === 'CFS' ? '연결' : '별도'}, 억원 · ${g.year} 사업보고서`, cols: ['부문', ...(it ? ['품목'] : []), ...ys.map(i => g.years[i]), `비중(${g.years[0]})`], rows: [...g.rows.map(r => { const same = it && r.seg === last; last = r.seg; return [same ? '' : r.seg, ...(it ? [r.item] : []), ...ys.map(i => f1(r.v[i])), pc1(r.v[0])]; }), ['합계', ...(it ? [''] : []), ...ys.map(i => f1(g.total[i])), '100.0%']] } }; }
    FX = d.currency && d.currency !== 'KRW' ? d.currency : null; DV = FX ? 1e6 : 1e8;
    const K = d.kpi || {}, base = K.OFS && K.OFS.length ? 'OFS' : 'CFS', FL = [base, base === 'OFS' ? 'CFS' : null].filter(f => f && (d.ibk_fin || {})[f]);
    const o2 = base === 'OFS' ? K.CFS || [] : [], La = o2.filter(r => r.kind === 'annual').slice(-1)[0] || {}, Za = o2[o2.length - 1] || {}, sub = t => o2.length ? `<small>연결 ${t}</small>` : '', kr = K[base] || [], ann = kr.filter(r => r.kind === 'annual'), L = ann[ann.length - 1] || {}, Z = kr[kr.length - 1] || {};
    const unl = c.market === 'UNLISTED', date = o.date || new Date().toLocaleDateString('sv');
    const trend = f => { const A = ((d.annual5 || {})[f] || ((K[f] || []).filter(r => r.kind === 'annual'))).map(r => ({ label: r.bsns_year, rev: r.revenue, op: r.op_income, eb: r.ebitda })); const q = (K[f] || []).slice(-1)[0]; if (q && q.kind === 'interim') A.push({ label: q.label + ' 누적', rev: q.revenue, op: q.op_income, eb: q.ebitda }); return A; };
    const kv = [['대표이사', c.ceo_nm], ['설립일', DT(c.est_dt)], [unl ? '상장 여부' : '상장일', unl ? '비상장' : DT(c.listed_dt)], ['결산월', c.acc_mt ? c.acc_mt + '월' : null], ['업종', s.industry || c.sector_krx], ['홈페이지', c.hm_url], ['본점', c.adres], ['감사의견', a ? `${a.bsns_year} ${a.adt_opinion || '-'} (${a.adtor || '-'})` : null], ['신용등급', rt ? `${rt.grade}${rt.outlook ? ' ' + rt.outlook : ''} (${rt.agency}, ${rt.disc_dt})` : '유효 공시등급 없음'], [unl ? '' : '시가총액', unl ? '' : `${krw(() => W(ps.mcap))} (${ps.asof || '-'})`]];
    let kvh = ''; for (let i = 0; i < kv.length; i += 2) kvh += `<tr>${[kv[i], kv[i + 1]].map(x => x && x[0] ? `<th>${x[0]}</th><td>${E(x[1] || '-')}</td>` : '<th></th><td></td>').join('')}</tr>`;
    const prod = [].concat(s.main_products || []).filter(p => p && p.name);
    let h = `<header><div><h1>${E(c.corp_name)}</h1><div class="s">${unl ? '비상장' : E(c.market) + ' ' + E(c.stock_code)} · ${E(c.sector_krx || '')}</div></div><div class="r">회사 요약자료<br>작성 ${E(date)}<br>기준 ${E(Z.label || L.bsns_year || '-')} ${FS[base]}</div></header>`;
    h += `<div class="key"><div><span>매출액 (${E(L.bsns_year || '-')})</span><b>${W(L.revenue)}</b>${sub(W(La.revenue))}</div><div class="${L.op_income < 0 ? 'bad' : ''}"><span>영업이익 (${E(L.bsns_year || '-')})</span><b>${W(L.op_income)}</b>${sub(W(La.op_income))}</div><div><span>총차입금 (${E(Z.label || '-')})</span><b>${W(Z.borrowings)}</b>${sub(W(Za.borrowings))}</div><div class="${Z.debt_ratio > 200 ? 'bad' : ''}"><span>부채비율 (${E(Z.label || '-')})</span><b>${Z.debt_ratio == null ? '-' : Z.debt_ratio.toFixed(0) + '%'}</b>${sub(Za.debt_ratio == null ? '-' : Za.debt_ratio.toFixed(0) + '%')}</div><div class="${Z.nd_ebitda > 6 ? 'bad' : ''}"><span>순차입금/EBITDA</span><b>${Z.net_borrowings < 0 ? '순현금' : Z.nd_ebitda == null ? 'N/A' : Z.nd_ebitda.toFixed(1) + '배'}</b>${sub(Za.net_borrowings < 0 ? '순현금' : Za.nd_ebitda == null ? 'N/A' : Za.nd_ebitda.toFixed(1) + '배')}</div></div>`;
    if (d.stale && (d.stale.fin || d.stale.notes)) h += `<div class="src" style="border:.6pt solid #b3261e;padding:1.5mm 2mm;margin-bottom:2mm;color:#16181d"><b style="color:#b3261e">최신 보고서 반영 전</b> · DART에 ${E(d.stale.report_nm || '')}가 있습니다. 이 자료의 ${d.stale.fin ? '재무·주석' : '주석(차입금·우발채무)'}은 그 이전 보고서 기준입니다.</div>`;
    h += `<h2>1. 회사 개요</h2><table class="kv">${kvh}</table>`;
    h += `<h2>2. 주주 현황 <small>${sh.year && (sh.top || []).length ? sh.year + ' 사업보고서' : ''}</small></h2>`;
    h += (sh.top || []).length ? `<table><tr><th>주주</th><th>관계</th><th class="n">주식수</th><th class="n">지분율</th></tr>${sh.top.map(r => `<tr><td>${E(r.nm)}</td><td>${E(r.relate)}</td><td class="n">${r.co == null ? '-' : Number(r.co).toLocaleString('ko-KR')}</td><td class="n">${r.rt == null ? '-' : r.rt.toFixed(2) + '%'}</td></tr>`).join('')}${sh.total ? `<tr class="t"><td colspan="2">최대주주 및 특수관계인 합계 (${sh.n}명)</td><td class="n">${sh.total.co == null ? '-' : Number(sh.total.co).toLocaleString('ko-KR')}</td><td class="n">${sh.total.rt == null ? '-' : Number(sh.total.rt).toFixed(2) + '%'}</td></tr>` : ''}${d.minor ? `<tr><td colspan="2">소액주주 (${Number(d.minor.shrholdr_co || 0).toLocaleString('ko-KR')}명)</td><td class="n">${Number(d.minor.hold_stock_co || 0).toLocaleString('ko-KR')}</td><td class="n">${d.minor.hold_stock_rate == null ? '-' : d.minor.hold_stock_rate + '%'}</td></tr>` : ''}</table>` : (() => { const seen = new Set(), R = (d.major_reports || []).filter(r => r.repror && r.stkrt != null && !seen.has(r.repror) && seen.add(r.repror) && r.stkrt >= 5).slice(0, 5);   // 사업보고서 주주표가 비면 5% 대량보유보고로 대신(출처를 밝힘)
      return R.length ? `<table><tr><th>보고자</th><th class="n">보유비율</th><th class="n">직전 대비</th><th>보고일</th><th>사유</th></tr>${R.map(r => `<tr><td>${E(r.repror)}</td><td class="n">${r.stkrt.toFixed(2)}%</td><td class="n">${r.stkrt_irds == null ? '-' : (r.stkrt_irds > 0 ? '+' : '') + r.stkrt_irds.toFixed(2) + '%p'}</td><td class="l">${E(r.rcept_dt)}</td><td>${E(cut(String(r.report_resn || '').replace(/\s+/g, ' '), 60))}</td></tr>`).join('')}</table><div class="src">사업보고서 주주표가 수집되지 않아 대량보유보고(5% 이상, 특별관계자 포함) 기준으로 표시</div>` : '<p>사업보고서 주주 정보 없음 — 감사보고서 주석 또는 주주명부로 확인 필요</p>'; })();
    /* 본문 「2. 사업내용」 표와 같은 항목·순서·근거 표시, 글 자르지 않음(2026-12-28 사용자 요청) */
    const cbR = s._kind === 'combined' && s._rating, rsR = !cbR && d.rating_summary && s === d.rating_summary.summary ? d.rating_summary : null, bR = d.business || {};
    const srcT = cbR ? `${cbR.agency} 신용평가서 ${cbR.disc_dt || ''} ${cbR.grade || ''} + ${bR.year || ''} 사업보고서` : rsR ? `${rsR.agency} 신용평가서 ${rsR.disc_dt || ''} ${rsR.grade || ''}` : bR.year ? `${bR.year} 사업보고서` : '';
    const hasP = prod.some(p => p.revenue_share_pct != null), prodT = prod.map(p => E(p.name) + (p.revenue_share_pct != null ? ` <b>${p.revenue_share_pct}%</b>` : !hasP && p.note ? ` <span class="mu">${E(p.note)}</span>` : '')).join(hasP ? ' · ' : ', ');
    const T3 = v => E([].concat(v || []).join(', ')), bl = [['업종', 'industry', T3(s.industry)], ['사업모델', 'business_model', T3(s.business_model)], ['주요 제품·매출비중', 'main_products', prodT], ['주요 고객', 'major_customers', T3(s.major_customers)], ['거래처 집중도', 'customer_concentration', T3(s.customer_concentration)], ['원재료·공급망', 'raw_material_supply', T3(s.raw_material_supply)], [s.competition ? '경쟁·시장지위' : '시장지위', 'competition', T3(s.competition || s.market_position)], ['생산·가동률', 'capacity_utilization', T3(s.capacity_utilization)], ['신규사업·투자', 'new_business', T3(s.new_business)], ['계열 지원', 'group_support', T3(s.group_support)], ['재무 평가 요지', 'key_financials_view', T3(s.key_financials_view)]].filter(x => x[2]);
    h += `<h2>3. 사업 내용 <small>${E(srcT)}</small></h2>`;
    if (bl.length) h += `<table class="nt bz">${bl.map(x => { const v = (s._src || {})[x[1]]; return `<tr><td>${x[0]}${v ? `<small>${E(v)}</small>` : ''}</td><td>${x[2]}</td></tr>`; }).join('')}</table>`;
    if ((o.photos || []).length) h += `<div class="phw"><h3>주요 제품·사업 <small>${E(o.photoSrc || '회사 홈페이지')}</small></h3><div class="ph">${o.photos.slice(0, 4).map(p => `<figure><div class="im${p.cover ? ' cv' : ''}"><img src="${E(p.src)}" alt="" onerror="const w=this.closest('.phw');this.closest('figure').remove();if(!w.querySelector('figure'))w.remove()"></div><figcaption>${E(p.cap)}</figcaption></figure>`).join('')}</div></div>`;
    const PS = [base, ...['OFS', 'CFS'].filter(f => f !== base)].map(f => ({ name: FS[f], rows: trend(f) })).filter(x => x.rows.length); if (PS.length) h += `<div style="break-inside:avoid"><h3>매출·수익 추이 <small>EBITDA = 영업이익 + 상각비</small></h3>${tblPL(PS)}</div>`;
    if (o.seg) h += `<h3>사업부문별 매출액 <small>${E(o.seg.note || '')}</small></h3><table class="sg"><tr>${o.seg.cols.map((x, i) => `<th class="${i >= (o.seg.lab || 2) ? 'n' : ''}">${E(x)}</th>`).join('')}</tr>${o.seg.rows.map(r => `<tr class="${/합계|총계/.test(r[0]) ? 't' : ''}">${r.map((x, i) => `<td class="${i >= (o.seg.lab || 2) ? 'n' : ''}">${E(x)}</td>`).join('')}</tr>`).join('')}</table>`;
    else if (prod.length) h += `<h3>주요 제품·매출비중</h3><table><tr><th>제품·부문</th><th class="n">매출비중</th><th>비고</th></tr>${prod.slice(0, 7).map(p => `<tr><td>${E(p.name)}</td><td class="n">${p.revenue_share_pct == null ? '-' : p.revenue_share_pct + '%'}</td><td>${E(p.note || '')}</td></tr>`).join('')}</table>`;
    h += `<h2 class="pb">4. 재무 현황 <small>당사 양식</small></h2>${FL.map(f => ibk(d, f)).join('')}`;
    const fn = (d.fin_notes || []), od = { bad: 0, warn: 1, info: 2, fact: 3, good: 4 }, SV = { bad: '위험', warn: '주의', info: '참고', good: '양호', fact: '현황' };
    if (fn.length) h += `<h3 class="pb">재무 특이사항</h3><table class="nt"><tr><th style="width:13mm">구분</th><th style="width:44mm">항목</th><th>내용</th></tr>${[...fn].sort((x, y) => od[x.sev] - od[y.sev]).slice(0, 8).map(n => `<tr><td class="sv-${n.sev}">${SV[n.sev]}</td><td>${E(n.title)}</td><td>${n.text_ofs ? '연결 ' : ''}${E(n.text)}${n.text_ofs ? '<br>별도 ' + E(n.text_ofs) : ''}</td></tr>`).join('')}</table>`;
    const bb = d.borrow_bd || {}, bf = bb[base] ? base : bb.CFS ? 'CFS' : bb.OFS ? 'OFS' : null; h += `<h2>5. 차입금 추이</h2>`;
    if (bf) { const TB = f => { const cs = bb[f], ks = [...new Set(cs.flatMap(x => Object.keys(x.k)))], cell = v => `<td class="n">${v ? N(v) : '-'}</td>`; let t = `<table><tr><th>${FS[f]}</th>${cs.map(x => `<th class="n">${E(x.label)}</th>`).join('')}</tr>`; for (const q of ['유동', '비유동', '미구분']) { const kk = ks.filter(k => cs.some(x => (x.k[k] || {})[q])); if (!kk.length) continue; t += `<tr class="g"><td>${q === '유동' ? '유동(1년 내)' : q}</td>${cs.map(x => cell(kk.reduce((m, k) => m + ((x.k[k] || {})[q] || 0), 0))).join('')}</tr>` + kk.map(k => `<tr><td class="i">${k}</td>${cs.map(x => cell((x.k[k] || {})[q])).join('')}</tr>`).join(''); } return t + `<tr class="t"><td>총차입금</td>${cs.map(x => cell(x.total)).join('')}</tr><tr><td>현금성자산</td>${cs.map(x => cell(x.cash)).join('')}</tr><tr class="g"><td>순차입금</td>${cs.map(x => `<td class="n">${x.cash == null ? '-' : N(x.total - x.cash)}</td>`).join('')}</tr></table>`; };
      h += chartDebt(bb[bf]) + `<div class="src" style="margin-bottom:2mm">그래프는 ${FS[bf]} 기준</div>`; const both = ['OFS', 'CFS'].filter(f => bb[f]); h += both.length > 1 ? `<div class="two">${both.map(TB).join('')}</div>` : TB(both[0]); }
    else h += '<p>차입금 없음 또는 재무상태표에서 차입 계정을 찾지 못함</p>';
    h += `<h2>6. 메자닌 현황</h2>${krw(() => mezz(d))}<h2>7. 지급보증 및 우발채무 <small>${E(((d.notes_raw || {}).report_nm) || '')}</small></h2>${cont(d)}`;
    h += `<footer>출처: DART 정기보고서·감사보고서·수시공시, 금융감독원 신용평가서 공시, 한국거래소 시세${(o.photos || []).length ? ', 회사 홈페이지(사진)' : ''}. 사업 내용 서술과 우발채무 요약은 AI가 공시 원문을 정리한 것으로 원문 확인이 필요함. 총차입금 = 차입금 + 사채 + 리스부채. EBITDA = 영업이익 + 유·무형자산 등 상각비. 분기 열은 누적, 순차입금/EBITDA는 최근 12개월 기준.</footer>`;
    return `<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${E(c.corp_name)} 회사 요약자료</title><style>${CSS}</style></head><body>${o.bar ? `<div class="bar"><button onclick="window.print()">인쇄 · PDF 저장</button></div>` : ''}<div class="doc">${h}</div></body></html>`;
  }
  root.buildBrief = buildBrief; if (typeof module !== 'undefined') module.exports = { buildBrief };
})(typeof window !== 'undefined' ? window : globalThis);
