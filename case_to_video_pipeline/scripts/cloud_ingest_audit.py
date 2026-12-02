import concurrent.futures, hashlib, html, json, os, re, subprocess, time, urllib.parse, urllib.request
from io import BytesIO
import cv2, numpy as np
from PIL import Image, ImageDraw

WORK_DIR = os.environ.get("WORK_DIR", "/tmp/case_ingest")
RAW_DIR = os.path.join(WORK_DIR, "raw_bwc")
IMG_DIR = os.path.join(WORK_DIR, "extra_imgs")
OUT_DIR = os.path.join(WORK_DIR, "audit_out")
for d in (RAW_DIR, IMG_DIR, OUT_DIR):
    os.makedirs(d, exist_ok=True)

# 11 UNTAPPED Mackenzie Shirilla BWC clips from Drive (~1.5 GB total) to unlock rich non-repeating visuals & scenes!
BWC_FILES = [
    ("15_0731_0621_BWC.mp4", "15v7f0kwoR4nDXxV9yBKXQyCViYrTiR8N"),  # 479MB, 25.2m (first responder at 6:21 AM!)
    ("26_0731_0715_BWC.mp4", "1ZWl7_dDr2l4xddcP_A_l5FQFk0YBhW3T"),  # 51MB, 2.8m
    ("27_0731_0719_BWC.mp4", "1pE9vvcJsUhIctCMRvsGvAUA6ZhIv0dE2"),  # 70MB, 3.1m
    ("31_0731_0749_BWC.mp4", "1pqOGrfiZfrRzRyWUP4tCPAF5rdBGEJ2X"),  # 47MB, 3.2m
    ("33_0731_0749_BWC.mp4", "1b9wkUpFJN2suoHf_nlLxgeGGy4DcXc4M"),  # 102MB, 5.3m
    ("36_0731_0805_BWC.mp4", "1Rv8AuA-fpZMq537VczqyXwKyhsIwxSuM"),  # 81MB, 6.9m
    ("37_0731_0805_BWC.mp4", "1h_Rw-8WNt8_yG71s7td7ZgtYSsNEB6Pe"),  # 113MB, 7.5m
    ("42_0731_0835_BWC.mp4", "1F9MrpIlZXdD9uuWLSpvkKY-vYIId9dy1"),  # 232MB, 20.5m
    ("48_0731_0932_FRONT.mp4", "1pTL6vj7jKwAp7BGsBz_ZiBlFPIxZW4Sw"),# 68MB, 3.2m (1280x720!)
    ("50_0731_0933_BWC.mp4", "1h-YZPDWZBqMK_799WQm7i4Bam-bEdJGv"),  # 60MB, 3.3m
    ("51_0731_0934_BWC.mp4", "18Gqd0BbtYTMNGWaZVjGzicn0WpxVPPB-"),  # 72MB, 2.8m
]

EXTRA_PHOTO_QUERIES = [
    ("surveillance_camry", "Mackenzie Shirilla surveillance video Toyota Camry Progress Drive"),
    ("plidco_building_damage", "Plidco building Strongsville brick wall crash Mackenzie Shirilla"),
    ("edr_blackbox_trial", "Mackenzie Shirilla trial evidence speed 100 mph data exhibit"),
    ("shirilla_hospital", "Mackenzie Shirilla hospital pink slippers police photo"),
    ("shirilla_family_court", "Dominic Russo family Davion Flanagan family court Mackenzie Shirilla"),
]

HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"}
BAD_DOMAINS = ["shutterstock", "gettyimages", "istockphoto", "alamy", "dreamstime", "123rf", "depositphotos"]

def get_drive_token():
    data = urllib.parse.urlencode({
        "client_id": os.environ["GDRIVE_CLIENT_ID"],
        "client_secret": os.environ["GDRIVE_CLIENT_SECRET"],
        "refresh_token": os.environ["GDRIVE_REFRESH_TOKEN"],
        "grant_type": "refresh_token",
    }).encode()
    return json.loads(urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=data), timeout=30).read())["access_token"]

def download_drive_file(item, tok):
    fname, fid = item
    dst = os.path.join(RAW_DIR, fname)
    for attempt in range(4):
        try:
            req = urllib.request.Request(f"https://www.googleapis.com/drive/v3/files/{fid}?alt=media", headers={"Authorization": f"Bearer {tok}"})
            total = 0
            with urllib.request.urlopen(req, timeout=300) as resp, open(dst, "wb") as f:
                while True:
                    chunk = resp.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    total += len(chunk)
            print(f"[DRIVE OK] {fname} ({total/1e6:.1f} MB)", flush=True)
            return dst
        except Exception as e:
            print(f"[RETRY] {fname}: {e}", flush=True)
            time.sleep(3)
    raise RuntimeError(f"Failed {fname}")

def probe_video(path):
    out = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", path
    ]).decode())
    dur = float(out.get("format", {}).get("duration", 0))
    v = next((s for s in out.get("streams", []) if s.get("codec_type") == "video"), {})
    return {"duration": round(dur, 2), "width": v.get("width", 0), "height": v.get("height", 0)}

