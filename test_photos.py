"""Run this next to pcpicker.py:  python test_photos.py 
Checks each photo source on YOUR machine and prints what happened. Paste the output if anything fails."""
import pcpicker as pp

NAMES = ["AMD Ryzen 7 9800X3D", "MSI GeForce RTX 5070 12G SHADOW 2X OC GDDR7", "Samsung 990 Pro 2TB SSD M.2-2280 PCIe 4.0 x4 NVMe"]
ok_any = False
for label, fn in pp.IMG_SOURCES:
    print(f"\n=== {label} ===")
    for name in NAMES:
        try:
            res = fn(name)
        except Exception as e:
            print(f"  {name[:40]}: SEARCH FAILED -> {e!r}")
            continue
        good = [(u, t) for u, t in res if pp.relevant(name, t)]
        got = ""
        for u, t in good[:4]:
            try:
                b = pp.http_bytes(u)
                if pp.image_ext(b) and len(b) > 8000:
                    got = f"{u[:60]} ({len(b)//1024} KB)"
                    break
            except Exception:
                pass
        print(f"  {name[:40]}: {len(res)} results, {len(good)} match this exact part, " + (f"downloaded {got}" if got else "nothing downloadable"))
        ok_any = ok_any or bool(got)
print("\nRESULT:", "photos should work." if ok_any else "no source gave a matching photo - paste this whole output to Claude.")
