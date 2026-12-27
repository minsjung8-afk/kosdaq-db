// 요약자료 양식을 전 회사 데이터로 만들어 보고 오류·이상 문자·빈 항목을 셈(읽기 전용) — node brief_check.js
const fs = require('fs'), { buildBrief } = require('./site_template/brief.js'), D = 'site/data/c/'; let n = 0, l = 0; const bad = [], C = {}; const add = (k, d) => (C[k] = C[k] || []).push(d.company.corp_name);
for (const f of fs.readdirSync(D)) { const d = JSON.parse(fs.readFileSync(D + f)); if (!d || !d.company) continue; n++; let h;
  try { h = buildBrief(d, { date: '2026-01-01' }); } catch (e) { bad.push(`${d.company.corp_name}(${f}): ${e.message}`); continue; }
  const m = h.replace(/<style>[^]*?<\/style>/, '').match(/.{0,30}(\bundefined\b|\bNaN\b|\bInfinity\b|\[object).{0,20}/); if (m) bad.push(`${d.company.corp_name}(${f}): ${m[0]}`);
  const unl = String(f).startsWith('U'); if (!unl) { l++; if (!((d.shareholders || {}).top || []).length) add('상장사 주주표 없음', d); }
  if (!((d.business || {}).summary || {}).business_model) add('사업 요약 없음', d); if (!d.ibk_fin || !Object.keys(d.ibk_fin).length) add('당사 양식 재무 없음', d); if (!d.company.hm_url) add('홈페이지 주소 없음', d); if (d.currency && d.currency !== 'KRW') add('외화 공시', d); }
console.log(`[요약점검] ${n}사(상장 ${l}) · 오류 ${bad.length}건`); bad.slice(0, 40).forEach(x => console.log('[요약오류]', x)); for (const k in C) console.log(`[요약점검] ${k} ${C[k].length}사 · 예) ${C[k].slice(0, 25).join(', ')}`);
