 """BuildPicker (local). Run: python buildpicker.py  ->  http://127.0.0.1:8000
Needs env var DEEPSEEK_API_KEY. Uses only the standard library."""
import base64, datetime, hashlib, threading, time, traceback, json, os, re, urllib.parse, urllib.request, urllib.error
from html import unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = os.environ.get("DEEPSEEK_API_KEY")
MODEL = os.environ.get("MODEL", "deepseek-chat")
PORT = int(os.environ.get("PORT", "8000"))
CAT_DIR = os.environ.get("CATALOG_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalog"))
CATALOG = {}
for _k in ("cpu", "mb", "ram", "gpu", "sto", "psu", "case", "cool"):
    try:
        with open(os.path.join(CAT_DIR, _k + ".json"), encoding="utf-8") as _f:
            CATALOG[_k] = json.load(_f)
    except Exception:
        CATALOG[_k] = []


def catalog_match(ck, q):
    """Best OpenDB match for a pasted part name (None if nothing close)."""
    qt = set(re.findall(r"[a-z0-9]+", q.lower())) - {"amd", "intel", "nvidia", "the", "with", "for", "and"}
    if not qt:
        return None
    best, key = None, None
    for it in CATALOG.get(ck, []):
        nt = set(re.findall(r"[a-z0-9]+", it["n"].lower()))
        hit = len(qt & nt) / len(qt)
        if hit < 0.7:
            continue
        k = (hit, -len(nt - qt), it.get("y", 0))
        if key is None or k > key:
            best, key = it, k
    return best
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
    """Web search -> [(url, title, snippet)]. DuckDuckGo, then Bing if that returns nothing."""
    return _ddg(q, n) or _bing(q, n)


def _bing(q, n=5):
    try:
        html = http_get("https://www.bing.com/search?setlang=en&q=" + urllib.parse.quote(q))
    except Exception:
        return []
    out = []
    for m in re.finditer(r'<li class="b_algo".*?<h2[^>]*><a href="([^"]+)"[^>]*>(.*?)</a></h2>(.*?)</li>', html, re.S):
        href = m.group(1)
        u = re.search(r"[?&]u=a1([^&]+)", href)
        if u:
            try:
                b = u.group(1)
                href = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)).decode()
            except Exception:
                pass
        sn = re.search(r"<p[^>]*>(.*?)</p>", m.group(3), re.S)
        out.append((href, strip(m.group(2)), strip(sn.group(1)) if sn else ""))
        if len(out) >= n:
            break
    return out


def _ddg(q, n=5):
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


def lookup(q, cat, fields, ck=""):
    name = resolve(q)
    it = catalog_match(ck, name) if ck else None
    if it:  # found in the BuildCores OpenDB catalog: exact specs, no scraping
        return {"name": it["n"], "price": "", **it["s"]}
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


def suggest(cat, fields, build, tier=""):
    today = datetime.date.today()
    tiers = {"budget": "budget (cheapest good value)", "mid": "mid-range", "high": "high-end",
             "flagship": "flagship / best money can buy"}
    tier_txt = tiers.get(tier, "any budget, but lean toward what people actually buy new right now")
    ctx = []
    base = f"best {cat} {today.year}"
    qs = [f"{base} {build[:150]}" if build else base, f"{cat} newest generation {today.year} review"]
    if tier in tiers:
        qs.append(f"best {tier} {cat} {today.year}")
    for q in qs:
        ctx += [f"{t}: {s}" for _, t, s in search(q, 6)]
    if not ctx:
        raise ValueError("Web search returned nothing (probably blocked right now), so I won't guess from "
                         "old data. Try again in a minute, or add the part by pasting a name.")
    text = chat(
        f"Today is {today.isoformat()}. Suggest up to 6 {cat} products that are CURRENT generation and on sale "
        f"now. Tier: {tier_txt}. Build so far: {build or 'nothing else chosen yet'}.\n"
        "Rules: base picks on the web snippets below; prefer the newest generation they mention and skip "
        "anything a generation or more out of date unless the tier is budget. Must be compatible with the "
        "build above (same socket, memory type, size). Don't invent products or specs. Return ONLY a JSON "
        "array of objects with keys: name, price (USD number or empty string), and these spec keys: "
        + "; ".join(fields) + ". Numbers without units; socket like AM5; form as ATX, mATX or ITX. Leave a "
        "spec empty if the snippets don't support it.\n\nWEB SNIPPETS:\n" + "\n".join(ctx)[:12000])
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        raise ValueError("Model didn't return a list: " + text[:200])
    return json.loads(m.group(0))


IMG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "image_cache")
IMG_SEM = threading.Semaphore(3)
IMG_MISS = {}
IMG_HDR = {**UA, "Accept-Language": "en-US,en;q=0.9"}


def http_text(url, referer=None, timeout=15):
    h = dict(IMG_HDR, Accept="text/html,application/json,*/*;q=0.8")
    if referer:
        h["Referer"] = referer
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read(1500000).decode("utf-8", "ignore")


def http_bytes(url, timeout=12, limit=4000000):
    origin = "/".join(url.split("/")[:3]) + "/"
    h = dict(IMG_HDR, Accept="image/avif,image/webp,image/*,*/*;q=0.8", Referer=origin)
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read(limit)


def image_ext(b):
    if b[:3] == b"\xff\xd8\xff":
        return "jpg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    return ""


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def match_terms(name):
    """(brand/series words, model numbers) a result must mention to count as this part."""
    words = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", name)]
    skip = {"the", "with", "and", "for", "black", "white", "silver", "gray", "grey", "edition", "series", "gaming"}
    words = [w for w in words if w not in skip][:2]
    toks = []
    for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9.\-]*", name):
        if not re.search(r"\d", t) or re.match(r"(?i)^(m\.2|ddr\d|gddr\d|cl\d+|pcie|gen\d)", t):
            continue
        if re.match(r"(?i)^\d+(gb|tb|mb|g|w|mhz|mt|hz|mm|rpm|cm|v)$", t) or re.match(r"(?i)^\d+x\d+(gb|tb)?$", t) or re.fullmatch(r"(?i)\d*x\d*|\d+\.\d+", t):
            continue
        n = _norm(t)
        if (len(n) >= 3 or (len(n) == 2 and re.search(r"[a-z]", n) and re.search(r"\d", n))) and n not in toks:
            toks.append(n)
    return words, toks[:3]


def relevant(name, text):
    words, toks = match_terms(name)
    t = _norm(text)
    return bool(toks) and all(w in t for w in words) and all(k in t for k in toks)


def src_bing(q):
    html = http_text("https://www.bing.com/images/search?setlang=en&first=1&q=" + urllib.parse.quote(q + " product photo"))
    out = []
    for m in re.finditer(r'\bm="(\{[^"]*\})"', html):
        try:
            j = json.loads(unescape(m.group(1)))
        except Exception:
            continue
        u = j.get("murl")
        if u and u.startswith("http"):
            out.append((u, " ".join([j.get("t", ""), j.get("desc", ""), j.get("purl", ""), u])))
    if not out:
        t = re.search(r"<title>(.*?)</title>", html, re.S)
        print("[photos] Bing: no image results | page title:", (t.group(1).strip() if t else "none"))
    return out


