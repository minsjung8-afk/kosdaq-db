/* HTML 저장(2026-12-30) — 상세자료 창과 요약자료 창이 함께 쓴다. 인터넷 없이도 그대로 열리는 파일 하나로 저장:
   공용 모양(style.css)을 파일 안에 넣고, 스크립트·단추 막대·상대 주소를 빼고 사진은 줄여서 파일 안에 넣는다. 사진은 /api/img가 회사 자료에 실린 주소만 중계해 준다 */
(function(){
  var O=location.origin;
  function shrink(b){return new Promise(function(ok,no){var u=URL.createObjectURL(b),i=new Image();i.onerror=function(){URL.revokeObjectURL(u);no(Error('img'))};
    i.onload=function(){var k=Math.min(1,640/i.naturalWidth),c=document.createElement('canvas');c.width=Math.round(i.naturalWidth*k)||1;c.height=Math.round(i.naturalHeight*k)||1;var x=c.getContext('2d');x.fillStyle='#fff';x.fillRect(0,0,c.width,c.height);x.drawImage(i,0,0,c.width,c.height);URL.revokeObjectURL(u);try{ok(c.toDataURL('image/jpeg',.82))}catch(e){no(e)}};i.src=u})}
  function photo(img,code){var s=img.getAttribute('src')||'';if(!s||/^data:/.test(s))return Promise.resolve();
    var q=/\/api\/img\?u=/.test(s)?O+s.slice(s.indexOf('/api/img')):/^https?:/.test(s)&&s.indexOf(O+'/')!==0?O+'/api/img?c='+encodeURIComponent(code||'')+'&u='+encodeURIComponent(s):s,ab=window.AbortController?new AbortController():null,t=ab&&setTimeout(function(){ab.abort()},9000);
    return fetch(q,ab?{signal:ab.signal}:{}).then(function(r){if(!r.ok)throw Error(r.status);return r.blob()}).then(shrink).then(function(u){clearTimeout(t);img.setAttribute('src',u)})
      .catch(function(){clearTimeout(t);if(/^\//.test(s))img.setAttribute('src',O+s);if(!img.getAttribute('onerror'))img.setAttribute('onerror',"this.closest('figure').remove()")})}
  /* btn: 누른 단추, o: {name:회사 이름, kind:'상세자료'|'요약자료', code:회사 코드, drop:저장본에서 뺄 것(선택자)} */
  window.saveDoc=function(btn,o){var lb=btn.textContent;btn.disabled=true;btn.textContent='저장 중';
    var n=new Date(),p=function(v){return('0'+v).slice(-2)},day=n.getFullYear()+'-'+p(n.getMonth()+1)+'-'+p(n.getDate()),R=document.documentElement.cloneNode(true);
    [].forEach.call(R.querySelectorAll('script,link,'+o.drop),function(e){e.remove()});
    var h=document.createElement('p');h.setAttribute('style','margin:0 0 8px;font-size:11px;color:#6b7488');h.textContent=o.name+' · 심사참고 DB kosdaq-db.pages.dev · '+day.replace(/-/g,'.')+' 저장 · 원문은 DART·금감원에서 확인';var D=R.querySelector('.doc');D.insertBefore(h,D.firstChild);
    var I=[].slice.call(R.querySelectorAll('img'));I.forEach(function(i){i.removeAttribute('loading')});
    var S=[].map.call(document.querySelectorAll('link[rel=stylesheet]'),function(l){return fetch(l.href).then(function(r){if(!r.ok)throw Error('모양 파일 '+r.status);return r.text()}).then(function(t){var e=document.createElement('style');e.textContent=t;R.querySelector('head').appendChild(e)})});
    return Promise.all(S.concat(I.map(function(i){return photo(i,o.code)}))).then(function(){var a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['<!doctype html>\n'+R.outerHTML],{type:'text/html;charset=utf-8'}));a.download=o.name.replace(/[\\/:*?"<>|]/g,' ').trim()+'_'+o.kind+'_'+day+'.html';document.body.appendChild(a);a.click();a.remove();setTimeout(function(){URL.revokeObjectURL(a.href)},30000)})
    .catch(function(e){alert('HTML 저장 실패: '+(e&&e.message||e))}).then(function(){btn.disabled=false;btn.textContent=lb})};
})();
