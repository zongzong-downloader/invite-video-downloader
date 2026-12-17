"""Static frontend served by the backend; no token is persisted in browser."""

# Raw string: the inline JavaScript contains backslash escapes (e.g. '\n')
# that must reach the browser verbatim. A plain Python string would turn
# '\n' into a real newline inside a JS string literal, which is a syntax
# error that silently kills the whole script (empty format list, dead
# button). See docs/INCIDENTS.md, 2026-12-15 frontend entry.
HTML = r"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>邀請制影片下載</title>
<style>body{font-family:system-ui,sans-serif;max-width:640px;margin:40px auto;padding:0 16px;line-height:1.6}
label{display:block;margin-top:14px;font-weight:600}input,select{width:100%;padding:10px;margin-top:4px;box-sizing:border-box}
button{margin-top:18px;padding:12px 20px;width:100%;font-size:16px;cursor:pointer}
button:disabled{cursor:wait;opacity:.65}#msg{margin-top:16px;white-space:pre-wrap}</style></head><body>
<h1>邀請制影片下載</h1>
<p>一人一組專屬權杖，不用設密碼，權杖不會過期。第一次使用需等管理員通過。</p>
<p>已實測支援：YouTube 公開影片、Bilibili 公開影片、TikTok 公開影片、IG 公開 reel／share 連結（share 偶爾跳登入牆，失敗改貼 reel 原始連結）、直接影片檔案連結。私人帳號與需登入內容不支援。</p>
<label>你的名字<input id="name" autocomplete="name"></label>
<label>權杖<input id="token" type="password" autocomplete="off"></label>
<label style="font-weight:400"><input id="remember" type="checkbox" style="width:auto"> 記住我的名字與權杖（只存在這台裝置的瀏覽器裡，公用電腦請勿勾選）</label>
<button id="clear" type="button" style="margin-top:8px">清除已記住的權杖</button>
<label>影片連結<input id="url" placeholder="貼上 YouTube / Bilibili / TikTok / IG reel 公開影片連結"></label>
<label>匯出類型<select id="kind">
<option value="video">影片</option><option value="audio">音頻</option>
<option value="subtitle">字幕</option></select></label>
<label>格式<select id="fmt">
<option value="mp4">mp4</option><option value="mkv">mkv</option>
<option value="webm">webm</option><option value="mov">mov</option></select></label>
<button id="go">開始下載</button><div id="msg" role="status"></div>
<script>
const formats={video:['mp4','mkv','webm','mov'],audio:['mp3','m4a','opus','wav','flac'],subtitle:['srt','vtt','ass']};
const kindEl=document.getElementById('kind'),fmtEl=document.getElementById('fmt'),msg=document.getElementById('msg'),go=document.getElementById('go');
function fill(){fmtEl.replaceChildren(...formats[kindEl.value].map(f=>{const o=document.createElement('option');o.value=f;o.textContent=f;return o}))}
kindEl.onchange=fill;fill();
const nameEl=document.getElementById('name'),tokenEl=document.getElementById('token'),rememberEl=document.getElementById('remember');
try{const saved=JSON.parse(localStorage.getItem('dl-remember')||'null');if(saved){nameEl.value=saved.name||'';tokenEl.value=saved.token||'';rememberEl.checked=true}}catch(e){}
document.getElementById('clear').onclick=()=>{try{localStorage.removeItem('dl-remember')}catch(e){}nameEl.value='';tokenEl.value='';rememberEl.checked=false;msg.textContent='已清除這台裝置記住的名字與權杖。'};
go.onclick=async()=>{
  go.disabled=true;msg.textContent='處理中，請稍等…（免費主機第一次喚醒可能要等約一分鐘）';
  const body={name:nameEl.value,token:tokenEl.value.trim(),url:document.getElementById('url').value.trim(),kind:kindEl.value,format:fmtEl.value};
  try{if(rememberEl.checked){localStorage.setItem('dl-remember',JSON.stringify({name:body.name,token:body.token}))}else{localStorage.removeItem('dl-remember')}}catch(e){}
  try{
    const r=await fetch('/api/download',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const d=await r.json();
    if(r.status===202&&d.job_id){
      msg.textContent='已排隊，奴隸的電腦正在抓，請稍等…';
      for(let i=0;i<120;i++){
        await new Promise(res=>setTimeout(res,5000));
        const sr=await fetch('/api/jobs/'+d.job_id+'?token='+encodeURIComponent(body.token));
        const sd=await sr.json();
        if(sd.status==='done'){
          const link=document.createElement('a');link.href='/api/file/'+d.job_id+'?token='+encodeURIComponent(body.token);link.textContent='點此下載檔案';
          msg.replaceChildren(document.createTextNode('完成：'+sd.filename+'\n'),link);return;
        }
        if(sd.status==='failed'){msg.textContent=sd.error||'下載失敗';return}
        msg.textContent=sd.status==='queued'&&i>=24?'排隊超過兩分鐘：抓取端可能離線，工作還在佇列裡，恢復後會自動處理；也可以稍後重新整理。':'處理中（'+sd.status+'），請稍等…';
      }
      msg.textContent='等了十分鐘還沒完成：抓取端可能離線或影片太大。工作編號 '+d.job_id+' 還在佇列裡，稍後重新整理或重新送出；一直這樣請通知管理員。';return;
    }
    if(!r.ok){msg.textContent=d.error||'失敗';return}
    const link=document.createElement('a');link.href=d.download_url;link.textContent='點此下載檔案';
    msg.replaceChildren(document.createTextNode('完成：'+d.filename+'\n'),link);
  }catch(e){msg.textContent='連線失敗，請稍後再試'}
  finally{go.disabled=false}
};
</script></body></html>"""
