import json, html, csv, os

BN_NUM = "০১২৩৪৫৬৭৮৯"


def to_markdown(doc):
    L = [f"# OCR result — job {doc['job']['id']}" + (f" ({doc['job']['tag']})" if doc['job'].get('tag') else ""), "",
         f"Pages: {doc['job']['pages']} · items: {len(doc['items'])} · issues: {len(doc['issues'])} "
         f"(errors {sum(i['severity']=='error' for i in doc['issues'])}, warnings {sum(i['severity']=='warning' for i in doc['issues'])}) · engine: {doc['job']['engine']}", ""]
    cur = None
    for it in doc["items"]:
        if it["page"] != cur:
            cur = it["page"]; L += [f"\n---\n## Page {cur}\n"]
        tag = f"[{it['id']}]"
        if it["kind"] == "mcq":
            L.append(f"**{it.get('number','')}.** {it.get('stem','')}  `{tag}`")
            for k, v in (it.get("options") or {}).items(): L.append(f"- {k}) {v}")
            if it.get("answer"): L.append(f"\n  *Answer: {it['answer']}*")
        elif it["kind"] == "creative":
            L.append(f"**{it.get('number','')}.** {it.get('stem') or it.get('text','')}  `{tag}`")
            for p in it.get("parts") or []: L.append(f"- {p.get('label','')}. {p.get('text','')} *({p.get('marks','')})*")
        elif it["kind"] == "answer_key":
            L.append("**Answer key:** " + ", ".join(f"{k}→{v}" for k, v in (it.get("answers") or {}).items()) + f"  `{tag}`")
        else:
            L.append(f"{it.get('text','')}  `{tag}`")
        if it.get("figure") and it["figure"].get("path"): L.append(f"\n![figure]({it['figure']['path']})")
        if it.get("issue_ids"):
            msgs = [i for i in doc["issues"] if i["id"] in it["issue_ids"]]
            L.append("\n> ⚠ **needs review** (" + ", ".join(i["id"] for i in msgs) + "): " + "; ".join(i["message"] for i in msgs))
        L.append("")
    return "\n".join(L)


def issues_csv(doc, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["id", "severity", "code", "page", "column", "item_id", "message", "crop", "best_guess"])
        for i in doc["issues"]: w.writerow([i["id"], i["severity"], i["code"], i["page"], i["column"], i["item_id"], i["message"], i["crop"], i["best_guess"].replace("\n", " ")])


