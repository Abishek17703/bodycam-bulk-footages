import hashlib, html, json, os, re, urllib.parse, urllib.request
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont

OUT_DIR = os.environ.get("OUT_DIR", "/tmp/case_photos")
IMG_DIR = os.path.join(OUT_DIR, "images")
os.makedirs(IMG_DIR, exist_ok=True)

HDR = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

QUERIES = [
    ("mackenzie_court", "Mackenzie Shirilla courtroom trial Cuyahoga County"),
    ("mackenzie_mugshot", "Mackenzie Shirilla mugshot Ohio Reformatory for Women"),
    ("victims_dominic_davion", "Dominic Russo Davion Flanagan Strongsville Ohio"),
    ("crash_toyota_brick", "Mackenzie Shirilla Toyota Camry crash Plidco brick building Strongsville"),
    ("judge_russo", "Judge Nancy Margaret Russo Mackenzie Shirilla verdict"),
    ("mackenzie_teen", "Mackenzie Shirilla Dominic Russo together photo"),
]

BAD_DOMAINS = ["shutterstock", "gettyimages", "istockphoto", "alamy", "dreamstime", "123rf", "depositphotos", "vecteezy"]

def bing_image_urls(query, limit=8):
    u = f"https://www.bing.com/images/search?q={urllib.parse.quote_plus(query)}&form=HDRSC2&first=1"
    try:
        req = urllib.request.Request(u, headers=HDR)
        body = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", errors="ignore")
        # Extract murl (direct media URLs) from Bing image cards
        raw_urls = re.findall(r'murl&quot;:&quot;(https?://[^&]+?)&quot;', body)
        if not raw_urls:
            raw_urls = re.findall(r'"murl":"(https?://[^"]+?)"', body)
        clean = []
        for ru in raw_urls:
            ru = html.unescape(ru).replace("\\/", "/")
            low = ru.lower()
            if any(bd in low for bd in BAD_DOMAINS):
                continue
            if ru not in clean:
                clean.append(ru)
        return clean[:limit]
    except Exception as e:
        print(f"[BING ERR] {query}: {e}", flush=True)
        return []

def run():
    saved = []
    seen_hashes = set()
    idx = 0
    for cat, q in QUERIES:
        urls = bing_image_urls(q, limit=8)
        got = 0
        for u in urls:
            if got >= 3:
                break
            try:
                req = urllib.request.Request(u, headers={**HDR, "Referer": "https://www.bing.com/"})
                data = urllib.request.urlopen(req, timeout=15).read()
                if len(data) < 15_000 or len(data) > 10_000_000:
                    continue
                h = hashlib.md5(data).hexdigest()[:12]
                if h in seen_hashes:
                    continue
                im = Image.open(BytesIO(data)).convert("RGB")
                w, hh = im.size
                if w < 500 or hh < 300:
                    continue
                seen_hashes.add(h)
                fname = f"p{idx:02d}_{cat}.jpg"
                im.save(os.path.join(IMG_DIR, fname), quality=90)
                saved.append({"idx": idx, "cat": cat, "file": fname, "w": w, "h": hh, "url": u})
                print(f"[OK #{idx:02d}] {cat} | {w}x{hh} | {u[:75]}", flush=True)
                idx += 1
                got += 1
            except Exception:
                continue

    with open(os.path.join(OUT_DIR, "photos_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(saved, f, indent=2)

    # Build single visual QA contact sheet (4 columns)
    if saved:
        tw, th = 360, 220
        cols = 4
        rows = (len(saved) + cols - 1) // cols
        canvas = Image.new("RGB", (cols * (tw + 8) + 8, rows * (th + 28) + 12), (16, 18, 24))
        draw = ImageDraw.Draw(canvas)
        for i, it in enumerate(saved):
            r, c = divmod(i, cols)
            x, y = 8 + c * (tw + 8), 8 + r * (th + 28)
            im = Image.open(os.path.join(IMG_DIR, it["file"])).convert("RGB")
            im.thumbnail((tw, th))
            canvas.paste(im, (x + (tw - im.width) // 2, y + 20 + (th - im.height) // 2))
            draw.text((x + 2, y + 2), f"[{it['idx']:02d}] {it['cat'][:18]} {it['w']}x{it['h']}", fill=(255, 225, 95))
        qa_p = os.path.join(OUT_DIR, "photos_qa_sheet.jpg")
        canvas.save(qa_p, quality=85)
        print(f"[QA SHEET] {qa_p} ({len(saved)} real photos)", flush=True)

if __name__ == "__main__":
    run()
