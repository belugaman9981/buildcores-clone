"""Run this next to pcpicker.py:  python test_photos.py
Checks each photo source on YOUR machine and prints what happened. Paste the output if anything fails."""
import pcpicker as pp

NAMES = ["AMD Ryzen 7 9800X3D", "MSI GeForce RTX 5070 12G SHADOW 2X OC", "Samsung 990 Pro 2TB"]
ok_any = False
for label, fn in pp.IMG_SOURCES:
    print(f"\n=== {label} ===")
    for name in NAMES:
        try:
            urls = fn(name)
        except Exception as e:
            print(f"  {name}: SEARCH FAILED -> {e!r}")
            continue
        got = ""
        for u in urls[:4]:
            try:
                b = pp.http_bytes(u)
                if pp.image_ext(b) and len(b) > 4000:
                    got = f"{u[:70]} ({len(b)//1024} KB)"
                    break
            except Exception as e:
                last = repr(e)[:60]
        print(f"  {name}: {len(urls)} results, " + (f"downloaded {got}" if got else "no image could be downloaded"))
        ok_any = ok_any or bool(got)
print("\nRESULT:", "photos should work." if ok_any else "no source worked - paste this whole output to Claude.")
