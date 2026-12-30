/* 상세자료 창 공용(2026-12-30): 인쇄, HTML 저장, 작성 뒤 바뀐 것 알림. 모든 detail/코드.html 이 이 파일 하나를 쓴다 */
(function(){
  var M=window.META,$=function(i){return document.getElementById(i)},d=function(s){return String(s||'').replace(/-/g,'.')};
  $('prt').onclick=function(){window.print()};
  /* HTML 저장: 인터넷 없이도 그대로 열리는 파일 하나. 스크립트·바깥 글꼴·상대 주소를 빼고 사진은 줄여서 파일 안에 넣는다 */
  function shrink(b){return new Promise(function(ok,no){var u=URL.createObjectURL(b),i=new Image();i.onerror=function(){URL.revokeObjectURL(u);no(Error('img'))};
    i.onload=function(){var k=Math.min(1,640/i.naturalWidth),c=document.createElement('canvas');c.width=Math.round(i.naturalWidth*k);c.height=Math.round(i.naturalHeight*k);var x=c.getContext('2d');x.fillStyle='#fff';x.fillRect(0,0,c.width,c.height);x.drawImage(i,0,0,c.width,c.height);URL.revokeObjectURL(u);try{ok(c.toDataURL('image/jpeg',.82))}catch(e){no(e)}};i.src=u})}
  function photo(img){var s=img.getAttribute('src')||'';if(/^data:/.test(s))return Promise.resolve();
    var q=/^https?:/.test(s)?'/api/img?u='+encodeURIComponent(s):s,ab=window.AbortController?new AbortController():null,t=ab&&setTimeout(function(){ab.abort()},8000);
    return fetch(q,ab?{signal:ab.signal}:{}).then(function(r){if(!r.ok)throw Error(r.status);return r.blob()}).then(shrink).then(function(u){clearTimeout(t);img.setAttribute('src',u)}).catch(function(){clearTimeout(t);img.setAttribute('src',new URL(s,location.href).href);img.setAttribute('onerror',"this.style.visibility='hidden'")})}
  var sv=$('sav');if(sv)sv.onclick=function(){var lb=sv.textContent;sv.disabled=true;sv.textContent='저장 중';
    var n=new Date(),p=function(v){return('0'+v).slice(-2)},day=n.getFullYear()+'-'+p(n.getMonth()+1)+'-'+p(n.getDate()),R=document.documentElement.cloneNode(true);
    [].forEach.call(R.querySelectorAll('script,link,nav'),function(e){e.remove()});
    var h=document.createElement('p');h.className='n';h.textContent=M.name+' · 심사참고 DB kosdaq-db.pages.dev · '+d(day)+' 저장 · 원문은 DART·금감원에서 확인';var D=R.querySelector('.doc');D.insertBefore(h,D.firstChild);
    var I=[].slice.call(R.querySelectorAll('img'));I.forEach(function(i){i.removeAttribute('loading')});
    Promise.all(I.map(photo)).then(function(){var f=M.name+'_상세자료_'+day+'.html',b=new Blob(['<!doctype html>\n'+R.outerHTML],{type:'text/html;charset=utf-8'}),a=document.createElement('a');a.href=URL.createObjectURL(b);a.download=f;document.body.appendChild(a);a.click();setTimeout(function(){URL.revokeObjectURL(a.href);a.remove()},20000)})
    .catch(function(e){alert('HTML 저장 실패: '+(e&&e.message||e))}).then(function(){sv.disabled=false;sv.textContent=lb})};
  fetch('../data/c/'+M.code+'.json').then(function(r){return r.json()}).then(function(D){var L=[],c=D.rating_cur||{},st=D.rating_status,n=D.notes_raw||{},S=D.stale||{};
    if(st&&st.label)L.push('신용등급: '+st.label+(st.date?' ('+d(st.date)+')':''));
    else if(c.grade&&(c.grade!==M.grade||(c.outlook||'')!==M.outlook))L.push('신용등급: 작성 때 '+M.grade+' '+M.outlook+', 지금 '+c.grade+' '+(c.outlook||'')+' ('+(c.agency||'')+' '+d(c.disc_dt)+')');
    var nw=(S.rcept_no&&S.rcept_no>M.rcept)?S:(n.rcept_no&&n.rcept_no>M.rcept)?n:null;if(nw)L.push('최신 보고서: '+(nw.report_nm||'새 보고서')+'가 나왔음. 이 자료는 '+M.report+' 기준임');
    if(!L.length)return;var e=$('chg');e.textContent='';var b=document.createElement('b');b.textContent='작성 뒤 바뀐 것이 있음';e.appendChild(b);L.forEach(function(t){var p=document.createElement('p');p.textContent=t;e.appendChild(p)});e.hidden=false}).catch(function(){});
})();
