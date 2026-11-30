"""Build the local parts catalog from BuildCores OpenDB. 

Run once:   python build_catalog.py
Or from a local clone:   python build_catalog.py --dir path/to/buildcores-open-db/open-db

Data: BuildCores OpenDB, CC BY-NC-SA 4.0 (non-commercial use, give credit).
https://github.com/buildcores/buildcores-open-db
"""
import io, json, os, re, sys, tempfile, time, urllib.request, zipfile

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


def year(y):
    """Release year, or 0 if missing/garbled (the data has typos like 20117)."""
    try:
        y = int(y)
    except (TypeError, ValueError):
        return 0
    return y if 1995 <= y <= 2030 else 0


def write_json(path, items):
    """Write the whole file in one go, retrying. Some drives (cloud-synced or external, e.g. G:) fail
    with 'OSError 22' on many small writes or while a sync tool has the file locked."""
    data = json.dumps(items, separators=(",", ":")).encode("utf-8")
    tmp = path + ".new"
    last = None
    for _ in range(5):
        try:
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)  # old file stays intact until the new one is fully written
            return
        except OSError as e:
            last = e
            time.sleep(1.5)
    fb = os.path.join(tempfile.gettempdir(), os.path.basename(path))
    with open(fb, "wb") as f:
        f.write(data)
    raise SystemExit(f"Couldn't write {path} ({last}). Saved a good copy to {fb}: copy it into the "
                     f"catalog folder yourself, or set CATALOG_DIR to a folder on your C: drive.")


def main():
    os.makedirs(OUT, exist_ok=True)
    out = {k: [] for k in CATS}
    for k, d in records():
        md = d.get("metadata") or {}
        name = (md.get("name") or "").strip()
        if not name:
            continue
        s = {a: b for a, b in spec(k, d).items() if b != ""}
        out[k].append({"id": d.get("opendb_id"), "n": name, "y": year(md.get("releaseYear")),
                       "m": md.get("manufacturer") or "", "c": ", ".join(d.get("color") or []), "s": s})
    for k, items in out.items():
        write_json(os.path.join(OUT, k + ".json"), items)
        print(f"{k}: {len(items)} parts")
    print("Done. Catalog written to", OUT)


if __name__ == "__main__":
    main()
 