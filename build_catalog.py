"""Build the local parts catalog from BuildCores OpenDB. 

Run once:   python build_catalog.py
Or from a local clone:   python build_catalog.py --dir path/to/buildcores-open-db/open-db

Data: BuildCores OpenDB, CC BY-NC-SA 4.0 (non-commercial use, give credit).
https://github.com/buildcores/buildcores-open-db
"""
import io, json, os, re, sys, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("CATALOG_DIR", os.path.join(HERE, "catalog"))
CATS = {"cpu": "CPU", "mb": "Motherboard", "ram": "RAM", "gpu": "GPU",
        "sto": "Storage", "psu": "PSU", "case": "PCCase", "cool": "CPUCooler"}
FORM = {"ATX": "ATX", "Micro ATX": "mATX", "Mini-ITX": "ITX", "Thin Mini-ITX": "ITX",
        "EATX": "EATX", "XL ATX": "EATX"}


def sock(s):
    return re.sub(r"\s+", "", s or "")


def num(x):
    try:
        return str(round(float(x))) if x not in (None, "") else ""
    except (TypeError, ValueError):
        return ""


def spec(k, d):
    if k == "cpu":
        return {"socket": sock(d.get("socket")), "tdp": num((d.get("specifications") or {}).get("tdp"))}
    if k == "mb":
        return {"socket": sock(d.get("socket")), "ram": (d.get("memory") or {}).get("ram_type") or "",
                "form": FORM.get(d.get("form_factor") or "", "")}
    if k == "ram":
        return {"ram": d.get("ram_type") or ""}
    if k == "gpu":
        return {"len": num(d.get("length")), "tdp": num(d.get("tdp"))}
    if k == "psu":
        return {"watts": num(d.get("wattage"))}
    if k == "case":
        f = d.get("supported_motherboard_form_factors") or []
        form = ("EATX" if any(x in ("EATX", "XL ATX") for x in f) else "ATX" if "ATX" in f
                else "mATX" if "Micro ATX" in f else "ITX" if f else "")
        dm = d.get("dimensions_mm") or {}
        return {"form": form, "gpumax": num(d.get("max_video_card_length")),
                "coolmax": num(d.get("max_cpu_cooler_height")),
                "dw": num(dm.get("width")), "dh": num(dm.get("height")), "dd": num(dm.get("depth"))}
    if k == "cool":
        return {"socket": ", ".join(sock(x) for x in (d.get("cpu_sockets") or [])),
                "height": num(d.get("height")), "aio": "1" if d.get("water_cooled") else ""}
    return {}


def records():
    if "--dir" in sys.argv:
        base = sys.argv[sys.argv.index("--dir") + 1]
        for k, folder in CATS.items():
            p = os.path.join(base, folder)
            for fn in (os.listdir(p) if os.path.isdir(p) else []):
                if fn.endswith(".json"):
                    with open(os.path.join(p, fn), encoding="utf-8") as f:
                        yield k, json.load(f)
        return
    url = "https://codeload.github.com/buildcores/buildcores-open-db/zip/refs/heads/main"
    print("Downloading OpenDB (a few dozen MB, one time)...")
    req = urllib.request.Request(url, headers={"User-Agent": "buildpicker"})
    data = urllib.request.urlopen(req, timeout=600).read()
    z = zipfile.ZipFile(io.BytesIO(data))
    rev = {v: k for k, v in CATS.items()}
    for name in z.namelist():
        m = re.match(r"[^/]+/open-db/([^/]+)/[^/]+\.json$", name)
        if m and m.group(1) in rev:
            yield rev[m.group(1)], json.loads(z.read(name))


def main():
    os.makedirs(OUT, exist_ok=True)
    out = {k: [] for k in CATS}
    for k, d in records():
        md = d.get("metadata") or {}
        name = (md.get("name") or "").strip()
        if not name:
            continue
        s = {a: b for a, b in spec(k, d).items() if b != ""}
        out[k].append({"id": d.get("opendb_id"), "n": name, "y": md.get("releaseYear") or 0,
                       "m": md.get("manufacturer") or "", "c": ", ".join(d.get("color") or []), "s": s})
    for k, items in out.items():
        with open(os.path.join(OUT, k + ".json"), "w", encoding="utf-8") as f:
            json.dump(items, f, separators=(",", ":"))
        print(f"{k}: {len(items)} parts")
    print("Done. Catalog written to", OUT)


if __name__ == "__main__":
    main()