def src_ddg(q):
    qq = urllib.parse.quote(q + " product")
    html = http_text("https://duckduckgo.com/?iax=images&ia=images&q=" + qq)
    m = re.search(r"vqd=[\"']?([\d-]+)", html)
    if not m:
        print("[photos] DuckDuckGo: no search token")
        return []
    j = json.loads(http_text("https://duckduckgo.com/i.js?o=json&l=us-en&p=1&q=" + qq + "&vqd=" + m.group(1),
                             referer="https://duckduckgo.com/"))
    return [(r["image"], " ".join([r.get("title", ""), r.get("url", ""), r["image"]]))
            for r in j.get("results", []) if r.get("image", "").startswith("http")]


IMG_SOURCES = [("Bing", src_bing), ("DuckDuckGo", src_ddg)]


def product_image(name):
    """Cached real-world photo for a part -> '/imgcache/<file>' or '' if none found."""
    key = hashlib.sha1(("v2|" + name.lower()).encode("utf-8")).hexdigest()[:16]
    os.makedirs(IMG_DIR, exist_ok=True)
    for ext in ("jpg", "png", "webp"):
        if os.path.exists(os.path.join(IMG_DIR, key + "." + ext)):
            return "/imgcache/" + key + "." + ext
    if time.time() - IMG_MISS.get(key, 0) < 600:
        return ""
    q = " ".join(re.sub(r"[()\[\],]", " ", name).split()[:12])
    with IMG_SEM:
        for label, fn in IMG_SOURCES:
            try:
                res = fn(q)
            except Exception as e:
                print("[photos]", label, "failed for", repr(name), "->", repr(e))
                continue
            good = [u for u, text in res if relevant(name, text)][:5]
            print("[photos]", label, repr(name), "->", len(res), "results,", len(good), "match the brand and model")
            for u in good:
                try:
                    b = http_bytes(u)
                    ext = image_ext(b)
                    if ext and len(b) > 8000:
                        with open(os.path.join(IMG_DIR, key + "." + ext), "wb") as f:
                            f.write(b)
                        return "/imgcache/" + key + "." + ext
                except Exception as e:
                    print("[photos] download failed:", u[:70], "->", repr(e)[:80])
    print("[photos] no photo found for", repr(name))
    IMG_MISS[key] = time.time()
    return ""


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        m = re.fullmatch(r"/catalog/(\w+)\.json", self.path.split("?")[0])
        if m:
            return self._send(200, json.dumps(CATALOG.get(m.group(1), []), separators=(",", ":")))
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/image":
            nm = (urllib.parse.parse_qs(u.query).get("name") or [""])[0].strip()
            return self._send(200, json.dumps({"url": product_image(nm) if nm else ""}))
        m = re.fullmatch(r"/imgcache/([0-9a-f]{16}\.(jpg|png|webp))", u.path)
        if m and os.path.exists(os.path.join(IMG_DIR, m.group(1))):
            with open(os.path.join(IMG_DIR, m.group(1)), "rb") as f:
                return self._send(200, f.read(), "image/" + ("jpeg" if m.group(2) == "jpg" else m.group(2)))
        self._send(200, PAGE, "text/html; charset=utf-8")

    def do_POST(self):
        try:
            if not KEY:
                raise RuntimeError("DEEPSEEK_API_KEY is not set")
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/api/lookup":
                out = lookup(data["q"], data["cat"], data["fields"], data.get("ck", ""))
            elif self.path == "/api/review":
                out = {"text": review(data["desc"])}
            elif self.path == "/api/suggest":
                out = suggest(data["cat"], data["fields"], data.get("build", ""), data.get("tier", ""))
            else:
                return self._send(404, json.dumps({"error": "not found"}))
            self._send(200, json.dumps(out))
        except urllib.error.HTTPError as e:
            traceback.print_exc()
            self._send(502, json.dumps({"error": f"API {e.code}: {e.read().decode()[:300]}"}))
        except Exception as e:
            traceback.print_exc()
            self._send(500, json.dumps({"error": str(e)}))

    def log_message(self, fmt, *a):
        print("request:", fmt % a)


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
#modal{position:fixed;inset:0;background:rgba(0,0,0,.5);display:none;align-items:center;justify-content:center;padding:16px}#modal.on{display:flex}
#mbox{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px;width:min(680px,100%);max-height:85vh;overflow:auto}
.opt{display:flex;gap:8px;align-items:center;padding:9px 0;border-bottom:1px solid var(--bd)}.opt .t{flex:1;min-width:0}.opt small{color:var(--mu);display:block}
.badge{font-size:12px;padding:2px 8px;border-radius:99px;border:1px solid var(--bd);white-space:nowrap}.badge.ok{color:var(--ok)}.badge.bad{color:var(--bad)}.badge.unk{color:var(--mu)}
.view{padding:0;height:min(60vh,520px);position:relative;overflow:hidden;background:#0e0f12}#cv{width:100%;height:100%;display:block}
#vmsg{position:absolute;left:12px;bottom:10px;color:#8b94a3;font-size:12px;pointer-events:none}
.th{width:48px;height:48px;border-radius:8px;background:#fff;border:1px solid var(--bd);object-fit:contain;flex:none;display:flex;align-items:center;justify-content:center;font-size:11px;color:#6a7380}
.teaser{width:84px;height:72px;border:1px solid var(--bd);border-radius:8px;background:#f3f5f7;display:grid;place-items:center;overflow:hidden;flex:none}
.teaser svg{width:100%;height:100%}.teaser img{width:100%;height:100%;object-fit:contain;background:#fff}
.teaser-wrap{width:100px;flex:none}.teaser-wrap.th-wrap{width:80px}.photo-credit{display:block;font-size:9px;line-height:1.2;color:var(--mu);margin-top:3px}
.teaser [hidden]{display:none}
.teaser.th{width:64px;height:56px}.teaser img.t3{background:#2a2f39;object-fit:contain}.teaser img[data-ph]{background:#fff}.opt{min-height:86px}.opt:hover{background:color-mix(in srgb,var(--ac) 7%,var(--card))}
.slot .nm small{display:block;color:var(--mu);font-size:12px}.slot a.buy{background:var(--ac);color:#fff;text-decoration:none;border-radius:8px;padding:6px 12px;font-size:13px}
.price-link{font-size:12px;white-space:normal;overflow-wrap:anywhere}
</style></head><body>
<div style="max-width:1100px;margin:auto"><h1>BuildPicker</h1>
<div class="sub">Paste an Amazon link, ASIN or part name. It searches the web and fills in the specs.</div></div>
<div class="grid">
<div class="card view" style="grid-column:1/-1"><canvas id="cv"></canvas><div id="vmsg"></div></div>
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
<div class="w"><label>Image URL (optional: right-click the listing photo, copy image address)</label><input id="img"></div>
</div><div class="row" id="specs"></div>
<div style="margin-top:10px"><button class="p" id="add">Save part</button></div>
<div class="lib" id="lib"></div></div></div></div>
<div id="modal"><div id="mbox"><div style="display:flex;justify-content:space-between;align-items:center"><h2 id="mtitle" style="margin:0"></h2><button class="x" id="mclose">Close</button></div>
<div style="display:flex;gap:8px;margin-top:10px"><input id="msearch" placeholder="Search parts (e.g. 9950X3D, X870, O11)"><select id="myear" style="width:auto"><option value="2023">2023+</option><option value="2020">2020+</option><option value="0">All years</option></select></div>
<label style="margin:8px 0;display:flex;gap:6px;align-items:center;font-size:13px"><input type="checkbox" id="mfit" style="width:auto"> Only parts that fit my build</label>
<div id="mlist"></div><div id="mmsg" style="color:var(--mu);font-size:13px;margin-top:8px"></div></div></div>
<div style="max-width:1100px;margin:14px auto;color:var(--mu);font-size:12px">Part data: BuildCores OpenDB (CC BY-NC-SA 4.0, non-commercial use). Compare prices on PCPartPicker; select the matching product and confirm retailer prices. Prices in this build are yours to enter.</div>
<script src="https://cdn.jsdelivr.net/npm/three@0.147.0/build/three.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/three@0.147.0/examples/js/controls/OrbitControls.js"></script>
<script>
const C={cpu:['CPU',['socket','tdp']],mb:['Motherboard',['socket','ram','form']],ram:['Memory',['ram']],gpu:['GPU',['len','tdp']],sto:['Storage',[]],psu:['PSU',['watts']],case:['Case',['form','gpumax','coolmax']],cool:['Cooler',['socket','height']]};
const L={socket:'Socket (cooler: comma list)',tdp:'Power draw (W)',ram:'Memory type (DDR4/DDR5)',form:'Size (ATX/mATX/ITX)',len:'Length (mm)',watts:'Wattage (W)',gpumax:'Max GPU length (mm)',coolmax:'Max cooler height (mm)',height:'Height (mm)'};
const FR={ITX:1,mATX:2,ATX:3,EATX:4};
let parts=[],sel={};
try{parts=JSON.parse(localStorage.getItem('bp_parts')||'[]');sel=JSON.parse(localStorage.getItem('bp_sel')||'{}')}catch(e){}
const $=id=>document.getElementById(id);
const save=()=>{try{localStorage.setItem('bp_parts',JSON.stringify(parts));localStorage.setItem('bp_sel',JSON.stringify(sel))}catch(e){}};
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const comparePrices=name=>`<a class="price-link" href="https://pcpartpicker.com/search/?q=${esc(encodeURIComponent(name))}" target="_blank" rel="noopener noreferrer" title="Search PCPartPicker for ${esc(name)}">Compare prices</a>`;
const api=async(p,b)=>{const r=await fetch(p,{method:'POST',body:JSON.stringify(b)});const j=await r.json();if(!r.ok)throw new Error(j.error||'Request failed');return j};
function fields(){const f=C[$('cat').value][1];$('specs').innerHTML=f.map(k=>`<div><label>${L[k]}</label><input data-k="${k}"></div>`).join('')}
$('cat').innerHTML=Object.entries(C).map(([k,v])=>`<option value="${k}">${v[0]}</option>`).join('');
$('cat').onchange=fields;fields();
$('look').onclick=async()=>{const q=$('q').value.trim();if(!q)return;const b=$('look');b.disabled=true;b.textContent='Searching the web…';
try{const cat=$('cat').value,r=await api('/api/lookup',{q,ck:cat,cat:C[cat][0],fields:C[cat][1].map(k=>k+' ('+L[k]+')')});
if(r.name)$('name').value=r.name;if(r.price!==''&&r.price!=null)$('price').value=r.price;
document.querySelectorAll('#specs input').forEach(i=>{const v=r[i.dataset.k];i.value=(v==null?'':v)})}
catch(e){alert('Lookup failed: '+e.message)}b.disabled=false;b.textContent='Look up on the web'};
$('add').onclick=()=>{const name=$('name').value.trim()||$('q').value.trim();if(!name)return;const spec={};
document.querySelectorAll('#specs input').forEach(i=>spec[i.dataset.k]=i.value.trim());
const q=$('q').value.trim();
parts.push({id:Date.now(),cat:$('cat').value,name,price:parseFloat($('price').value)||0,url:/^https?:/.test(q)?q:'',img:$('img').value.trim(),spec});
['name','price','q','img'].forEach(i=>$(i).value='');fields();save();render()};
const part=c=>parts.find(p=>p.id===sel[c]);
function checks(){const o=[],g=c=>part(c),n=(c,k)=>parseFloat(g(c)?.spec[k])||0,add=(t,m)=>o.push([t,m]);
const cpu=g('cpu'),mb=g('mb'),ram=g('ram'),gpu=g('gpu'),psu=g('psu'),cs=g('case'),co=g('cool');
if(cpu&&mb){const a=(cpu.spec.socket||'').toUpperCase().replace(/\s+/g,''),b=(mb.spec.socket||'').toUpperCase().replace(/\s+/g,'');
if(!a||!b)add('warn','CPU/motherboard socket missing.');else add(a===b?'ok':'bad',a===b?`CPU and board share socket ${a}.`:`Socket mismatch: CPU ${a} vs board ${b}.`)}
if(mb&&ram){const a=(mb.spec.ram||'').toUpperCase(),b=(ram.spec.ram||'').toUpperCase();
if(!a||!b)add('warn','Memory type missing on board or RAM.');else add(a===b?'ok':'bad',a===b?`Board and RAM are both ${a}.`:`RAM mismatch: board takes ${a}, memory is ${b}.`)}
if(mb&&cs){const a=FR[mb.spec.form],b=FR[cs.spec.form];
if(!a||!b)add('warn','Board or case size missing.');else add(a<=b?'ok':'bad',a<=b?`${mb.spec.form} board fits a ${cs.spec.form} case.`:`${mb.spec.form} board is too big for a ${cs.spec.form} case.`)}
if(gpu&&cs){const l=n('gpu','len'),m=n('case','gpumax');
if(!l||!m)add('warn','GPU length or case GPU clearance missing.');else add(l<=m?'ok':'bad',l<=m?`GPU (${l} mm) fits with ${m-l} mm to spare.`:`GPU is ${l} mm but case allows ${m} mm.`)}
if(co&&cpu){const s=(co.spec.socket||'').toUpperCase().replace(/LGA\s+/g,'LGA').split(/[ ,\/]+/),c=(cpu.spec.socket||'').toUpperCase().replace(/\s+/g,'');
if(!c||!s[0])add('warn','Cooler or CPU socket missing.');else add(s.includes(c)?'ok':'bad',s.includes(c)?`Cooler supports ${c}.`:`Cooler doesn’t list ${c} support.`)}
if(co&&cs){const h=n('cool','height'),m=n('case','coolmax');
if(!h||!m)add('warn','Cooler height or case cooler clearance missing.');else add(h<=m?'ok':'bad',h<=m?`Cooler (${h} mm) fits the case.`:`Cooler is ${h} mm but case allows ${m} mm.`)}
const d=draw();
if(psu){const w=n('psu','watts');if(!w)add('warn','PSU wattage missing.');else{const need=Math.ceil(d*1.3);add(w>=need?'ok':w>=d?'warn':'bad',w>=need?`${w} W PSU has headroom for ~${d} W draw.`:w>=d?`${w} W PSU is tight for ~${d} W; aim for ${need} W+.`:`${w} W PSU is below the ~${d} W estimated draw.`)}}
if(!o.length)add('warn','Pick two or more related parts to see checks.');return o}
function draw(){let t=0;['cpu','gpu'].forEach(c=>t+=(parseFloat(part(c)?.spec.tdp)||0));return t+(sel.mb?50:0)+(sel.ram?10:0)+(sel.sto?10:0)+(sel.cool?10:0)}
function render(){
$('slots').innerHTML=Object.entries(C).map(([k,v])=>{const p=part(k),opts=parts.filter(x=>x.cat===k);
const th=p?teaser(p.cat,p.img,'th',p.name,p.spec):'';
return `<div class="slot"><b>${v[0]}</b>${th}<div class="nm ${p?'':'e'}">${p?esc(p.name)+'<small data-pr="'+k+'" style="cursor:pointer" title="Click to set price">'+(p.price?'$'+p.price.toFixed(2):'Set price')+' ✎</small><small>'+comparePrices(p.name)+'</small>':'Not chosen'}</div>`+
(p?`<a class="buy" href="${/^https?:/.test(p.url||'')?esc(p.url):'https://www.amazon.com/s?k='+encodeURIComponent(p.name)}" target="_blank" rel="noopener">${p.url?'Buy':'Find'}</a>`:'')+
`<button data-ch="${k}" title="${p?'Swap':'Add'}">${p?'⇄':'+ Add'}</button>`+
(p?`<button class="x" data-r="${k}" title="Remove">✕</button>`:'')+`</div>`}).join('');
document.querySelectorAll('[data-ch]').forEach(b=>b.onclick=()=>openCh(b.dataset.ch));
document.querySelectorAll('[data-r]').forEach(b=>b.onclick=()=>{delete sel[b.dataset.r];save();render()});
document.querySelectorAll('[data-pr]').forEach(b=>b.onclick=()=>{const pp=part(b.dataset.pr),v=prompt('Price in $ for '+pp.name,pp.price||'');if(v!==null){pp.price=parseFloat(v)||0;save();render()}});
$('total').textContent='$'+Object.keys(sel).reduce((a,k)=>a+(part(k)?.price||0),0).toFixed(2);
$('draw').textContent=draw()+' W';
const ic={ok:'✓',bad:'✕',warn:'!'};
$('checks').innerHTML=checks().map(([t,m])=>`<div class="chk ${t}"><i>${ic[t]}</i><span>${m}</span></div>`).join('');
$('lib').innerHTML=parts.map(p=>`<div class="li">${teaser(p.cat,p.img,'',p.name,p.spec)}<span>${C[p.cat][0]}: ${p.url?`<a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.name)}</a>`:esc(p.name)}</span><button class="x" data-d="${p.id}">Delete</button></div>`).join('')||'<div style="color:var(--mu);padding-top:8px;font-size:13px">No saved parts yet.</div>';
document.querySelectorAll('[data-d]').forEach(b=>b.onclick=()=>{const id=+b.dataset.d;parts=parts.filter(p=>p.id!==id);for(const k in sel)if(sel[k]===id)delete sel[k];save();render()})}
$('rv').onclick=async()=>{const ks=Object.keys(sel).filter(k=>part(k));if(ks.length<2){$('rvout').textContent='Pick at least two parts first.';return}
const desc=ks.map(k=>C[k][0]+': '+part(k).name+(part(k).url?' ('+part(k).url+')':'')+' | specs '+JSON.stringify(part(k).spec)).join('\n');
const b=$('rv');b.disabled=true;$('rvout').textContent='Searching the web…';
try{$('rvout').textContent=(await api('/api/review',{desc})).text}catch(e){$('rvout').textContent='Review failed: '+e.message}b.disabled=false};
let chCat=null,sugg=[];
const cnt=t=>checks().filter(c=>c[0]===t).length;
function status(cat,cand){const had=parts.includes(cand);if(!had)parts.push(cand);const o=sel[cat];
delete sel[cat];const b=cnt('bad'),k=cnt('ok');sel[cat]=cand.id;const w=cnt('bad'),k2=cnt('ok');
if(o===undefined)delete sel[cat];else sel[cat]=o;if(!had)parts.pop();return w>b?'bad':k2>k?'ok':'unk'}
const CATS_={};let shown=[];
async function loadCat(k){if(!CATS_[k]){try{CATS_[k]=await (await fetch('/catalog/'+k+'.json')).json()}catch(e){CATS_[k]=[]}}return CATS_[k]}
async function openCh(cat){chCat=cat;$('mtitle').textContent='Choose a '+C[cat][0];$('msearch').value='';$('modal').classList.add('on');$('mmsg').textContent='Loading…';$('mlist').innerHTML='';await loadCat(cat);drawCh();$('msearch').focus()}
const PHOTOS={
'cpu:amd ryzen 7 9800x3d':{url:'https://thumb.wikimedia.org/wikipedia/commons/thumb/2/21/Video_zum_AMD_Ryzen_7_9800X3D_%28ZMASLO%29_29.png/250px-Video_zum_AMD_Ryzen_7_9800X3D_%28ZMASLO%29_29.png',source:'https://commons.wikimedia.org/wiki/File:Video_zum_AMD_Ryzen_7_9800X3D_(ZMASLO)_29.png',author:'ZMASLO',license:'CC BY 3.0',licenseUrl:'https://creativecommons.org/licenses/by/3.0/'},
'cpu:amd ryzen 5 5600x':{url:'https://thumb.wikimedia.org/wikipedia/commons/thumb/e/eb/Ryzen_5_5600X_in_socket.jpg/250px-Ryzen_5_5600X_in_socket.jpg',source:'https://commons.wikimedia.org/wiki/File:Ryzen_5_5600X_in_socket.jpg',author:'Phiarc',license:'CC BY-SA 4.0',licenseUrl:'https://creativecommons.org/licenses/by-sa/4.0/'},
'gpu:nvidia founders edition geforce rtx 4090 24gb gddr6x':{url:'https://thumb.wikimedia.org/wikipedia/commons/thumb/2/23/NVIDIA_RTX_4090_Founders_Edition_-_Nahaufnahme_%28ZMASLO%29.png/250px-NVIDIA_RTX_4090_Founders_Edition_-_Nahaufnahme_%28ZMASLO%29.png',source:'https://commons.wikimedia.org/wiki/File:NVIDIA_RTX_4090_Founders_Edition_-_Nahaufnahme_(ZMASLO).png',author:'ZMASLO',license:'CC BY 3.0',licenseUrl:'https://creativecommons.org/licenses/by/3.0/'}
};
const TH3={r:null,sc:null,cam:null,c:{}};
const tm=(c,o={})=>new THREE.MeshStandardMaterial({color:c,metalness:(o.m??.4)*.55,roughness:o.r??.5,emissive:o.em||0,transparent:!!o.t,opacity:o.t||1});
function tb(g,w,h,d,x,y,z,c,o){const m=new THREE.Mesh(new THREE.BoxGeometry(w,h,d),tm(c,o));m.position.set(x,y,z);g.add(m);return m}
function tc(g,r,h,x,y,z,c,o,rot){const m=new THREE.Mesh(new THREE.CylinderGeometry(r,r,h,28),tm(c,o));m.position.set(x,y,z);if(rot)m.rotation.set(rot[0],rot[1],rot[2]);g.add(m);return m}
function tfan(g,x,y,z,r,acc){const f=new THREE.Group();
const bk=new THREE.Mesh(new THREE.CircleGeometry(r,32),tm(0x0d0e11,{m:.2}));f.add(bk);
const rg=new THREE.Mesh(new THREE.TorusGeometry(r,r*.07,8,36),tm(0x07080a));rg.position.z=.02;f.add(rg);
for(let i=0;i<9;i++){const a=i*Math.PI*2/9,b=tb(f,r*.55,r*.17,.04,Math.cos(a)*r*.58,Math.sin(a)*r*.58,.06,0x1b1e24,{m:.2});b.rotation.z=a+.9}
tc(f,r*.27,.1,0,0,.08,acc||0x23272e,{em:acc?0x222222:0},[Math.PI/2,0,0]);
f.position.set(x,y,z);g.add(f);return f}
const th3B={
cpu(n){const g=new THREE.Group(),amd=/amd|ryzen|threadripper|epyc/i.test(n);
tb(g,4,.18,4,0,0,0,0x1f5a46,{m:.1,r:.7});tb(g,3,.24,3,0,.2,0,0xcfd3da,{m:.9,r:.28});tb(g,2.2,.03,.14,0,.34,-.9,amd?0xe8702a:0x2f7bff,{em:amd?0x883300:0x113388});
for(let i=0;i<10;i++){const p=-1.8+i*.4;[1.85,-1.85].forEach(e=>{tb(g,.18,.02,.14,p,.1,e,0xd5b55d,{m:.8});tb(g,.14,.02,.18,e,.1,p,0xd5b55d,{m:.8})})}return g},
mb(n,s){const g=new THREE.Group(),f=s.form||'ATX',X=f==='ITX'?17:24.4,Z={ATX:30.5,EATX:33,mATX:24.4,ITX:17}[f]||30.5,pc=tone(n,0x1d2b27);
tb(g,X,.16,Z,0,0,0,pc,{m:.1,r:.6});const sx=-X*.1,sz=-Z*.18;
tb(g,5.6,.3,5.6,sx,.23,sz,0xcfd3d9,{m:.8,r:.3});tb(g,4.4,.34,4.4,sx,.25,sz,0x2b2f36);
tb(g,9,.9,1.6,sx,.5,sz-4.6,0x353a43,{m:.6});tb(g,1.6,.9,9,sx-4.6,.5,sz,0x353a43,{m:.6});
tb(g,X*.5,1.8,2.6,-X*.2,.9,-Z/2+1.5,0x444a55,{m:.7});
const k=f==='ITX'?2:4;for(let i=0;i<k;i++)tb(g,.7,.55,Z*.46,X*.27+i*1.15,.3,sz+2,i%2?0x2a2e36:0x14161a,{m:.2});
tb(g,X*.62,.5,.9,-X*.1,.33,Z*.14,0x14161a,{m:.2});if(Z>25)tb(g,X*.62,.5,.9,-X*.1,.33,Z*.14+5,0x14161a,{m:.2});
tb(g,3.8,.8,3.8,X*.22,.5,Z*.3,0x353a43,{m:.6});tb(g,7,.4,2.4,sx,.28,sz+5.4,0x4a505b,{m:.6});
tb(g,X*.4,.06,.2,0,.18,Z/2-.3,0x66ffaa,{em:0x22aa66});return g},
ram(n){const g=new THREE.Group(),c=tone(n,0x2c2f37),rgb=/rgb|argb|trident|lights|dominator/i.test(n),m=/\((\d)x/.exec(n),k=Math.min(2,m?+m[1]:1);
for(let i=0;i<k;i++){const z=(i-(k-1)/2)*1.5,x=(i-(k-1)/2)*.5;
tb(g,13.3,3.1,.12,x,0,z,0x1f5a46,{m:.1});tb(g,13.3,.3,.16,x,-1.4,z,0xd5b55d,{m:.8});
tb(g,13.1,3.3,.7,x,.3,z,c,{m:.6,r:.4});tb(g,12.4,.22,.74,x,2.0,z,rgb?0xff4fd8:0x8a8f99,{em:rgb?0xff2fb8:0,m:.5})}return g},
gpu(n,s){const g=new THREE.Group(),L=(parseFloat(s.len)||300)/10,H=12,c=tone(n,0x24272e),nf=L>=29?3:2,r=Math.min(H*.42,L/(nf*2.2));
tb(g,L,H,4.2,0,0,0,c,{m:.5,r:.45});
for(let i=0;i<nf;i++)tfan(g,-L/2+L*(i+.5)/nf,-.3,2.13,r);
tb(g,.25,H*1.18,3.4,-L/2-.12,-.2,.4,0xb9bec6,{m:.8});tb(g,L*.3,.5,.2,-L/2+L*.2,-H/2-.2,0,0xd5b55d,{m:.8});
tb(g,L*.92,.16,.1,0,H/2-.45,2.12,/white/i.test(n)?0xdddddd:0x66a5ff,{em:0x2255aa});return g},
sto(n){const g=new THREE.Group();
if(/hdd|hard drive|\brpm\b|barracuda|ironwolf|skyhawk|exos|\b(5400|7200)/i.test(n)){tb(g,14.7,2.6,10.2,0,0,0,0xaeb4bc,{m:.8,r:.35});tb(g,9,.05,6,0,1.33,0,0x2b2f36);[-6.2,6.2].forEach(x=>tc(g,.3,.05,x,1.33,4.2,0x555b66,{}))}
else if(/m\.?2|nvme|pcie|gen\s?[345]/i.test(n)){tb(g,8,.12,2.2,0,0,0,0x1f5a46,{m:.1});tb(g,6.8,.2,2.1,-.4,.14,0,tone(n,0x14161a),{m:.5});tb(g,3,.04,1.3,-1.5,.26,0,0x8a8f99,{m:.6});tb(g,.7,.1,1.8,3.8,0,0,0xd5b55d,{m:.8})}
else{tb(g,10,.7,7,0,0,0,0x2b2f36,{m:.6});tb(g,8,.03,5,0,.37,0,0xcfd4da,{m:.3});tb(g,1.6,.4,5,5.4,0,0,0xd5b55d,{m:.8})}return g},
psu(n){const g=new THREE.Group();tb(g,15,8.6,14,0,0,0,0x1a1c20,{m:.5});
const f=tfan(g,0,4.33,0,3.9);f.rotation.x=-Math.PI/2;tb(g,12,1.1,.1,0,-2.4,7.05,0x2f6bff,{em:0x123377});
for(let i=0;i<5;i++)tb(g,.1,1.3,1.3,7.55,-2.2+i*1.15,-3,0x0c0d10,{m:.2});return g},
case(n,s){const g=new THREE.Group(),W=(+s.dw||230)/10,H=(+s.dh||470)/10,D=(+s.dd||450)/10,c=tone(n,0x2b2f36);
tb(g,W,.6,D,0,H/2,0,c);tb(g,W,.6,D,0,-H/2,0,c);tb(g,.6,H,D,-W/2,0,0,c);tb(g,W,H,.6,0,0,-D/2,c);tb(g,W,H,.6,0,0,D/2,c,{m:.2});
tb(g,.3,H,D,W/2,0,0,0x8aa0b8,{t:.2,m:.2,r:.1});
tb(g,.3,H*.55,D*.55,-W/2+.5,H*.14,-D*.12,0x1d2b27,{m:.1});tb(g,W*.5,4.5,D*.5,-W/2+W*.3,-H*.02,-D*.12,0x14161a,{m:.5});tb(g,W*.7,H*.1,D*.3,-W*.1,-H/2+H*.07,-D*.3,0x0f1114,{m:.4});
const nf=H>400?3:2;for(let i=0;i<nf;i++)tfan(g,0,(i-(nf-1)/2)*13,D/2+.32,Math.min(6,W*.27));return g},
cool(n,s){const g=new THREE.Group(),aio=s.aio==='1'||/aio|liquid|water|\b(120|140|240|280|360|420)\s?mm/i.test(n);
if(aio){const m=/\b(120|140|240|280|360|420)\b/.exec(n),R=m?+m[1]:240,nf=R>=360?3:R>=240?2:1,fs=(R===140||R===280||R===420)?14:12,rl=nf*fs+.4;
tb(g,rl,fs+.4,2.7,0,0,0,tone(n,0x1c1e23),{m:.5});for(let i=0;i<nf;i++)tfan(g,-rl/2+fs*(i+.5)+.2,0,1.37,fs*.46);
[1.2,-1.2].forEach(y=>tc(g,.55,10,-rl/2-5,y,0,0x15171a,{},[0,0,Math.PI/2]));
tc(g,3.7,5,-rl/2-10.5,0,0,0x1a1c20,{m:.5},[Math.PI/2,0,0]);tc(g,3.2,.3,-rl/2-10.5,0,2.55,0xff4fa3,{em:0xff2f8f},[Math.PI/2,0,0])}
else{const Hc=(+s.height||155)/10,c=tone(n,0xaab2bc);tb(g,5,1.2,5,0,0,0,0xb87333,{m:.8});
for(let i=0;i<4;i++)tc(g,.32,Hc-1.5,-2+i*1.33,(Hc-1.5)/2+.6,0,0xb87333,{m:.8});
const N=26;for(let i=0;i<N;i++)tb(g,12,.08,5.2,0,2.2+i*(Hc-3)/N,0,c,{m:.7,r:.4});
tb(g,12,Hc*.8,.3,0,Hc*.5,2.9,0x14161a,{m:.2});tfan(g,0,Hc*.5,3.1,5.3)}return g}};
const th3V={cpu:[.5,1.2,.8],mb:[.35,1.2,.95],ram:[.6,.35,1],gpu:[.5,.4,1],sto:[.5,1,.8],psu:[.6,.8,1],case:[1,.35,1.1],cool:[.7,.4,1]};
function th3render(cat,name,sp){if(!window.THREE)return'';
try{if(!TH3.r){const cv=document.createElement('canvas'),r=TH3.r=new THREE.WebGLRenderer({canvas:cv,antialias:true,preserveDrawingBuffer:true});r.setPixelRatio(1);r.setSize(168,144,false);r.setClearColor(0x2a2f39,1);
const sc=TH3.sc=new THREE.Scene();sc.add(new THREE.HemisphereLight(0xffffff,0x5a5e6a,1.25));
const a=new THREE.DirectionalLight(0xffffff,.95);a.position.set(4,7,6);sc.add(a);const b=new THREE.DirectionalLight(0x8fb0ff,.45);b.position.set(-6,2,-4);sc.add(b);
TH3.cam=new THREE.PerspectiveCamera(30,168/144,.1,500)}
const g=(th3B[cat]||th3B.mb)(name,sp);TH3.sc.add(g);
const bb=new THREE.Box3().setFromObject(g),ct=bb.getCenter(new THREE.Vector3()),rad=bb.getSize(new THREE.Vector3()).length()/2,
dv=new THREE.Vector3(...(th3V[cat]||[.8,.5,1])).normalize();
TH3.cam.position.copy(ct).addScaledVector(dv,rad/Math.sin(Math.PI/12)*1.04);TH3.cam.lookAt(ct);
TH3.r.render(TH3.sc,TH3.cam);const u=TH3.r.domElement.toDataURL('image/png');
TH3.sc.remove(g);g.traverse(o=>{if(o.geometry)o.geometry.dispose();if(o.material)o.material.dispose()});return u}catch(e){return''}}
TH3.q=[];TH3.ph={};TH3.pq=[];TH3.pn=0;
function th3(cat,name,sp){if(!window.THREE)return'';sp=sp||{};const k=[cat,name,sp.form,sp.len,sp.height,sp.aio,sp.dw,sp.dh,sp.dd].join('|'),pu=TH3.ph[(name||'').toLowerCase()];
if(pu)return 'src="'+pu+'" data-ph="1"';
if(TH3.c[k]!==undefined&&(window.NOPHOTO||pu===''))return TH3.c[k]?'src="'+TH3.c[k]+'"':'';
TH3.q.push([k,cat,name,sp]);return (TH3.c[k]?'src="'+TH3.c[k]+'" ':'')+'data-q="'+(TH3.q.length-1)+'"'}
setInterval(()=>{let n=0;for(const im of document.querySelectorAll('img[data-q]')){if(n++>=3)break;const q=TH3.q[+im.dataset.q];im.removeAttribute('data-q');if(!q)continue;
if(TH3.c[q[0]]===undefined)TH3.c[q[0]]=th3render(q[1],q[2],q[3]);if(TH3.c[q[0]]&&!im.getAttribute('src'))im.src=TH3.c[q[0]];
im._n=q[2];if(!window.NOPHOTO){if(th3IO)th3IO.observe(im);else th3Photo(im)}}},40);
const yy=x=>x.y>=1995&&x.y<=new Date().getFullYear()+1?x.y:0;
const th3IO=window.IntersectionObserver?new IntersectionObserver(es=>es.forEach(e=>{if(e.isIntersecting){th3IO.unobserve(e.target);th3Photo(e.target)}}),{rootMargin:'120px'}):null;
function th3Photo(im){if(window.NOPHOTO||!im._n||im.dataset.ph)return;TH3.pq.push(im);th3Pump()}
function th3Set(im,u){if(!u||!im.isConnected)return;const t=new Image();t.onload=()=>{im.src=u;im.dataset.ph='1';im.title='Photo from a web image search (may be a different variant)'};t.src=u}
function th3Pump(){while(TH3.pn<3&&TH3.pq.length){const im=TH3.pq.shift(),n=im._n,nk=(n||'').toLowerCase();if(!n||!im.isConnected)continue;
if(TH3.ph[nk]!==undefined){th3Set(im,TH3.ph[nk]);continue}
TH3.pn++;fetch('/api/image?name='+encodeURIComponent(n)).then(r=>r.json()).then(j=>{TH3.ph[nk]=j.url||'';th3Set(im,j.url)}).catch(()=>{TH3.ph[nk]=''}).finally(()=>{TH3.pn--;th3Pump()})}}

function teaser(cat,img='',size='',name='',spec={}){
const art={
cpu:'<rect x="17" y="12" width="30" height="30" rx="3" fill="#222831" stroke="#667386" stroke-width="2"/><rect x="24" y="19" width="16" height="16" rx="2" fill="#c5a96b"/><path d="M22 8v4m8-4v4m8-4v4M22 42v4m8-4v4m8-4v4M13 18h4m-4 9h4m-4 9h4m30-18h4m-4 9h4m-4 9h4" stroke="#8b94a3" stroke-width="2"/>',
mb:'<rect x="12" y="7" width="40" height="48" rx="3" fill="#21443a" stroke="#5d9c7d" stroke-width="2"/><rect x="22" y="18" width="19" height="19" rx="2" fill="#222831" stroke="#aab4bf"/><rect x="43" y="12" width="4" height="28" rx="1" fill="#d5b55d"/><rect x="17" y="41" width="26" height="3" fill="#c5a96b"/><circle cx="18" cy="13" r="2" fill="#bdc7d2"/><circle cx="46" cy="48" r="2" fill="#bdc7d2"/>',
ram:'<rect x="9" y="22" width="46" height="15" rx="3" fill="#252a32" stroke="#667386" stroke-width="2"/><rect x="15" y="25" width="8" height="8" rx="1" fill="#4a8f69"/><rect x="27" y="25" width="8" height="8" rx="1" fill="#4a8f69"/><rect x="39" y="25" width="8" height="8" rx="1" fill="#4a8f69"/><path d="M14 37v5m7-5v5m7-5v5m7-5v5m7-5v5m7-5v5" stroke="#c5a96b" stroke-width="2"/>',
gpu:'<rect x="6" y="17" width="53" height="25" rx="4" fill="#252a32" stroke="#778394" stroke-width="2"/><circle cx="23" cy="29" r="8" fill="#15191f" stroke="#8693a3" stroke-width="2"/><circle cx="43" cy="29" r="8" fill="#15191f" stroke="#8693a3" stroke-width="2"/><circle cx="23" cy="29" r="2" fill="#aab4bf"/><circle cx="43" cy="29" r="2" fill="#aab4bf"/><path d="M12 42v5m6-5v5m6-5v5m6-5v5" stroke="#c5a96b" stroke-width="2"/>',
sto:'<rect x="9" y="24" width="48" height="12" rx="3" fill="#252a32" stroke="#778394" stroke-width="2"/><rect x="18" y="27" width="22" height="6" rx="1" fill="#486e5c"/><circle cx="13" cy="30" r="1.5" fill="#c5a96b"/><circle cx="53" cy="30" r="1.5" fill="#c5a96b"/>',
psu:'<rect x="12" y="10" width="40" height="44" rx="4" fill="#252a32" stroke="#778394" stroke-width="2"/><circle cx="32" cy="30" r="13" fill="#171b21" stroke="#929eac" stroke-width="2"/><circle cx="32" cy="30" r="3" fill="#c5a96b"/><path d="M32 17v10m11 3H33m-1 13V33m-11-3h10" stroke="#778394" stroke-width="2"/>',
case:'<path d="M20 7h27l6 5v43H20z" fill="#252a32" stroke="#778394" stroke-width="2"/><path d="M26 14h21v35H26z" fill="#3c4653" stroke="#aab4bf"/><circle cx="37" cy="28" r="8" fill="#1e252d" stroke="#66a5bd" stroke-width="2"/><circle cx="37" cy="42" r="5" fill="#1e252d" stroke="#66a5bd" stroke-width="2"/>',
cool:'<rect x="13" y="10" width="38" height="44" rx="3" fill="#343a44" stroke="#8995a5" stroke-width="2"/><circle cx="32" cy="32" r="14" fill="#191d23" stroke="#708092" stroke-width="2"/><circle cx="32" cy="32" r="3" fill="#c5a96b"/><path d="M32 18v11m12 3H33m-1 14V34m-12-2h10" stroke="#8a97a8" stroke-width="2"/>'
};
const photo=PHOTOS[cat+':'+name.trim().toLowerCase()],url=/^https?:/.test(img||'')?img:photo?.url;
const t3f=th3(cat,name,spec),svg=t3f?`<img class="t3" ${t3f} alt=""${url?' hidden':''}>`:`<svg viewBox="0 0 64 64" aria-hidden="true"${url?' hidden':''}>${art[cat]||art.mb}</svg>`;
if(!url)return `<div class="teaser ${size}" title="${t3f?'Generic 3D model of this part type, sized from its specs':'Illustration; product photo unavailable'}">${svg}</div>`;
const credit=photo&&url===photo.url?`<small class="photo-credit">Photo: <a href="${esc(photo.source)}" target="_blank" rel="noopener">${esc(photo.author)}</a> · <a href="${esc(photo.licenseUrl)}" target="_blank" rel="noopener">${esc(photo.license)}</a></small>`:'';
return `<div class="teaser-wrap ${size?'th-wrap':''}"><div class="teaser ${size}"><img src="${esc(url)}" alt="" loading="lazy" onerror="this.hidden=true;this.nextElementSibling.hidden=false;this.parentElement.title='Photo could not be loaded'">${svg}</div>${credit}</div>`
}
let previewRestore=null;
function clearPreview(){if(!previewRestore)return;const restore=previewRestore;previewRestore=null;restore()}
function previewItem(tag){
clearPreview();
const [kind,value]=tag.split(':');let candidate;
if(kind==='p')candidate=parts.find(p=>p.id===+value);
else{const x=shown[+value];if(x){candidate={id:'__preview__',cat:chCat,name:x.n,price:0,url:'',img:x.img||'',spec:x.s};parts.push(candidate)}}
if(!candidate)return;
const had=Object.prototype.hasOwnProperty.call(sel,chCat),previous=sel[chCat],cat=chCat;
sel[cat]=candidate.id;
previewRestore=()=>{if(had)sel[cat]=previous;else delete sel[cat];if(candidate.id==='__preview__')parts=parts.filter(p=>p!==candidate);draw3d()};
draw3d()
}
function drawCh(){clearPreview();const cat=chCat,lab={ok:'Works with your build',bad:'Won’t fit your build',unk:'Not enough info'};
const q=$('msearch').value.toLowerCase().split(/\s+/).filter(Boolean),yr=+$('myear').value,fit=$('mfit').checked;
const has=nm=>q.every(t=>nm.toLowerCase().includes(t));
const mine=parts.filter(x=>x.cat===cat&&has(x.name));
const items=(CATS_[cat]||[]).filter(x=>(!yr||yy(x)>=yr)&&has(x.n)).sort((a,b)=>yy(b)-yy(a)||a.n.localeCompare(b.n));
const info=(sp)=>esc(Object.entries(sp).filter(e=>e[1]&&!/^(dw|dh|dd|aio)$/.test(e[0])).map(e=>e[0]+' '+e[1]).join(', '));
const row=(name,sub,st,tag,img='',spec={})=>`<div class="opt" data-preview="${tag}">${teaser(cat,img,'',name,spec)}<div class="t">${esc(name)}<small>${sub}</small>${comparePrices(name)}</div><span class="badge ${st}">${lab[st]}</span><button class="p" data-pick="${tag}">Use</button></div>`;
let html=mine.map(p=>row(p.name,(p.price?'$'+p.price.toFixed(2)+' · ':'')+info(p.spec)+' · saved',status(cat,p),'p:'+p.id,p.img,p.spec)).join('');
shown=[];let n=0;
for(const x of items){const st=status(cat,{id:'tmp',cat,name:x.n,price:0,spec:x.s});if(fit&&st==='bad')continue;n++;
if(shown.length<60){shown.push(x);html+=row(x.n,[yy(x)||'',x.c,info(x.s)].filter(Boolean).join(' · '),st,'c:'+(shown.length-1),x.img,x.s)}}
$('mlist').innerHTML=html||'<div style="color:var(--mu);padding:8px 0">Nothing matches.</div>';
$('mmsg').textContent=(CATS_[cat]||[]).length?`${n} matches${n>60?' (showing 60, search to narrow)':''} · Hover a part to preview it in 3D.`:'Catalog is empty. Run: python build_catalog.py'}
 $('mlist').onpointerover=e=>{const row=e.target.closest('.opt[data-preview]');if(row&&!row.contains(e.relatedTarget))previewItem(row.dataset.preview)};
 $('mlist').onpointerout=e=>{const row=e.target.closest('.opt[data-preview]');if(row&&!row.contains(e.relatedTarget))clearPreview()};
$('msearch').oninput=drawCh;
['myear','mfit'].forEach(i=>$(i).onchange=drawCh);
$('mlist').onclick=e=>{const b=e.target.closest('[data-pick]');if(!b)return;clearPreview();const[t,v]=b.dataset.pick.split(':');
if(t==='p')sel[chCat]=+v;else{const x=shown[+v],p={id:Date.now(),cat:chCat,name:x.n,price:0,url:'',img:x.img||'',spec:x.s};parts.push(p);sel[chCat]=p.id}
save();$('modal').classList.remove('on');render()};
$('mclose').onclick=()=>{clearPreview();$('modal').classList.remove('on')};
$('modal').onclick=e=>{if(e.target.id==='modal'){clearPreview();$('modal').classList.remove('on')}};
let R=null;const S=.01;
function init3d(){if(!window.THREE||!THREE.OrbitControls){$('vmsg').textContent='3D view needs internet to load three.js.';return}
try{const cv=$('cv'),r=new THREE.WebGLRenderer({canvas:cv,antialias:true});r.setPixelRatio(Math.min(devicePixelRatio,2));
const sc=new THREE.Scene();sc.background=new THREE.Color(0x0e0f12);
const cam=new THREE.PerspectiveCamera(40,1,.1,200);cam.position.set(9,3.5,10);
const ct=new THREE.OrbitControls(cam,cv);ct.enableDamping=true;
sc.add(new THREE.HemisphereLight(0xffffff,0x30303c,.9));
const d=new THREE.DirectionalLight(0xffffff,.9);d.position.set(6,10,8);sc.add(d);
const d2=new THREE.DirectionalLight(0x88aaff,.4);d2.position.set(-8,3,-6);sc.add(d2);
const g=new THREE.Group();sc.add(g);const grid=new THREE.GridHelper(40,40,0x2a2f38,0x1c2027);sc.add(grid);
const fit=()=>{const w=cv.clientWidth,h=cv.clientHeight;if(!w||!h)return;r.setSize(w,h,false);cam.aspect=w/h;cam.updateProjectionMatrix()};
new ResizeObserver(fit).observe(cv);fit();
(function loop(){requestAnimationFrame(loop);ct.update();r.render(sc,cam)})();
R={g,grid}}catch(e){$('vmsg').textContent='3D unavailable: '+e.message}}
function tone(n,def){n=(n||'').toLowerCase();return /white|ice|snow/.test(n)?0xe9ecef:/black|noir/.test(n)?0x1b1d22:/pink/.test(n)?0xe86aa8:/silver|gr[ae]y/.test(n)?0x9aa0a8:def}
function box(w,h,d,x,y,z,color,o={}){const m=new THREE.Mesh(new THREE.BoxGeometry(w*S,h*S,d*S),new THREE.MeshStandardMaterial({color,metalness:o.m??.3,roughness:o.r??.55,transparent:!!o.t,opacity:o.t||1,emissive:o.em||0x000000}));
m.position.set(x*S,y*S,z*S);R.g.add(m);
if(o.e){const l=new THREE.LineSegments(new THREE.EdgesGeometry(m.geometry),new THREE.LineBasicMaterial({color:o.e,transparent:true,opacity:.55}));l.position.copy(m.position);R.g.add(l)}return m}
function cyl(r,h,x,y,z,color,o={}){const m=new THREE.Mesh(new THREE.CylinderGeometry(r*S,r*S,h*S,40),new THREE.MeshStandardMaterial({color,metalness:.4,roughness:.4,emissive:o.em||0x000000}));
m.rotation.z=Math.PI/2;m.position.set(x*S,y*S,z*S);R.g.add(m);return m}
function draw3d(){if(!R){init3d();if(!R)return}
while(R.g.children.length){const c=R.g.children.pop();if(c.geometry)c.geometry.dispose()}
const P=c=>part(c),n=(c,k)=>parseFloat(P(c)?.spec[k])||0,RED=0xd92d3a;
const cs=P('case'),mb=P('mb'),cpu=P('cpu'),co=P('cool'),ram=P('ram'),gpu=P('gpu'),psu=P('psu');
const form=cs?.spec.form||mb?.spec.form||'ATX';const dm=cs&&n('case','dw')?[n('case','dw'),n('case','dh'),n('case','dd')]:null;
const [W,H,D]=dm||({ATX:[230,470,460],mATX:[215,400,400],ITX:[190,340,360]}[form]||[230,470,460]);
R.grid.position.y=(-H/2-8)*S;
if(cs){const c=tone(cs.name,0x555b66);box(W,H,D,0,0,0,c,{t:.13,e:c===0x1b1d22?0x777777:0xcfd4da,m:.1});box(W,8,D,0,-H/2,0,c,{m:.2});box(6,H,D,-W/2,0,0,c,{m:.2})}
const [bh,bd]={ATX:[305,244],mATX:[244,244],ITX:[170,170]}[mb?.spec.form||form]||[305,244];
const fx=-W/2+12,by=H/2-30-bh/2,bz=-D/2+30+bd/2;
if(mb)box(3,bh,bd,fx-1.5,by,bz,tone(mb.name,0x20302a),{e:0x66ffaa});
const cy=by+bh*.17,cz=bz-bd*.1;
if(cpu&&mb)box(6,38,38,fx+3,cy,cz,0xc6ccd4,{m:.8,r:.3});
else if(cpu){box(42,8,42,0,0,0,0x252a32,{e:0xc6ccd4,m:.8,r:.3});box(28,2,28,0,5,0,0xc6ccd4,{m:.8,r:.3})}
if(co){const aio=co.spec.aio==='1'||/aio|liquid|\b(120|140|240|280|360|420)\s?mm/i.test(co.name),c=tone(co.name,0x2a2d33),bad=n('cool','height')>0&&n('case','coolmax')>0&&n('cool','height')>n('case','coolmax');
if(aio){cyl(38,55,fx+35,cy,cz,bad?RED:0x15171a);cyl(32,4,fx+64,cy,cz,0xff4fa3,{em:0xff2f8f});
box(120,27,360,-W/2+95,H/2-28,-D/2+45+180,bad?RED:c,{m:.3});
for(let i=0;i<3;i++)cyl(55,25,-W/2+95,H/2-55,-D/2+45+60+i*120,0x101215,{em:0x221122}).rotation.set(0,0,0)}
else{const h=n('cool','height')||155;box(h,120,80,fx+h/2+8,cy,cz,bad?RED:0x9aa3ad,{m:.7,r:.35});box(25,120,120,fx+h+14,cy,cz,0x1b1d22)}}
if(ram){const c=tone(ram.name,0x2b2e35);[58,70].forEach(dz=>box(44,133,8,fx+22,cy,cz+dz,c,{m:.4,em:/white/i.test(ram.name)?0x111111:0}))}
if(P('sto')){const x=mb?fx+5:0,y=mb?cy+12:0,z=mb?cz-35:0,c=tone(P('sto').name,0x252a32);box(5,22,90,x,y,z,c,{e:0x9aa0a8,m:.5});box(6,12,18,x+1,y+1,z-18,0x515965,{m:.6});box(6,12,18,x+1,y+1,z+16,0x515965,{m:.6})}
if(gpu){const len=n('gpu','len')||320,bad=n('case','gpumax')>0&&len>n('case','gpumax');
box(130,60,len,fx+65,by-bh*.02,-D/2+22+len/2,bad?RED:tone(gpu.name,0x2b2e35),{m:.5,e:0x888888})}
if(psu)box(150,86,160,-W/2+100,-H/2+55,-D/2+95,0x15171a,{m:.5});
$('vmsg').textContent=(cs||mb||cpu||co||ram||gpu||psu)?'Drag to rotate, scroll to zoom. Generic models sized from your specs; red means it won’t fit.':'Pick parts to see them here.'}
const _render=render;render=function(){_render();draw3d()};
render();
</script></body></html>"""

if __name__ == "__main__":
    if not KEY:
        print("Set DEEPSEEK_API_KEY first.")
    n = sum(len(v) for v in CATALOG.values())
    print(f"Catalog: {n} parts" if n else "No catalog yet. Run:  python build_catalog.py")
    print(f"BuildPicker running at http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
