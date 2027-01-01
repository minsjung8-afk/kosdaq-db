/* 상세자료 창 공용(2026-12-30): 인쇄, HTML 저장, 작성 뒤 바뀐 것 알림. 모든 detail/코드.html 이 이 파일 하나를 쓴다 */
(function(){
  var M=window.META,$=function(i){return document.getElementById(i)},d=function(s){return String(s||'').replace(/-/g,'.')};
  $('prt').onclick=function(){window.print()};
  /* 좁은 화면에서 표가 오른쪽으로 넘치면 그 표만 칸 안 줄바꿈을 허용 */
  function fit(){var w=document.documentElement.clientWidth;[].forEach.call(document.querySelectorAll('table'),function(t){t.classList.remove('fit');if(t.getBoundingClientRect().right>w+1)t.classList.add('fit')})}
  fit();window.addEventListener('resize',fit);
  /* HTML 저장: save.js(요약자료 창과 같이 씀) */
  var sv=$('sav');if(sv){var sc=document.createElement('script');sc.src='save.js';document.head.appendChild(sc);sv.onclick=function(){if(window.saveDoc)saveDoc(sv,{name:M.name,kind:'상세자료',code:M.code,drop:'nav'})}}
  fetch('../data/c/'+M.code+'.json').then(function(r){return r.json()}).then(function(D){
    if(D.chk){var k=document.createElement('script');k.src='../chk.js';k.onload=function(){VCHK.run(document,D);fit()};document.head.appendChild(k)}   /* 자동 검산·원문 대조 표시 */
    var L=[],c=D.rating_cur||{},st=D.rating_status,n=D.notes_raw||{},S=D.stale||{};
    if(st&&st.label)L.push('신용등급: '+st.label+(st.date?' ('+d(st.date)+')':''));
    else if(c.grade&&(c.grade!==M.grade||(c.outlook||'')!==M.outlook))L.push('신용등급: 작성 때 '+M.grade+' '+M.outlook+', 지금 '+c.grade+' '+(c.outlook||'')+' ('+(c.agency||'')+' '+d(c.disc_dt)+')');
    var nw=(S.rcept_no&&S.rcept_no>M.rcept)?S:(n.rcept_no&&n.rcept_no>M.rcept)?n:null;if(nw)L.push('최신 보고서: '+(nw.report_nm||'새 보고서')+'가 나왔음. 이 자료는 '+M.report+' 기준임');
    if(!L.length)return;var e=$('chg');e.textContent='';var b=document.createElement('b');b.textContent='작성 뒤 바뀐 것이 있음';e.appendChild(b);L.forEach(function(t){var p=document.createElement('p');p.textContent=t;e.appendChild(p)});e.hidden=false}).catch(function(){});
})();
