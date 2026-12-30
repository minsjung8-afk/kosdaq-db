/* 상세자료 버튼(2026-12-30) — 미리 만들어 둔 회사별 상세자료(detail/코드.html)를 요약자료 오른쪽 버튼으로 연다.
   detail/index.json: {코드:{d:작성일, r:기준 보고서, n:접수번호, g:등급, o:전망}} — 목록에 없는 회사는 버튼을 보이지 않는다. 회사가 늘 때는 detail/ 파일만 추가(이 파일·index.html은 그대로) */
(function(){
  let IX={}; const e=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  window.detailBtn=code=>{ const x=IX[code]; return x?`<button type="button" data-detail="${e(code)}" title="${e(x.r)} 기준 · ${e(x.d)} 작성 — 회사 조사자료를 새 창에 표시">📑 상세자료</button>`:''; };
  fetch('detail/index.json').then(r=>r.ok?r.json():{}).then(j=>{ IX=j||{};                       // 목록보다 회사 화면이 먼저 뜬 경우 뒤늦게 끼워 넣음
    const b=document.querySelector('#xbar [data-x="brief"]'), code=b&&(document.querySelector('#main [data-w]')||{dataset:{}}).dataset.w;
    if(b&&code&&!document.querySelector('#xbar [data-detail]')) b.insertAdjacentHTML('afterend',window.detailBtn(code)); }).catch(()=>{});
  document.addEventListener('click',ev=>{ const b=ev.target.closest('[data-detail]'); if(!b) return; const a=document.createElement('a'); a.href=`detail/${b.dataset.detail}.html`; a.target='_blank'; a.rel='noopener'; document.body.appendChild(a); a.click(); a.remove(); });
})();
