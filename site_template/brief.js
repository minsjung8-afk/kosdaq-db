/* 회사 요약자료(A4) — 2026-12-27 사용자 요청 시안. 회사 JSON(data/c/*.json)만으로 만들며 추정값을 넣지 않는다.
   buildBrief(d, {photos:[{src,cap}], photoSrc, seg:{unit,cols,rows,src}, date}) → 인쇄용 HTML 문서 문자열 */
(function (root) {
  const E = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const N = v => v == null ? 'N/A' : (x => x === 0 ? '-' : x < 0 ? '(' + Math.abs(x).toLocaleString('ko-KR') + ')' : x.toLocaleString('ko-KR'))(Math.round(v / 1e8));
  const P1 = v => v == null ? 'N/A' : (v < 0 ? '(' + Math.abs(v).toFixed(1) + ')' : v.toFixed(1));
  const X2 = v => v == null ? 'N/A' : v.toFixed(1) + 'x';
  const W = v => { if (v == null) return '-'; const n = Math.round(Math.abs(v) / 1e8), s = v < 0 ? '−' : ''; if (n < 10000) return s + n.toLocaleString('ko-KR') + '억원'; const j = Math.floor(n / 10000), e = n % 10000; return s + j.toLocaleString('ko-KR') + '조' + (e ? ' ' + e.toLocaleString('ko-KR') + '억원' : '원'); };
  const cut = (t, n) => { t = String(t || '').trim(); if (t.length <= n) return t; const k = t.slice(0, n); const p = Math.max(k.lastIndexOf('. '), k.lastIndexOf('다.'), k.lastIndexOf('음.')); return p > n * 0.5 ? k.slice(0, p + (k[p] === '.' ? 1 : 2)) : k + '…'; };
  const neg = v => v != null && v < 0 ? ' class="neg"' : '';
  const FS = { CFS: '연결', OFS: '별도' };

  const CSS = `@page{size:A4;margin:13mm 12mm 14mm}
*{box-sizing:border-box;-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;background:#fff;color:#16181d;font:9.6pt/1.5 "Malgun Gothic","Apple SD Gothic Neo","Noto Sans KR","Noto Sans CJK KR",sans-serif}
.doc{max-width:186mm;margin:0 auto}
header{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:2.2pt solid #1b2b45;padding-bottom:2.5mm;margin-bottom:3.5mm}
h1{font-size:19pt;line-height:1.15;margin:0;color:#1b2b45}header .r{text-align:right;font-size:8pt;color:#50586a;line-height:1.45}header .s{font-size:8.6pt;color:#50586a;margin-top:1mm}
h2{font-size:12pt;margin:6mm 0 2mm;padding-left:2.4mm;border-left:3.2pt solid #1b2b45;line-height:1.25;color:#1b2b45;break-after:avoid}
h3{font-size:9.8pt;margin:3.4mm 0 1.2mm;break-after:avoid}h3 small,h2 small{font-weight:400;font-size:8pt;color:#5a6272;margin-left:1.5mm}
p{margin:0 0 1.6mm}.key{display:grid;grid-template-columns:repeat(5,1fr);border:.6pt solid #aeb6c4;margin-bottom:3mm}.key div{padding:1.8mm 2.2mm;border-right:.6pt solid #d4d9e2}.key div:last-child{border:0}
.key b{display:block;font-size:12.5pt;line-height:1.25;color:#1b2b45;white-space:nowrap}.key span{font-size:7.8pt;color:#5a6272}.key .bad b{color:#b3261e}
table{width:100%;border-collapse:collapse;font-size:8.4pt;line-height:1.36;border-top:1pt solid #1b2b45;border-bottom:.8pt solid #1b2b45}
th{background:#e4e7ed;font-weight:700;padding:.9mm 1.5mm;text-align:center;border-bottom:.6pt solid #9aa3b3}td{padding:.75mm 1.5mm;border-bottom:.4pt solid #d8dce4;vertical-align:top}
tr{break-inside:avoid}td.n,th.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}td.l{white-space:nowrap}.neg{color:#b3261e}
tr.t td{font-weight:700;background:#f1f3f7}tr.g td{font-weight:700}td.i{padding-left:4mm}td.i2{padding-left:7mm;color:#4a5160}tr.h td{background:#e4e7ed;font-weight:700}
.kv th{width:20mm;text-align:left;white-space:nowrap}.kv td{width:73mm}.two{display:grid;grid-template-columns:1fr 1fr;gap:4mm;align-items:start}
.cur{background:#f7f3e6}.src{font-size:7.6pt;color:#5a6272;line-height:1.4;margin-top:1mm}.ph{display:grid;grid-template-columns:repeat(4,1fr);gap:2.5mm;margin:1.5mm 0}
.ph figure{margin:0;break-inside:avoid}.ph .im{height:30mm;border:.5pt solid #cfd5df;background:#f5f6f8;display:flex;align-items:center;justify-content:center;overflow:hidden}.ph img{max-width:100%;max-height:100%;object-fit:contain}.ph .cv img{width:100%;height:100%;object-fit:cover}
.ph figcaption{font-size:7.8pt;text-align:center;margin-top:.8mm;line-height:1.3}ul{margin:0;padding-left:4.2mm}li{margin-bottom:.9mm}
.nt td:first-child{white-space:nowrap;text-align:center;font-weight:700}.sv-bad{color:#b3261e}.sv-warn{color:#9a5b00}.sv-info,.sv-fact{color:#3a5a8a}.sv-good{color:#1f6b45}
svg{display:block;width:100%;height:auto;border:.5pt solid #d4d9e2}.pb{break-before:page}footer{margin-top:5mm;border-top:.6pt solid #aeb6c4;padding-top:1.5mm;font-size:7.6pt;color:#5a6272;line-height:1.45}
@media screen{body{background:#dfe3ea}.doc{background:#fff;padding:13mm 12mm;margin:16px auto;max-width:210mm;box-shadow:0 1px 6px rgba(0,0,0,.18)}}`;

  const tick = m => { const p = Math.pow(10, Math.floor(Math.log10(m || 1))); return [1, 2, 2.5, 5, 10].map(k => k * p).find(k => k >= m) || m; };

  /* 매출·영업이익 막대 */
  function chartPL(rows) {
    const w = 700, h = 218, L = 10, R = 10, T = 30, B = 24, n = rows.length, gw = (w - L - R) / n;
    const mx = Math.max(...rows.map(r => r.rev || 0), 1), mo = Math.max(...rows.map(r => Math.abs(r.op || 0)), 1), hasNeg = rows.some(r => r.op < 0), base = h - B - (hasNeg ? 34 : 0), H = base - T - 14;
    let g = `<svg viewBox="0 0 ${w} ${h}" font-family="inherit" font-size="11">`;
    g += `<rect x="12" y="8" width="9" height="9" fill="#33507d"/><text x="25" y="16.5" fill="#3b4353">매출액(억원)</text><rect x="106" y="8" width="9" height="9" fill="#2b8a6b"/><text x="119" y="16.5" fill="#3b4353">영업이익(억원, 다른 눈금)</text>`;
    g += `<line x1="${L}" x2="${w - R}" y1="${base}" y2="${base}" stroke="#8b94a5"/>`;
    rows.forEach((r, i) => {
      const x = L + i * gw, bw = Math.min(gw * .3, 46), c = x + gw / 2;
      if (r.rev != null) { const hh = r.rev / mx * H; g += `<rect x="${c - bw - 2}" y="${base - hh}" width="${bw}" height="${hh}" fill="#33507d"/><text x="${c - bw / 2 - 2}" y="${base - hh - 4}" text-anchor="middle" fill="#33507d">${N(r.rev)}</text>`; }
      if (r.op != null) { const s = r.op < 0 ? 26 : H * .5, hh = Math.max(Math.abs(r.op) / mo * s, 1.5), y = r.op < 0 ? base : base - hh, col = r.op < 0 ? '#b3261e' : '#2b8a6b'; g += `<rect x="${c + 2}" y="${y}" width="${bw}" height="${hh}" fill="${col}"/><text x="${c + bw / 2 + 2}" y="${r.op < 0 ? base - 4 : y - 4}" text-anchor="middle" fill="${col}">${N(r.op)}</text>`; }
      g += `<text x="${c}" y="${h - 8}" text-anchor="middle" fill="#3b4353">${E(r.label)}</text>`;
    });
    return g + '</svg>';
  }
  /* 차입금 추이: 유동·비유동 누적 막대 + 순차입금 */
  function chartDebt(cols) {
    const w = 700, h = 200, T = 30, B = 24, L = 10, R = 10, n = cols.length, gw = (w - L - R) / n, base = h - B;
    const cur = c => Object.values(c.k).reduce((a, k) => a + (k['유동'] || 0), 0), mx = Math.max(...cols.map(c => c.total || 0), 1), H = base - T - 16;
    let g = `<svg viewBox="0 0 ${w} ${h}" font-family="inherit" font-size="11"><rect x="12" y="8" width="9" height="9" fill="#c2703d"/><text x="25" y="16.5" fill="#3b4353">유동(1년 내)</text><rect x="106" y="8" width="9" height="9" fill="#33507d"/><text x="119" y="16.5" fill="#3b4353">비유동</text><text x="176" y="16.5" fill="#3b4353">막대 위 = 총차입금, 옆 = 유동 비중 (억원)</text><line x1="${L}" x2="${w - R}" y1="${base}" y2="${base}" stroke="#8b94a5"/>`;
    cols.forEach((c, i) => {
      const x = L + i * gw + gw / 2, bw = Math.min(gw * .34, 70), a = cur(c), t = c.total || 0, h1 = a / mx * H, h2 = (t - a) / mx * H;
      g += `<rect x="${x - bw / 2}" y="${base - h1}" width="${bw}" height="${h1}" fill="#c2703d"/><rect x="${x - bw / 2}" y="${base - h1 - h2}" width="${bw}" height="${h2}" fill="#33507d"/><text x="${x}" y="${base - h1 - h2 - 5}" text-anchor="middle" font-weight="700" fill="#16181d">${N(t)}</text>${t ? `<text x="${x + bw / 2 + 5}" y="${base - Math.max(h1 / 2, 6) + 4}" fill="#a5562a">${Math.round(a / t * 100)}%</text>` : ''}<text x="${x}" y="${h - 8}" text-anchor="middle" fill="#3b4353">${E(c.label)}</text>`;
    });
    return g + '</svg>';
  }

  function ibk(d, fs) {
    const X = (d.ibk_fin || {})[fs]; if (!X) return '';
    const C = X.cols, B = X.base, G = X.groups, last = C.length - 1;
    const th = `<tr><th>구분</th>${C.map((c, i) => `<th class="n${i === last ? ' cur' : ''}">${E(c.label)}${c.kind !== 'annual' ? '(누적)' : ''}</th>`).join('')}</tr>`;
    const tr = (l, v, c, f, td) => !v || v.every(x => x == null) ? '' : `<tr class="${c || ''}"><td class="${td || ''}">${l}</td>${v.map(x => `<td class="n${x < 0 ? ' neg' : ''}">${(f || N)(x)}</td>`).join('')}</tr>`;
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
    return `<h3>${FS[fs]} 기준 <small>단위 억원, 음수 ( )</small></h3><div class="two"><table>${bs}</table><table>${is}</table></div>`;
  }

  function mezz(d) {
    const mo = d.mezz_out || [], mi = d.mezz_issue || [], ps = d.price_summary || {}, evs = d.mezz_events || [], today = new Date().toISOString().slice(0, 10);
    const tmOf = t => { const m = String(t || '').match(/(\d+)\s*회|^(\d+)$/); return m ? (m[1] || m[2]) : null; };
    if (!mo.length) { const ck = d.mezz_chk; return `<p>${ck && ck.report_nm && !/^정기보고서 없음/.test(ck.report_nm) ? `미상환 메자닌 없음 (${E(String(ck.report_nm).replace(/#v\d+$/, ''))}까지 점검)` : '정기보고서가 없거나 점검 전이라 미상환 여부를 확인하지 못함 — 회사 제공 자료로 확인 필요'}</p>`; }
    const rows = mo.map(o => { const tm = tmOf(o.name), i = mi.find(z => z.kind === o.kind && tm && tmOf(z.tm) === tm) || {}; const rp = evs.find(e => String(e.round) === tm && e.kind === '리픽싱' && e.price), pr = (rp && rp.price) || o.cv_prc || i.cv_prc; const gap = pr && ps.close && o.kind !== 'EB' ? (ps.close / pr - 1) * 100 : null; const stk = o.remndr_stock || i.stock_cnt, dil = ps.shares_out && stk ? stk / ps.shares_out * 100 : null;
      return `<tr><td>${E(o.kind)}${tm ? ' ' + tm + '회' : ''}${o.issuer ? `<br><small>종속회사 ${E(o.issuer)}</small>` : ''}</td><td>${E(o.isu_dd || i.pymd || '-')}</td><td>${E(i.mtd || o.exprd_dd || '-')}</td><td class="n">${N(o.face_amt || i.face_amt || null)}</td><td class="n"><b>${o.kind === '종류주식' ? '자본' : o.remndr_amt == null ? '미기재' : N(o.remndr_amt)}</b></td><td class="n">${pr ? Math.round(pr).toLocaleString('ko-KR') : '-'}</td><td class="n${gap < 0 ? ' neg' : ''}">${gap == null ? '-' : (gap > 0 ? '+' : '') + gap.toFixed(0) + '%'}</td><td>${E(i.put_dt || '-')}${i.put_dt && i.put_dt <= today ? '<br><small>행사 가능</small>' : ''}</td><td class="n">${dil == null ? '-' : dil.toFixed(1) + '%'}</td></tr>`; }).join('');
    const tot = mo.filter(r => r.kind !== '종류주식' && !r.issuer).reduce((a, r) => a + (r.remndr_amt || 0), 0);
    return `<p>미상환 사채 잔액 합계 <b>${W(tot)}</b>${ps.mcap && tot ? ` (시가총액 대비 ${(tot / ps.mcap * 100).toFixed(0)}%)` : ''} · 현재가 ${ps.close ? Math.round(ps.close).toLocaleString('ko-KR') + '원 (' + E(ps.asof) + ')' : '-'}</p><table><tr><th>구분</th><th>발행일</th><th>만기</th><th class="n">발행액(억)</th><th class="n">잔액(억)</th><th class="n">전환·행사가(원)</th><th class="n">현재가 대비</th><th>조기상환청구</th><th class="n">희석률</th></tr>${rows}</table><div class="src">잔액은 ${E((mo[0].report_nm || '').replace(/#v\d+$/, ''))} 기준. 현재가 대비가 음수면 주가가 전환가보다 낮아 전환보다 상환 요구 가능성이 큼. EB는 교환대상 주식이 달라 비교하지 않음.</div>`;
  }

  function cont(d) {
    const RP = ((d.review_points || {}).points || []).filter(p => /우발|보증|약정|담보|소송|PF/.test((p.tag || '') + (p.basis || ''))), NR = ((d.notes_raw || {}).sections || []).filter(s => /우발|약정|보증|담보/.test(s.t || ''));
    let h = '';
    if (RP.length) h += `<table class="nt"><tr><th style="width:17mm">구분</th><th>내용</th><th style="width:34mm">근거</th></tr>${RP.slice(0, 7).map(p => `<tr><td class="sv-${p.severity === 'red' ? 'bad' : p.severity === 'amber' ? 'warn' : 'info'}">${E(p.tag)}</td><td>${E(p.text)}</td><td>${E(p.basis || '')}</td></tr>`).join('')}</table>`;
    const U = { 1: '원', 1000: '천원', 1000000: '백만원', 100000000: '억원' }; let n = 0;
    for (const s of NR) { for (const b of s.blocks || []) { if (n >= 3 || !b.tbl || !/보증|담보|한도|우발/.test(JSON.stringify(b.tbl.rows).slice(0, 1500) + s.t)) continue; const R = b.tbl.rows.filter(r => r.some(c => c != null && c !== '')); const w = Math.max(...R.map(r => r.length)); if (R.length < 2 || w > 8 || w < 2) continue; n++; const max = 12;
      h += `<h3>${E(s.t)} <small>주석 원문 표, 단위 ${U[b.tbl.unit] || '원'}</small></h3><table>${R.slice(0, max).map((r, i) => `<tr>${Array.from({ length: w }, (_, j) => { const c = r[j] ?? '', num = /^\(?-?[\d,.]+\)?%?$/.test(String(c).trim()); return i === 0 ? `<th>${E(c)}</th>` : `<td class="${num ? 'n' : ''}">${E(c)}</td>`; }).join('')}</tr>`).join('')}</table>${R.length > max ? `<div class="src">이하 ${R.length - max}행 생략</div>` : ''}`; } }
    return h || '<p>최신 정기보고서 주석에서 지급보증·우발채무 내용을 확인하지 못함 — 감사보고서 주석 또는 회사 제공 자료로 확인 필요</p>';
  }

  function buildBrief(d, o) {
    o = o || {}; const c = d.company, ps = d.price_summary || {}, sh = d.shareholders || {}, a = (d.audit || [])[0], s = (d.business || {}).summary || {}, rt = d.rating_cur;
    const K = d.kpi || {}, base = K.OFS && K.OFS.length ? 'OFS' : 'CFS', FL = [base, base === 'OFS' ? 'CFS' : null].filter(f => f && (d.ibk_fin || {})[f]);
    const kr = K[base] || [], ann = kr.filter(r => r.kind === 'annual'), L = ann[ann.length - 1] || {}, Z = kr[kr.length - 1] || {};
    const unl = c.market === 'UNLISTED', date = o.date || new Date().toLocaleDateString('sv');
    const trend = f => { const A = ((d.annual5 || {})[f] || ((K[f] || []).filter(r => r.kind === 'annual'))).map(r => ({ label: r.bsns_year, rev: r.revenue, op: r.op_income })); const q = (K[f] || []).slice(-1)[0]; if (q && q.kind === 'interim') A.push({ label: q.label + ' 누적', rev: q.revenue, op: q.op_income }); return A; };
    const kv = [['대표이사', c.ceo_nm], ['설립일', c.est_dt], [unl ? '상장 여부' : '상장일', unl ? '비상장' : c.listed_dt], ['결산월', c.acc_mt ? c.acc_mt + '월' : null], ['업종', s.industry || c.sector_krx], ['홈페이지', c.hm_url], ['본점', c.adres], ['감사의견', a ? `${a.bsns_year} ${a.adt_opinion || '-'} (${a.adtor || '-'})` : null], ['신용등급', rt ? `${rt.grade}${rt.outlook ? ' ' + rt.outlook : ''} (${rt.agency}, ${rt.disc_dt})` : '유효 공시등급 없음'], [unl ? '' : '시가총액', unl ? '' : `${W(ps.mcap)} (${ps.asof || '-'})`]];
    let kvh = ''; for (let i = 0; i < kv.length; i += 2) kvh += `<tr>${[kv[i], kv[i + 1]].map(x => x && x[0] ? `<th>${x[0]}</th><td>${E(x[1] || '-')}</td>` : '<th></th><td></td>').join('')}</tr>`;
    const prod = (s.main_products || []).filter(p => p && p.name);
    let h = `<header><div><h1>${E(c.corp_name)}</h1><div class="s">${unl ? '비상장' : E(c.market) + ' ' + E(c.stock_code)} · ${E(c.sector_krx || '')}</div></div><div class="r">회사 요약자료<br>작성 ${E(date)}<br>기준 ${E(Z.label || L.bsns_year || '-')} ${FS[base]}</div></header>`;
    h += `<div class="key"><div><span>매출액 (${E(L.bsns_year || '-')})</span><b>${W(L.revenue)}</b></div><div class="${L.op_income < 0 ? 'bad' : ''}"><span>영업이익 (${E(L.bsns_year || '-')})</span><b>${W(L.op_income)}</b></div><div><span>총차입금 (${E(Z.label || '-')})</span><b>${W(Z.borrowings)}</b></div><div class="${Z.debt_ratio > 200 ? 'bad' : ''}"><span>부채비율 (${E(Z.label || '-')})</span><b>${Z.debt_ratio == null ? '-' : Z.debt_ratio.toFixed(0) + '%'}</b></div><div class="${Z.nd_ebitda > 6 ? 'bad' : ''}"><span>순차입금/EBITDA (${E(Z.label || '-')})</span><b>${Z.net_borrowings < 0 ? '순현금' : Z.nd_ebitda == null ? 'N/A' : Z.nd_ebitda.toFixed(1) + '배'}</b></div></div>`;
    h += `<h2>1. 회사 개요</h2><table class="kv">${kvh}</table>`;
    h += `<h2>2. 주주 현황 <small>${sh.year ? sh.year + ' 사업보고서' : ''}</small></h2>`;
    h += (sh.top || []).length ? `<table><tr><th>주주</th><th>관계</th><th class="n">주식수</th><th class="n">지분율</th></tr>${sh.top.map(r => `<tr><td>${E(r.nm)}</td><td>${E(r.relate)}</td><td class="n">${r.co == null ? '-' : Number(r.co).toLocaleString('ko-KR')}</td><td class="n">${r.rt == null ? '-' : r.rt.toFixed(2) + '%'}</td></tr>`).join('')}${sh.total ? `<tr class="t"><td colspan="2">최대주주 및 특수관계인 합계 (${sh.n}명)</td><td class="n">${sh.total.co == null ? '-' : Number(sh.total.co).toLocaleString('ko-KR')}</td><td class="n">${sh.total.rt == null ? '-' : Number(sh.total.rt).toFixed(2) + '%'}</td></tr>` : ''}${d.minor ? `<tr><td colspan="2">소액주주 (${Number(d.minor.shrholdr_co || 0).toLocaleString('ko-KR')}명)</td><td class="n">${Number(d.minor.hold_stock_co || 0).toLocaleString('ko-KR')}</td><td class="n">${d.minor.hold_stock_rate == null ? '-' : d.minor.hold_stock_rate + '%'}</td></tr>` : ''}</table>` : '<p>사업보고서 주주 정보 없음 — 감사보고서 주석 또는 주주명부로 확인 필요</p>';
    h += `<h2>3. 사업 내용</h2>${s.business_model ? `<p>${E(s.business_model)}</p>` : ''}`;
    if ((o.photos || []).length) h += `<h3>주요 제품·사업 <small>${E(o.photoSrc || '회사 홈페이지')}</small></h3><div class="ph">${o.photos.slice(0, 4).map(p => `<figure><div class="im${p.cover ? ' cv' : ''}"><img src="${E(p.src)}" alt="${E(p.cap)}"></div><figcaption>${E(p.cap)}</figcaption></figure>`).join('')}</div>`;
    const ft = trend('CFS').length ? 'CFS' : 'OFS', T = trend(ft); if (T.length) h += `<h3>매출·수익 추이 <small>${FS[ft]} 기준</small></h3>${chartPL(T)}`;
    if (o.seg) h += `<h3>사업부문별 매출액 <small>${E(o.seg.note || '')}</small></h3><table><tr>${o.seg.cols.map((x, i) => `<th class="${i ? 'n' : ''}">${E(x)}</th>`).join('')}</tr>${o.seg.rows.map(r => `<tr class="${/합계|총계/.test(r[0]) ? 't' : ''}">${r.map((x, i) => `<td class="${i ? 'n' : ''}">${E(x)}</td>`).join('')}</tr>`).join('')}</table>`;
    else if (prod.length) h += `<h3>주요 제품·매출비중</h3><table><tr><th>제품·부문</th><th class="n">매출비중</th><th>비고</th></tr>${prod.slice(0, 7).map(p => `<tr><td>${E(p.name)}</td><td class="n">${p.revenue_share_pct == null ? '-' : p.revenue_share_pct + '%'}</td><td>${E(p.note || '')}</td></tr>`).join('')}</table>`;
    const bl = [['주요 고객', (s.major_customers || []).join(', ')], ['경쟁·시장지위', s.competition || s.market_position], ['생산·가동률', s.capacity_utilization], ['신규사업·투자', s.new_business]].filter(x => x[1]);
    if (bl.length) h += `<h3>영업 현황</h3><table class="nt">${bl.map(x => `<tr><td style="width:24mm">${x[0]}</td><td>${E(cut(x[1], 230))}</td></tr>`).join('')}</table>`;
    h += `<h2 class="pb">4. 재무 현황 <small>당사 양식</small></h2>${FL.map(f => ibk(d, f)).join('')}`;
    const fn = (d.fin_notes || []), od = { bad: 0, warn: 1, info: 2, fact: 3, good: 4 }, SV = { bad: '위험', warn: '주의', info: '참고', good: '양호', fact: '현황' };
    if (fn.length) h += `<h3>재무 특이사항</h3><table class="nt"><tr><th style="width:13mm">구분</th><th style="width:44mm">항목</th><th>내용</th></tr>${[...fn].sort((x, y) => od[x.sev] - od[y.sev]).slice(0, 8).map(n => `<tr><td class="sv-${n.sev}">${SV[n.sev]}</td><td>${E(n.title)}</td><td>${n.text_ofs ? '연결 ' : ''}${E(n.text)}${n.text_ofs ? '<br>별도 ' + E(n.text_ofs) : ''}</td></tr>`).join('')}</table>`;
    const bb = d.borrow_bd || {}, bf = bb[base] ? base : bb.CFS ? 'CFS' : bb.OFS ? 'OFS' : null; h += `<h2>5. 차입금 추이</h2>`;
    if (bf) { const TB = f => { const cs = bb[f], ks = [...new Set(cs.flatMap(x => Object.keys(x.k)))], cell = v => `<td class="n">${v ? N(v) : '-'}</td>`; let t = `<table><tr><th>${FS[f]}</th>${cs.map(x => `<th class="n">${E(x.label)}</th>`).join('')}</tr>`; for (const q of ['유동', '비유동', '미구분']) { const kk = ks.filter(k => cs.some(x => (x.k[k] || {})[q])); if (!kk.length) continue; t += `<tr class="g"><td>${q === '유동' ? '유동(1년 내)' : q}</td>${cs.map(x => cell(kk.reduce((m, k) => m + ((x.k[k] || {})[q] || 0), 0))).join('')}</tr>` + kk.map(k => `<tr><td class="i">${k}</td>${cs.map(x => cell((x.k[k] || {})[q])).join('')}</tr>`).join(''); } return t + `<tr class="t"><td>총차입금</td>${cs.map(x => cell(x.total)).join('')}</tr><tr><td>현금성자산</td>${cs.map(x => cell(x.cash)).join('')}</tr><tr class="g"><td>순차입금</td>${cs.map(x => `<td class="n">${x.cash == null ? '-' : N(x.total - x.cash)}</td>`).join('')}</tr></table>`; };
      h += chartDebt(bb[bf]) + `<div class="src" style="margin-bottom:2mm">그래프는 ${FS[bf]} 기준</div>`; const both = ['OFS', 'CFS'].filter(f => bb[f]); h += both.length > 1 ? `<div class="two">${both.map(TB).join('')}</div>` : TB(both[0]); }
    else h += '<p>차입금 없음 또는 재무상태표에서 차입 계정을 찾지 못함</p>';
    h += `<h2>6. 메자닌 현황</h2>${mezz(d)}<h2>7. 지급보증 및 우발채무 <small>${E(((d.notes_raw || {}).report_nm) || '')}</small></h2>${cont(d)}`;
    h += `<footer>출처: DART 정기보고서·감사보고서·수시공시, 금융감독원 신용평가서 공시, 한국거래소 시세${(o.photos || []).length ? ', 회사 홈페이지(사진)' : ''}. 사업 내용 서술과 우발채무 요약은 AI가 공시 원문을 정리한 것으로 원문 확인이 필요함. 총차입금 = 차입금 + 사채 + 리스부채. EBITDA = 영업이익 + 유·무형자산 등 상각비. 분기 열은 누적, 순차입금/EBITDA는 최근 12개월 기준.</footer>`;
    return `<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${E(c.corp_name)} 회사 요약자료</title><style>${CSS}</style></head><body><div class="doc">${h}</div></body></html>`;
  }
  root.buildBrief = buildBrief; if (typeof module !== 'undefined') module.exports = { buildBrief };
})(typeof window !== 'undefined' ? window : globalThis);