PAGE = r"""<!doctype html><html lang="bn"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OCR review</title>
<style>
:root{--bg:#fff;--fg:#1a1a1a;--mut:#666;--card:#f6f6f4;--bd:#ddd;--err:#c0392b;--warn:#b9770e;--info:#2874a6}
@media (prefers-color-scheme:dark){:root{--bg:#161616;--fg:#eee;--mut:#aaa;--card:#222;--bd:#3a3a3a;--err:#ff7b6b;--warn:#f0b85a;--info:#6cb4ee}}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,"Noto Sans Bengali",sans-serif}
header{padding:14px 20px;border-bottom:1px solid var(--bd);position:sticky;top:0;background:var(--bg);z-index:5}
h1{font-size:18px;margin:0 0 6px}.stats span{margin-right:14px;color:var(--mut)}
nav button{padding:6px 12px;margin-right:6px;border:1px solid var(--bd);background:var(--card);color:var(--fg);border-radius:6px;cursor:pointer}
nav button.on{border-color:var(--fg)}
main{padding:16px 20px;max-width:1200px;margin:auto}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}.bar input,.bar select{padding:6px 8px;border:1px solid var(--bd);border-radius:6px;background:var(--card);color:var(--fg)}
.card{background:var(--card);border:1px solid var(--bd);border-radius:8px;padding:12px;margin-bottom:12px}
.row{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:14px}@media(max-width:800px){.row{grid-template-columns:1fr}}
img.crop{max-width:100%;border:1px solid var(--bd);border-radius:4px;cursor:zoom-in}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;border:1px solid currentColor;margin-right:6px}
.error{color:var(--err)}.warning{color:var(--warn)}.info{color:var(--info)}
pre{white-space:pre-wrap;word-break:break-word;margin:6px 0;font:inherit}
.opt{margin-left:18px}.mut{color:var(--mut)}.flag{border-left:4px solid var(--warn)}
#big{position:fixed;inset:0;background:#000d;display:none;align-items:center;justify-content:center;z-index:9;overflow:auto}#big img{max-width:96vw;max-height:96vh}
</style></head><body>
<header><h1 id="t"></h1><div class="stats" id="stats"></div>
<nav style="margin-top:8px"><button id="bi" class="on">Issues</button><button id="bt">All items</button></nav></header>
<main><div class="bar" id="bar"></div><div id="list"></div></main><div id="big" onclick="this.style.display='none'"><img></div>
<script id="data" type="application/json">__DATA__</script>
<script>
window.MathJax={tex:{inlineMath:[['$','$']]},options:{skipHtmlTags:['script','noscript','style','textarea']}};
</script><script async src="https://cdnjs.cloudflare.com/ajax/libs/mathjax/3.2.2/es5/tex-chtml.js"></script>
<script>
const D=JSON.parse(document.getElementById('data').textContent);
const $=s=>document.querySelector(s), esc=s=>String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const byId=Object.fromEntries(D.items.map(i=>[i.id,i]));
$('#t').textContent='OCR review — job '+D.job.id+(D.job.tag?' ('+D.job.tag+')':'');
const c=k=>D.issues.filter(i=>i.severity===k).length;
$('#stats').innerHTML=`<span>${D.job.pages} pages</span><span>${D.items.length} items</span><span class=error>${c('error')} errors</span><span class=warning>${c('warning')} warnings</span><span class=info>${c('info')} info</span><span>engine: ${esc(D.job.engine)}</span>`;
let view='issues';
function itemHtml(it){
  let h=`<div><b>${esc(it.number?it.number+'.':'')}</b> <span class=mut>[${it.kind}] ${it.id}</span></div>`;
  if(it.kind==='mcq'){h+=`<pre>${esc(it.stem)}</pre>`;for(const[k,v]of Object.entries(it.options||{}))h+=`<div class=opt>${k}) ${esc(v)}</div>`;if(it.answer)h+=`<div class=mut>Answer: ${esc(it.answer)}</div>`}
  else if(it.kind==='creative'){h+=`<pre>${esc(it.stem||it.text)}</pre>`;for(const p of it.parts||[])h+=`<div class=opt>${esc(p.label)}. ${esc(p.text)} <span class=mut>(${esc(p.marks)})</span></div>`}
  else if(it.kind==='answer_key'){h+='<pre>'+Object.entries(it.answers||{}).map(([k,v])=>k+'→'+v).join('  ')+'</pre>'}
  else h+=`<pre>${esc(it.text)}</pre>`;
  return h}
function render(){
  const q=($('#q')?.value||'').toLowerCase(), sev=$('#sev')?.value||'', pg=$('#pg')?.value||'';
  let out='';
  if(view==='issues'){
    const L=D.issues.filter(i=>(!sev||i.severity===sev)&&(!pg||String(i.page)===pg)&&(!q||JSON.stringify(i).toLowerCase().includes(q)));
    out=`<div class=mut style="margin-bottom:8px">${L.length} issues</div>`+L.map(i=>`<div class=card><div><span class="pill ${i.severity}">${i.severity}</span><b>${i.code}</b> <span class=mut>${i.id} · page ${i.page??'-'} · column ${i.column??'-'} ${i.item_id?'· '+i.item_id:''}</span></div><div style="margin:6px 0">${esc(i.message)}</div><div class=row><div>${i.crop?`<img class=crop loading=lazy src="${i.crop}" onclick="big(this.src)">`:''}</div><div>${i.item_id&&byId[i.item_id]?itemHtml(byId[i.item_id]):(i.best_guess?'<pre>'+esc(i.best_guess)+'</pre>':'')}</div></div></div>`).join('');
  }else{
    const L=D.items.filter(i=>(!pg||String(i.page)===pg)&&(!q||JSON.stringify(i).toLowerCase().includes(q)));
    out=`<div class=mut style="margin-bottom:8px">${L.length} items</div>`+L.map(it=>`<div class="card ${it.issue_ids?'flag':''}"><span class=mut>page ${it.page}</span>${itemHtml(it)}${it.issue_ids?'<div class=warning>⚠ '+it.issue_ids.join(', ')+'</div>':''}${it.crop?`<details><summary class=mut>source crop</summary><img class=crop loading=lazy src="${it.crop}" onclick="big(this.src)"></details>`:''}</div>`).join('');
  }
  $('#list').innerHTML=out; if(window.MathJax&&MathJax.typesetPromise)MathJax.typesetPromise();
}
function big(s){$('#big img').src=s;$('#big').style.display='flex'}
const pages=[...new Set(D.items.map(i=>i.page))];
$('#bar').innerHTML=`<input id=q placeholder="search…"><select id=sev><option value="">all severities</option><option>error</option><option>warning</option><option>info</option></select><select id=pg><option value="">all pages</option>${pages.map(p=>`<option>${p}</option>`).join('')}</select>`;
['q','sev','pg'].forEach(i=>$('#'+i).addEventListener('input',render));
$('#bi').onclick=()=>{view='issues';$('#bi').className='on';$('#bt').className='';render()};
$('#bt').onclick=()=>{view='items';$('#bt').className='on';$('#bi').className='';render()};
render();
</script></body></html>"""


def write_all(doc, out):
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as f: json.dump(doc, f, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "result.md"), "w", encoding="utf-8") as f: f.write(to_markdown(doc))
    issues_csv(doc, os.path.join(out, "issues.csv"))
    data = json.dumps(doc, ensure_ascii=False).replace("</", "<\\/")
    with open(os.path.join(out, "review.html"), "w", encoding="utf-8") as f: f.write(PAGE.replace("__DATA__", data))
