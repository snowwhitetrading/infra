import sys, fitz
doc = fitz.open(sys.argv[1]); out = sys.argv[2]
for i, p in enumerate(doc, 1):
    t = p.get_text().strip()
    print(f"--- trang {i}: {len(t)} ky tu, {len(p.get_images())} anh")
    if len(t) > 200:
        print(t)
    else:
        p.get_pixmap(dpi=110).save(f"{out}/qd_p{i:02d}.png")
