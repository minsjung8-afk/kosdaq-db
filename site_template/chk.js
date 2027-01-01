/* 자동 검산·원문 대조 표시(2027-01-01 시험) — d.chk(valchk.py)로 재무표의 총차입금·이자비용 칸에 「확인 필요」 또는 「✓ 대조」를 달고 표 아래에 까닭과 공시 링크를 적는다.
   숫자는 바꾸지 않는다. 회사 화면·요약자료·상세자료가 같은 함수를 쓴다: VCHK.run(문서 또는 요소, d) / VCHK.html(HTML 문자열, d) */
(function(root){
  const IT={borrowings:'총차입금',int_exp:'이자비용'}, USE={borrowings:'순차입금, 차입금의존도, 순차입금/EBITDA',int_exp:'EBITDA/이자비용'}, FS={OFS:'별도',CFS:'연결'};
  const CSS=`.ck{display:block;width:max-content;margin:1px 0 0 auto;padding:0 3px;border:1px solid;border-radius:3px;font-size:8.5px;font-weight:700;line-height:12px;letter-spacing:-.02em;white-space:nowrap;font-style:normal}
.ck.w{color:#9a3d00;background:#fff1e2;border-color:#e2a56b}.ck.v{color:#1c6540;background:#edf7f1;border-color:#94c5aa}.key .ck,.kpi .ck{display:inline-block;margin:0 0 0 5px;font-size:10px;line-height:14px;padding:0 4px;vertical-align:2px}
.ckn{margin:6px 0 8px;font-size:12px;line-height:1.5;color:#2b3340;text-align:left;word-break:keep-all}.ckn>div{padding:6px 10px;border-left:3px solid;margin-bottom:4px}.ckn .w{border-color:#d9853b;background:#fff8f0}.ckn .v{border-color:#4f9e75;background:#f4faf6}
.ckn b{color:#1b2b45}.ckn .w>b:first-child{color:#9a3d00}.ckn .v>b:first-child{color:#1c6540}.ckn p{margin:3px 0 0}.ckn a{color:#1a4a8a;white-space:nowrap}.ckn .g{border:0;padding:2px 0 0;color:#5a6272;font-size:11px}`;
  const E=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const url=rn=>`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${rn}`, link=(rn,t)=>/^\d{14}$/.test(rn||'')?`<a href="${url(rn)}" target="_blank" rel="noopener">${E(t)}</a>`:E(t);
  const txt=e=>{const c=e.cloneNode(true); c.querySelectorAll('small,sup,.ck,.fcol').forEach(x=>x.remove()); return c.textContent.replace(/\s+/g,' ').trim();};
  const num=t=>{ t=String(t).replace(/[,\s]/g,''); const j=t.match(/([\d.]+)조/), e=t.match(/([\d.]+)억/), p=t.match(/[\d.]+/); if(j) return +j[1]*1e4+(e?+e[1]:0); return p?+(e?e[1]:p[0]):(/^[-–]$|N\/A/.test(t)||!t?0:null); };
  const row=t=>/^총차입금/.test(t)&&!/신종|비중|÷|\/|에서/.test(t)?'borrowings':/^이자비용/.test(t)?'int_exp':null;
  const mk=(doc,c)=>{ const s=doc.createElement('span'); s.className='ck '+(c.f?'w':'v'); s.textContent=c.f?'확인 필요':'✓ 대조'; s.title=c.f?c.f.map(x=>x[1]).join('\n'):`${c.v[1]} 공시 원문에서 따로 ${c.v[0]}번 계산한 값과 같음`; return s; };
  /* 표 하나: 머리글의 기간과 줄 이름으로 칸을 찾음. 화면 숫자가 검산한 값과 다르면 달지 않음 */
  function table(t,C,fs,hit){
    const R=[...t.rows], h=R.find(r=>[...r.cells].slice(1).some(c=>/^20\d\d(\.\d\d)?/.test(txt(c)))); if(!h||!C[fs]) return;
    const L=[...h.cells].map(c=>(txt(c).match(/^20\d\d(\.\d\d)?/)||[])[0]);
    for(const r of R){ if(r===h||r.cells.length!==h.cells.length) continue; const it=row(txt(r.cells[0])); if(!it) continue;
      L.forEach((l,i)=>{ const c=l&&C[fs][l]&&C[fs][l][it], td=r.cells[i]; if(!c||td.querySelector('.ck')) return; const n=num(txt(td)); if(n==null||Math.abs(n-Math.abs(c.x||0))>Math.max(1,Math.abs(c.x||0)*.002)) return; td.appendChild(mk(t.ownerDocument,c)); (hit[fs]=hit[fs]||{}); (hit[fs][it]=hit[fs][it]||{})[l]=c; }); } }
  function note(C,off){
    const W=[],V=[]; for(const fs of ['OFS','CFS']){ const X=C[fs]||{}, P=Object.keys(X).sort();
      for(const it of Object.keys(IT)){ const by={}; P.forEach(l=>{ const c=X[l][it]; if(c&&c.f) c.f.forEach(([k,t])=>{ if(it==='int_exp'&&((X[l].borrowings||{}).f||[]).some(z=>z[1]===t)) return; (by[k]=by[k]||{p:[]}).p.push(l); by[k].t=t; by[k].rn=X[l].rn; }); });
        const G={}; for(const k in by) (G[by[k].p.join(', ')]=G[by[k].p.join(', ')]||[]).push(by[k]);   // 걸린 기간이 같은 까닭끼리 묶음
        for(const ps in G){ const z=ps.split(', '), l=z[z.length-1]; W.push([it,`<p><b>${FS[fs]} ${IT[it]}</b> ${ps}: ${G[ps].map(x=>E(x.t)).join('. ')}${z.length>1?` (금액은 ${l} 기준)`:''}. ${link(G[ps][0].rn,'공시 보기')}</p>`]); }
        const vs=P.filter(l=>X[l][it]&&X[l][it].v); if(vs.length) V.push(`<p><b>${FS[fs]} ${IT[it]}</b> ${vs.map(l=>link(X[l].rn,l)).join(', ')}</p>`); } }
    const day=(()=>{ for(const fs of ['OFS','CFS']) for(const l in C[fs]||{}) for(const it in IT){ const c=C[fs][l][it]; if(c&&c.v) return c.v[1].replace(/-/g,'.'); } })();
    let h=''; if(W.length) h+=`<div class="w"><b>확인 필요</b>${W.map(x=>x[1]).join('')}<p>${[...new Set(W.map(x=>x[0]))].map(i=>USE[i]).join(', ')}에도 이 값이 쓰임.</p></div>`;
    if(V.length) h+=`<div class="v"><b>✓ 원문 대조</b> ${day}에 공시 원문에서 따로 두 번 이상 계산한 값과 같음${V.join('')}</div>`;
    const base=C._==='fin'?'금융업과 지주회사로 분류된 회사는 차입금·이자율 검산을 하지 않음. ':C._==='fx'?'외화 공시 회사는 검산하지 않음. ':W.length?'「확인 필요」는 검산 기준에 걸렸다는 뜻이며 틀린 값으로 확정된 것은 아님. ':off?'':'총차입금과 이자비용이 자동 검산 기준에 걸리지 않음. ';
    return h+`<div class="g">${base}${V.length?'「대조」는 두 계산이 같다는 뜻이며 계정 분류의 판단까지 확인한 것은 아님. ':''}표시 없는 값은 공시에서 자동 수집한 값으로 원문과 대조하지 않음.${off?' 심사DB 회사 화면의 값이나 기간과 다른 칸은 이 화면에 표시하지 않음.':''}</div>`; }
  function run(el,d){
    const C=d&&d.chk; if(!C) return 0; const doc=el.nodeType===9?el:el.ownerDocument, hit={};
    if(!doc.getElementById('ckcss')){ const s=doc.createElement('style'); s.id='ckcss'; s.textContent=CSS; (doc.head||doc.documentElement).appendChild(s); }
    const add=ref=>{ const S={_:C._}; let off=0; for(const fs of ['OFS','CFS']) for(const l in C[fs]||{}) for(const it in IT){ const c=C[fs][l][it]; if(!c) continue; if(((hit[fs]||{})[it]||{})[l]) ((S[fs]=S[fs]||{})[l]=S[fs][l]||{rn:C[fs][l].rn})[it]=c; else if(c.f) off=1; }   // 이 화면에 실제로 표시한 칸만 적음
      const n=doc.createElement('div'); n.className='ckn'; n.innerHTML=note(S,off); ref.insertAdjacentElement('afterend',n); }, refs=[];
    el.querySelectorAll('.fsv[data-fs] table,.ibkfs[data-fs] table').forEach(t=>table(t,C,t.closest('[data-fs]').dataset.fs,hit));      // 회사 화면
    const f0=[...el.querySelectorAll('.fsv[data-fs]')].find(v=>[...v.querySelectorAll('tr')].some(r=>r.cells[0]&&row(txt(r.cells[0]))==='borrowings')); if(f0){ let z=f0; while(z.nextElementSibling&&z.nextElementSibling.classList.contains('fsv')) z=z.nextElementSibling; refs.push(z); }
    let last=null; el.querySelectorAll('h3').forEach(h=>{ const m=txt(h).match(/^(별도|연결) 기준/); if(!m) return; const fs=m[1]==='별도'?'OFS':'CFS'; let b=h.nextElementSibling; if(!b||!b.querySelector('table')) return; b.querySelectorAll('table').forEach(t=>table(t,C,fs,hit)); last=b; });   // 요약·상세자료 재무표
    if(last) refs.push(last);
    el.querySelectorAll('table').forEach(t=>{ const f=t.rows[0]&&t.rows[0].cells[0]&&txt(t.rows[0].cells[0]).match(/^(별도|연결)(?=$| ?\()/); if(f) table(t,C,f[1]==='별도'?'OFS':'CFS',hit); });                    // 차입금 추이 표
    el.querySelectorAll('.key>div').forEach(k=>{ const s=k.querySelector('span'), m=s&&s.textContent.match(/^총차입금 \((20\d\d(?:\.\d\d)?)\)/); if(!m) return; const base=C.OFS||((d.kpi||{}).OFS||[]).length?'OFS':'CFS', b=k.querySelector('b'), sm=k.querySelector('small');   // 맨 위 숫자 칸
      const one=(fs,e)=>{ const c=e&&C[fs]&&C[fs][m[1]]&&C[fs][m[1]].borrowings; if(c&&Math.abs(num(e.textContent)-Math.abs(c.x||0))<=Math.max(1,Math.abs(c.x||0)*.002)) e.appendChild(mk(doc,c)); }; one(base,b); if(base==='OFS') one('CFS',sm);
      const e=[...k.parentNode.children].find(x=>/^순차입금\/EBITDA/.test((x.querySelector('span')||{}).textContent||'')); if(e) for(const g of ['b','small']) if((k.querySelector(g)||k).querySelector(':scope>.ck.w')&&e.querySelector(g)) e.querySelector(g).appendChild(k.querySelector(g+'>.ck.w').cloneNode(true)); });   // 배수도 같은 차입금으로 계산한 값
    refs.forEach(add); return hit; }
  root.VCHK={run,note,CSS,html(s,d){ if(!d||!d.chk||typeof DOMParser==='undefined') return s; const D=new DOMParser().parseFromString(s,'text/html'); run(D,d); return '<!doctype html>'+D.documentElement.outerHTML; }};
})(typeof window!=='undefined'?window:globalThis);
