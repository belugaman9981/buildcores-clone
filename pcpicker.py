"""BuildPicker (local). Run: python buildpicker.py  ->  http://127.0.0.1:8000
Needs env var DEEPSEEK_API_KEY. Uses only the standard library."""
import json, os, re, urllib.parse, urllib.request, urllib.error
from html import unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = os.environ.get("DEEPSEEK_API_KEY")
MODEL = os.environ.get("MODEL", "deepseek-chat")
PORT = int(os.environ.get("PORT", "8000"))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}


def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(500000).decode("utf-8", "ignore")


def strip(html):
    html = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def search(q, n=5):
    """DuckDuckGo HTML search -> [(url, title, snippet)]. Returns [] if blocked."""
    try:
        html = http_get("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q))
    except Exception:
        return []
    out = []
    pat = r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>'
    for m in re.finditer(pat, html, re.S):
        href = m.group(1)
        u = re.search(r"uddg=([^&]+)", href)
        if u:
            href = urllib.parse.unquote(u.group(1))
        out.append((href, strip(m.group(2)), strip(m.group(3))))
        if len(out) >= n:
            break
    return out


def resolve(q):
    """Turn an Amazon link/ASIN into a product title if possible."""
    m = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", q) or re.fullmatch(r"\s*(B0[A-Z0-9]{8})\s*", q)
    if not m:
        return q
    asin = m.group(1)
    try:
        t = re.search(r'id="productTitle"[^>]*>(.*?)</span>', http_get("https://www.amazon.com/dp/" + asin), re.S)
        if t:
            return strip(t.group(1))
    except Exception:
        pass
    return asin


def chat(prompt):
    body = json.dumps({"model": MODEL, "temperature": 0.1,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", body,
                                 {"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)["choices"][0]["message"]["content"].strip()


def lookup(q, cat, fields):
    name = resolve(q)
    hits = search(name + " specifications")
    ctx = [f"{t}\n{s}\n{u}" for u, t, s in hits]
    pages = 0
    for u, _, _ in hits:  # read the top two non-Amazon pages for real spec tables
        if pages >= 2:
            break
        if "amazon." in u:
            continue
        try:
            ctx.append("PAGE " + u + ":\n" + strip(http_get(u))[:5000])
            pages += 1
        except Exception:
            pass
    if not ctx:
        ctx = ["(web search returned nothing; use only the product name)"]
    text = chat(
        f"Product: {name}\nCategory: {cat}\n\nWeb results:\n" + "\n\n".join(ctx)[:14000] +
        "\n\nReturn ONLY a JSON object with keys: name (full product title), price (USD number from the "
        "results, or empty string if not shown), and these spec keys: " + "; ".join(fields) +
        ". Numbers without units. Socket like AM5 or LGA1700. Form factor as ATX, mATX or ITX. For a "
        "cooler give a comma list of every supported socket. Use an empty string for anything the "
        "results don't support. Do not guess.")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("Model didn't return specs: " + text[:200])
    return json.loads(m.group(0))


def review(desc):
    names = []
    for line in desc.splitlines():
        if ": " in line:
            names.append(re.sub(r"\s*\(http\S*\)", "", line.split(": ", 1)[1].split(" | ")[0]))
    queries = [n + " compatibility known issues" for n in names[:5]]
    if len(names) >= 2:
        queries.append(" ".join(names[:2]) + " compatible BIOS support")
    ctx = []
    for q in queries[:6]:
        ctx += [f"[{q}] {t}: {s}" for _, t, s in search(q, 4)]
    return chat(
        "Review this PC build for compatibility. Use the web snippets plus your own knowledge: socket and "
        "chipset, BIOS version needed for the CPU, RAM type and speeds, PCIe/M.2, case clearances, PSU "
        "wattage and connectors, known issues. Verdict first (works / works with caveats / won't work), "
        "then short bullets. Say what you couldn't verify.\n\nBUILD:\n" + desc +
        "\n\nWEB SNIPPETS:\n" + "\n".join(ctx)[:12000])


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._send(200, PAGE, "text/html; charset=utf-8")

    def do_POST(self):
        try:
            if not KEY:
                raise RuntimeError("DEEPSEEK_API_KEY is not set")
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/api/lookup":
                out = lookup(data["q"], data["cat"], data["fields"])
            elif self.path == "/api/review":
                out = {"text": review(data["desc"])}
            else:
                return self._send(404, json.dumps({"error": "not found"}))
            self._send(200, json.dumps(out))
        except urllib.error.HTTPError as e:
            self._send(502, json.dumps({"error": f"API {e.code}: {e.read().decode()[:300]}"}))
        except Exception as e:
            self._send(500, json.dumps({"error": str(e)}))

    def log_message(self, *a):
        pass


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BuildPicker</title>
<style>
:root{--bg:#f4f5f7;--card:#fff;--tx:#14171c;--mu:#6a7380;--bd:#dde1e7;--ac:#2f6bff;--ok:#12a150;--bad:#d92d3a;--warn:#c78500}
@media(prefers-color-scheme:dark){:root{--bg:#0f1115;--card:#181b21;--tx:#e8ebf0;--mu:#8b94a3;--bd:#2a2f38;--ac:#5b8cff;--ok:#3ecf7a;--bad:#ff6670;--warn:#f0b43a;color-scheme:dark}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.45 system-ui,Segoe UI,sans-serif;padding:16px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:14px;text-transform:uppercase;letter-spacing:.06em;color:var(--mu);margin:0 0 10px}
.sub{color:var(--mu);margin-bottom:16px}.grid{display:grid;gap:14px;grid-template-columns:1fr;max-width:1100px;margin:auto}
@media(min-width:860px){.grid{grid-template-columns:1.2fr 1fr}}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px}
.slot{display:flex;align-items:center;gap:10px;padding:9px 0;border-bottom:1px solid var(--bd)}.slot:last-child{border:0}
.slot b{width:92px;flex:none;font-size:13px;color:var(--mu)}
.nm{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.nm.e{color:var(--mu)}
button,select,input{font:inherit;color:var(--tx);background:var(--bg);border:1px solid var(--bd);border-radius:8px;padding:7px 10px}
button{cursor:pointer}button.p{background:var(--ac);border-color:var(--ac);color:#fff}button.x{padding:3px 8px;color:var(--mu)}
button:disabled{opacity:.6;cursor:wait}
.row{display:grid;gap:8px;grid-template-columns:1fr 1fr;margin-top:8px}.w{grid-column:1/-1}
input,select{width:100%}label{font-size:12px;color:var(--mu);display:block;margin-bottom:2px}
.chk{display:flex;gap:8px;padding:6px 0;font-size:14px}.chk i{font-style:normal;flex:none;width:18px}
.ok i{color:var(--ok)}.bad i{color:var(--bad)}.warn i{color:var(--warn)}
.tot{display:flex;justify-content:space-between;font-weight:600;margin-top:10px}
.lib{max-height:240px;overflow:auto;margin-top:10px;border-top:1px solid var(--bd)}
.li{display:flex;gap:8px;align-items:center;padding:6px 0;border-bottom:1px solid var(--bd);font-size:13px}
.li span{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}a{color:var(--ac)}
#rvout{white-space:pre-wrap;font-size:14px;margin-top:10px}
</style></head><body>
<div style="max-width:1100px;margin:auto"><h1>BuildPicker</h1>
<div class="sub">Paste an Amazon link, ASIN or part name. It searches the web and fills in the specs.</div></div>
<div class="grid">
<div class="card"><h2>Your build</h2><div id="slots"></div>
<div class="tot"><span>Total</span><span id="total">$0.00</span></div>
<div class="tot" style="font-weight:400;color:var(--mu)"><span>Estimated draw</span><span id="draw">0 W</span></div></div>
<div>
<div class="card" style="margin-bottom:14px"><h2>Compatibility</h2><div id="checks"></div>
<button id="rv" style="margin-top:10px">Web-check this build</button><div id="rvout"></div></div>
<div class="card"><h2>Add a part</h2>
<div class="row">
<div><label>Category</label><select id="cat"></select></div>
<div><label>Price ($)</label><input id="price" type="number" step="0.01"></div>
<div class="w"><label>Amazon link, ASIN or part name</label><input id="q" placeholder="https://www.amazon.com/dp/B0BTZB7F88"></div>
<div class="w"><button class="p" id="look" style="width:100%">Look up on the web</button></div>
<div class="w"><label>Name</label><input id="name"></div>
</div><div class="row" id="specs"></div>
<div style="margin-top:10px"><button class="p" id="add">Save part</button></div>
<div class="lib" id="lib"></div></div></div></div>
<script>
const C={cpu:['CPU',['socket','tdp']],mb:['Motherboard',['socket','ram','form']],ram:['Memory',['ram']],gpu:['GPU',['len','tdp']],sto:['Storage',[]],psu:['PSU',['watts']],case:['Case',['form','gpumax','coolmax']],cool:['Cooler',['socket','height']]};
const L={socket:'Socket (cooler: comma list)',tdp:'Power draw (W)',ram:'Memory type (DDR4/DDR5)',form:'Size (ATX/mATX/ITX)',len:'Length (mm)',watts:'Wattage (W)',gpumax:'Max GPU length (mm)',coolmax:'Max cooler height (mm)',height:'Height (mm)'};
const FR={ITX:1,mATX:2,ATX:3};
let parts=[],sel={};
try{parts=JSON.parse(localStorage.getItem('bp_parts')||'[]');sel=JSON.parse(localStorage.getItem('bp_sel')||'{}')}catch(e){}
const $=id=>document.getElementById(id);
const save=()=>{try{localStorage.setItem('bp_parts',JSON.stringify(parts));localStorage.setItem('bp_sel',JSON.stringify(sel))}catch(e){}};
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const api=async(p,b)=>{const r=await fetch(p,{method:'POST',body:JSON.stringify(b)});const j=await r.json();if(!r.ok)throw new Error(j.error||'Request failed');return j};
function fields(){const f=C[$('cat').value][1];$('specs').innerHTML=f.map(k=>`<div><label>${L[k]}</label><input data-k="${k}"></div>`).join('')}
$('cat').innerHTML=Object.entries(C).map(([k,v])=>`<option value="${k}">${v[0]}</option>`).join('');
$('cat').onchange=fields;fields();
$('look').onclick=async()=>{const q=$('q').value.trim();if(!q)return;const b=$('look');b.disabled=true;b.textContent='Searching the web…';
try{const cat=$('cat').value,r=await api('/api/lookup',{q,cat:C[cat][0],fields:C[cat][1].map(k=>k+' ('+L[k]+')')});
if(r.name)$('name').value=r.name;if(r.price!==''&&r.price!=null)$('price').value=r.price;
document.querySelectorAll('#specs input').forEach(i=>{const v=r[i.dataset.k];i.value=(v==null?'':v)})}
catch(e){alert('Lookup failed: '+e.message)}b.disabled=false;b.textContent='Look up on the web'};
$('add').onclick=()=>{const name=$('name').value.trim()||$('q').value.trim();if(!name)return;const spec={};
document.querySelectorAll('#specs input').forEach(i=>spec[i.dataset.k]=i.value.trim());
const q=$('q').value.trim();
parts.push({id:Date.now(),cat:$('cat').value,name,price:parseFloat($('price').value)||0,url:/^https?:/.test(q)?q:'',spec});
['name','price','q'].forEach(i=>$(i).value='');fields();save();render()};
const part=c=>parts.find(p=>p.id===sel[c]);
function checks(){const o=[],g=c=>part(c),n=(c,k)=>parseFloat(g(c)?.spec[k])||0,add=(t,m)=>o.push([t,m]);
const cpu=g('cpu'),mb=g('mb'),ram=g('ram'),gpu=g('gpu'),psu=g('psu'),cs=g('case'),co=g('cool');
if(cpu&&mb){const a=(cpu.spec.socket||'').toUpperCase(),b=(mb.spec.socket||'').toUpperCase();
if(!a||!b)add('warn','CPU/motherboard socket missing.');else add(a===b?'ok':'bad',a===b?`CPU and board share socket ${a}.`:`Socket mismatch: CPU ${a} vs board ${b}.`)}
if(mb&&ram){const a=(mb.spec.ram||'').toUpperCase(),b=(ram.spec.ram||'').toUpperCase();
if(!a||!b)add('warn','Memory type missing on board or RAM.');else add(a===b?'ok':'bad',a===b?`Board and RAM are both ${a}.`:`RAM mismatch: board takes ${a}, memory is ${b}.`)}
if(mb&&cs){const a=FR[mb.spec.form],b=FR[cs.spec.form];
if(!a||!b)add('warn','Board or case size missing.');else add(a<=b?'ok':'bad',a<=b?`${mb.spec.form} board fits a ${cs.spec.form} case.`:`${mb.spec.form} board is too big for a ${cs.spec.form} case.`)}
if(gpu&&cs){const l=n('gpu','len'),m=n('case','gpumax');
if(!l||!m)add('warn','GPU length or case GPU clearance missing.');else add(l<=m?'ok':'bad',l<=m?`GPU (${l} mm) fits with ${m-l} mm to spare.`:`GPU is ${l} mm but case allows ${m} mm.`)}
if(co&&cpu){const s=(co.spec.socket||'').toUpperCase().split(/[ ,\/]+/),c=(cpu.spec.socket||'').toUpperCase();
if(!c||!s[0])add('warn','Cooler or CPU socket missing.');else add(s.includes(c)?'ok':'bad',s.includes(c)?`Cooler supports ${c}.`:`Cooler doesn’t list ${c} support.`)}
if(co&&cs){const h=n('cool','height'),m=n('case','coolmax');
if(!h||!m)add('warn','Cooler height or case cooler clearance missing.');else add(h<=m?'ok':'bad',h<=m?`Cooler (${h} mm) fits the case.`:`Cooler is ${h} mm but case allows ${m} mm.`)}
const d=draw();
if(psu){const w=n('psu','watts');if(!w)add('warn','PSU wattage missing.');else{const need=Math.ceil(d*1.3);add(w>=need?'ok':w>=d?'warn':'bad',w>=need?`${w} W PSU has headroom for ~${d} W draw.`:w>=d?`${w} W PSU is tight for ~${d} W; aim for ${need} W+.`:`${w} W PSU is below the ~${d} W estimated draw.`)}}
if(!o.length)add('warn','Pick two or more related parts to see checks.');return o}
function draw(){let t=0;['cpu','gpu'].forEach(c=>t+=(parseFloat(part(c)?.spec.tdp)||0));return t+(sel.mb?50:0)+(sel.ram?10:0)+(sel.sto?10:0)+(sel.cool?10:0)}
function render(){
$('slots').innerHTML=Object.entries(C).map(([k,v])=>{const p=part(k),opts=parts.filter(x=>x.cat===k);
return `<div class="slot"><b>${v[0]}</b><div class="nm ${p?'':'e'}">${p?esc(p.name):'Not chosen'}</div>`+
(opts.length?`<select data-c="${k}" style="width:auto;max-width:110px"><option value="">${p?'Change':'Choose'}</option>${opts.map(o=>`<option value="${o.id}">${esc(o.name.slice(0,40))}</option>`).join('')}</select>`:'')+
(p?`<span>$${p.price.toFixed(2)}</span><button class="x" data-r="${k}">✕</button>`:'')+`</div>`}).join('');
document.querySelectorAll('[data-c]').forEach(s=>s.onchange=()=>{if(s.value){sel[s.dataset.c]=+s.value;save();render()}});
document.querySelectorAll('[data-r]').forEach(b=>b.onclick=()=>{delete sel[b.dataset.r];save();render()});
$('total').textContent='$'+Object.keys(sel).reduce((a,k)=>a+(part(k)?.price||0),0).toFixed(2);
$('draw').textContent=draw()+' W';
const ic={ok:'✓',bad:'✕',warn:'!'};
$('checks').innerHTML=checks().map(([t,m])=>`<div class="chk ${t}"><i>${ic[t]}</i><span>${m}</span></div>`).join('');
$('lib').innerHTML=parts.map(p=>`<div class="li"><span>${C[p.cat][0]}: ${p.url?`<a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.name)}</a>`:esc(p.name)}</span><button class="x" data-d="${p.id}">Delete</button></div>`).join('')||'<div style="color:var(--mu);padding-top:8px;font-size:13px">No saved parts yet.</div>';
document.querySelectorAll('[data-d]').forEach(b=>b.onclick=()=>{const id=+b.dataset.d;parts=parts.filter(p=>p.id!==id);for(const k in sel)if(sel[k]===id)delete sel[k];save();render()})}
$('rv').onclick=async()=>{const ks=Object.keys(sel).filter(k=>part(k));if(ks.length<2){$('rvout').textContent='Pick at least two parts first.';return}
const desc=ks.map(k=>C[k][0]+': '+part(k).name+(part(k).url?' ('+part(k).url+')':'')+' | specs '+JSON.stringify(part(k).spec)).join('\n');
const b=$('rv');b.disabled=true;$('rvout').textContent='Searching the web…';
try{$('rvout').textContent=(await api('/api/review',{desc})).text}catch(e){$('rvout').textContent='Review failed: '+e.message}b.disabled=false};
render();
</script></body></html>"""

if __name__ == "__main__":
    if not KEY:
        print("Set DEEPSEEK_API_KEY first.")
    print(f"BuildPicker running at http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()