def transcribe_all():
    from faster_whisper import WhisperModel
    model = WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=4)
    results = {}
    for fname, _ in BWC_FILES:
        path = os.path.join(RAW_DIR, fname)
        if not os.path.exists(path):
            continue
        meta = probe_video(path)
        wav = os.path.join(WORK_DIR, fname + ".wav")
        subprocess.run(["ffmpeg", "-y", "-i", path, "-t", str(min(meta["duration"], 600)), "-vn", "-ac", "1", "-ar", "16000", wav],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        segs_out = []
        if os.path.exists(wav) and os.path.getsize(wav) > 10000:
            segments, _ = model.transcribe(wav, vad_filter=True, beam_size=1)
            for s in segments:
                txt = s.text.strip()
                if len(txt) >= 3:
                    segs_out.append({"s": round(s.start, 2), "e": round(s.end, 2), "t": txt})
            os.remove(wav)
        results[fname] = {"meta": meta, "segments": segs_out}
        print(f"[TR] {fname} ({meta['duration']/60:.1f}m): {len(segs_out)} segs", flush=True)
    with open(os.path.join(OUT_DIR, "transcripts_more.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    return results

def build_sheets(results):
    tw, th = 320, 180
    items = list(results.items())
    for pi, chunk in enumerate([items[:6], items[6:]], 1):
        if not chunk:
            continue
        canvas = Image.new("RGB", (4 * (tw + 8) + 8, len(chunk) * (th + 26) + 12), (16, 18, 24))
        draw = ImageDraw.Draw(canvas)
        for ri, (fname, info) in enumerate(chunk):
            path = os.path.join(RAW_DIR, fname)
            dur = info["meta"]["duration"]
            times = np.linspace(max(2, dur * 0.08), max(4, min(dur - 2, dur * 0.88)), 4)
            cap = cv2.VideoCapture(path)
            y = 8 + ri * (th + 26)
            for ci, t in enumerate(times):
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
                ok, frame = cap.read()
                x = 8 + ci * (tw + 8)
                if ok:
                    rgb = cv2.cvtColor(cv2.resize(frame, (tw, th)), cv2.COLOR_BGR2RGB)
                    canvas.paste(Image.fromarray(rgb), (x, y + 18))
                mm, ss = divmod(int(t), 60)
                lbl = f"{fname[:15]} {mm:02d}:{ss:02d}" if ci == 0 else f"{mm:02d}:{ss:02d} ({int(t)}s)"
                draw.text((x + 3, y + 2), lbl, fill=(255, 225, 95) if ci == 0 else (210, 230, 255))
            cap.release()
        canvas.save(os.path.join(OUT_DIR, f"shirilla_more_p{pi}.jpg"), quality=80)

def fetch_extra_photos():
    saved, seen = [], set()
    idx = 0
    for cat, q in EXTRA_PHOTO_QUERIES:
        u = f"https://www.bing.com/images/search?q={urllib.parse.quote_plus(q)}&form=HDRSC2&first=1"
        try:
            body = urllib.request.urlopen(urllib.request.Request(u, headers=HDR), timeout=20).read().decode("utf-8", errors="ignore")
            raw_urls = re.findall(r'murl&quot;:&quot;(https?://[^&]+?)&quot;', body) or re.findall(r'"murl":"(https?://[^"]+?)"', body)
            got = 0
            for ru in raw_urls[:10]:
                if got >= 3:
                    break
                ru = html.unescape(ru).replace("\\/", "/")
                if any(bd in ru.lower() for bd in BAD_DOMAINS):
                    continue
                try:
                    data = urllib.request.urlopen(urllib.request.Request(ru, headers={**HDR, "Referer": "https://www.bing.com/"}), timeout=15).read()
                    if len(data) < 15_000 or len(data) > 10_000_000:
                        continue
                    h = hashlib.md5(data).hexdigest()[:12]
                    if h in seen:
                        continue
                    im = Image.open(BytesIO(data)).convert("RGB")
                    if im.width < 500 or im.height < 280:
                        continue
                    seen.add(h)
                    fn = f"e{idx:02d}_{cat}.jpg"
                    im.save(os.path.join(IMG_DIR, fn), quality=90)
                    saved.append({"idx": idx, "cat": cat, "file": fn, "w": im.width, "h": im.height, "url": ru})
                    idx += 1
                    got += 1
                except Exception:
                    continue
        except Exception:
            pass
    with open(os.path.join(OUT_DIR, "extra_photos_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(saved, f, indent=2)
    if saved:
        tw, th, cols = 360, 220, 4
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
        canvas.save(os.path.join(OUT_DIR, "extra_photos_qa.jpg"), quality=85)
    print(f"[EXTRA PHOTOS] {len(saved)} fetched", flush=True)

if __name__ == "__main__":
    tok = get_drive_token()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(lambda it: download_drive_file(it, tok), BWC_FILES))
    res = transcribe_all()
    build_sheets(res)
    fetch_extra_photos()
    print("UNTAPPED SHIRILLA AUDIT COMPLETE!", flush=True)
