/* YCM presentation key. Casual lock only: this is a static site, so it is not strong security. */
(function(){
var H='fa5a8fbbf75dbb2b18e9719804d4c2dabf41cd7e3b3ae618fbcbbb6acca130bb',SALT='ycm-pres:',MAX=3,LOCK=10*60*1000;
var K_OK='ycm_ok',K_FAIL='ycm_fail',K_UNTIL='ycm_until';
var isDeck=/\/presentation\.html$/.test(location.pathname);
function ls(k,v){try{if(v===undefined)return localStorage.getItem(k);if(v===null)localStorage.removeItem(k);else localStorage.setItem(k,v)}catch(e){return null}}
function ok(v){try{if(v===undefined)return sessionStorage.getItem(K_OK)==='1';sessionStorage.setItem(K_OK,'1')}catch(e){return false}}
function lang(){var l=(document.documentElement.lang||'').toLowerCase();if(l.indexOf('ms')==0)return'ms';if(l.indexOf('en')==0)return'en';var d=document.documentElement.getAttribute('data-lang');return d==='en'||d==='ms'?d:'zh'}
var T={zh:{t:'请输入 4 位密码',s:'Enter 4-digit key',go:'确认',cancel:'取消',home:'回主页',bad:'密码不对，还有 {n} 次机会',lock:'已锁定，请 {m} 后再试',min:'分',sec:'秒'},
en:{t:'Enter 4-digit key',s:'',go:'Open',cancel:'Cancel',home:'Back to home',bad:'Wrong key. {n} tries left',lock:'Locked. Try again in {m}',min:'min',sec:'sec'},
ms:{t:'Masukkan kunci 4 digit',s:'',go:'Buka',cancel:'Batal',home:'Balik ke laman utama',bad:'Kunci salah. Tinggal {n} percubaan',lock:'Dikunci. Cuba lagi dalam {m}',min:'min',sec:'saat'}};
async function hash(p){var b=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(SALT+p));return Array.from(new Uint8Array(b)).map(function(x){return('0'+x.toString(16)).slice(-2)}).join('')}
function left(){var u=+ls(K_UNTIL)||0,n=Date.now();if(u&&n>=u){ls(K_UNTIL,null);ls(K_FAIL,null);return 0}return u>n?u-n:0}
function fmt(ms,t){var s=Math.ceil(ms/1000),m=Math.floor(s/60);return m+' '+t.min+' '+('0'+(s%60)).slice(-2)+' '+t.sec}
var box;
function show(done,isPage){
 var t=T[lang()];if(box)return;
 var st=document.createElement('style');st.textContent='#ycmg{position:fixed;inset:0;z-index:99999;background:rgba(10,10,10,.82);display:flex;align-items:center;justify-content:center;font-family:"Open Sans","Noto Sans SC",system-ui,sans-serif}#ycmg .b{background:#1a1a1a;color:#fff;border:1px solid #C8973A;border-radius:14px;padding:22px 24px;width:min(86vw,320px);text-align:center;box-shadow:0 10px 40px rgba(0,0,0,.5)}#ycmg h3{margin:0 0 4px;font-size:1.05rem;color:#C8973A}#ycmg .s{font-size:.8rem;opacity:.7;margin-bottom:12px;min-height:1em}#ycmg input{width:9em;font-size:1.6rem;letter-spacing:.5em;text-align:center;padding:6px 4px 6px 10px;border-radius:8px;border:1px solid #666;background:#111;color:#fff}#ycmg input:focus{outline:2px solid #C8973A}#ycmg .m{min-height:1.4em;margin:10px 0 4px;font-size:.85rem;color:#ff8a8a}#ycmg button,#ycmg a.h{display:inline-block;margin:6px 4px 0;padding:8px 18px;border-radius:999px;border:1px solid #C8973A;background:transparent;color:#C8973A;font-size:.9rem;cursor:pointer;text-decoration:none}#ycmg button.go{background:#D71920;border-color:#D71920;color:#fff}#ycmg button:disabled{opacity:.4;cursor:not-allowed}';
 document.head.appendChild(st);
 box=document.createElement('div');box.id='ycmg';box.setAttribute('role','dialog');box.setAttribute('aria-modal','true');
 box.innerHTML='<div class="b"><h3>'+t.t+'</h3><div class="s">'+t.s+'</div><input type="password" inputmode="numeric" pattern="[0-9]*" maxlength="4" autocomplete="off" aria-label="'+t.t+'"><div class="m" aria-live="polite"></div><div>'+(isPage?'<a class="h" href="/">'+t.home+'</a>':'<button type="button" class="x">'+t.cancel+'</button>')+'<button type="button" class="go">'+t.go+'</button></div></div>';
 document.body.appendChild(box);
 var inp=box.querySelector('input'),msg=box.querySelector('.m'),go=box.querySelector('.go'),tick;
 function state(){var l=left();if(l>0){inp.disabled=true;go.disabled=true;msg.textContent=t.lock.replace('{m}',fmt(l,t));if(!tick)tick=setInterval(state,1000)}else{if(tick){clearInterval(tick);tick=null}inp.disabled=false;go.disabled=false;if(/\{|:/.test(msg.textContent)&&msg.dataset.lk){msg.textContent='';delete msg.dataset.lk}}
  if(l>0)msg.dataset.lk='1'}
 function close(){if(tick)clearInterval(tick);box.remove();box=null;st.remove()}
 async function submit(){if(left()>0)return state();var v=inp.value.replace(/\D/g,'');if(v.length!==4){msg.textContent=t.bad.replace('{n}',MAX-(+ls(K_FAIL)||0));return}
  var h=await hash(v);
  if(h===H){ls(K_FAIL,null);ls(K_UNTIL,null);ok(1);close();done();return}
  var f=(+ls(K_FAIL)||0)+1;ls(K_FAIL,String(f));inp.value='';
  if(f>=MAX){ls(K_UNTIL,String(Date.now()+LOCK));state()}else{msg.textContent=t.bad.replace('{n}',MAX-f);inp.focus()}}
 go.onclick=submit;inp.addEventListener('keydown',function(e){if(e.key==='Enter')submit()});
 var x=box.querySelector('.x');if(x)x.onclick=close;
 if(!isPage)box.addEventListener('keydown',function(e){if(e.key==='Escape')close()});
 state();if(!inp.disabled)setTimeout(function(){inp.focus()},50);
}
if(isDeck){
 if(!ok()){
  var hide=document.createElement('style');hide.id='ycmhide';hide.textContent='html{visibility:hidden!important}#ycmg,#ycmg *{visibility:visible!important}';document.head.appendChild(hide);
  var run=function(){show(function(){var h=document.getElementById('ycmhide');if(h)h.remove()},true)};
  if(document.body)run();else document.addEventListener('DOMContentLoaded',run);
 }
}else{
 document.addEventListener('click',function(e){
  var a=e.target.closest&&e.target.closest('a[href$="presentation.html"],a[href*="presentation.html#"]');if(!a)return;
  if(e.metaKey||e.ctrlKey||e.shiftKey||e.button===1){e.preventDefault();return}
  var url=a.href;if(ok())return;
  e.preventDefault();show(function(){location.href=url},false);
 });
}
})();
