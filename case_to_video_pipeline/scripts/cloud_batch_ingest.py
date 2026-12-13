import concurrent.futures
import hashlib
import html
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from io import BytesIO

import cv2
import numpy as np
from PIL import Image, ImageDraw

CASE_KEY = os.environ.get("CASE_KEY", "s1_autumn_bardisa")
WORK_DIR = os.environ.get("WORK_DIR", "/tmp/batch_ingest")
RAW_DIR = os.path.join(WORK_DIR, "raw_bwc")
IMG_DIR = os.path.join(WORK_DIR, "photos")
OUT_DIR = os.path.join(WORK_DIR, "audit_out")
for d in (RAW_DIR, IMG_DIR, OUT_DIR):
    os.makedirs(d, exist_ok=True)

CASES = {
    "lf1_sydney_powell": {
        "bwc": [
            ("01_1515_EStotridge.mp4", "1lZstsGfZ4J_1Uus2TuT_43W802WMsq1u"),
            ("02_1551_ASclafani.mp4", "1M26eEt7hdHToRg14o9pKFFZLsWBTB6ci"),
            ("03_1551_CBeyers.mp4", "1pwGlnugsC0V3DiHZxGI3lO8CYDD2OFNR"),
            ("04_1551_CBrooks.mp4", "1mlekTbgofCXe9ddLVoZSDv7gN02uP6rv"),
            ("05_1551_CRios.mp4", "1eFlya-hlgVcuTDXVYYeqI35uUdYDFuub"),
            ("06_1551_JWhitehead.mp4", "1A4iE5HLsiurkjiTyHZ5OmygcBIL0QYnu"),
            ("07_1551_SBrowning.mp4", "17KGyDMv5E35AEZass9u2_EQqJN3SZ0g-"),
            ("08_1555_TFuller.mp4", "1C8Tu3cJbyRJWwe42hPqYjmPEn3-Pxu_d"),
            ("09_1555_Car162_Front.mp4", "11LGOV3tGOCelglvmMtWVacwSC4QMZhqa"),
            ("10_1606_PBarahona.mp4", "1Vo2nQZNeUfiITslu3THuleQlKdpBb0VJ"),
            ("11_ICC_2.mp4", "1o_y2OUR5zzSqVrgk2oRLzaEn7LvGGDUN"),
        ],
        "photos": [
            ("sydney_portrait", "Sydney Powell Akron Ohio Mount Union"),
            ("sydney_court", "Sydney Powell courtroom trial Summit County"),
            ("brenda_powell", "Brenda Powell Akron Children's Hospital"),
            ("mount_union", "University of Mount Union campus Alliance Ohio"),
            ("sydney_mugshot", "Sydney Powell mugshot Akron police"),
        ],
    },
    "lf2_marc_anthony_taylor": {
        "bwc": [
            ("01_Kanner_Hwy_1.mp4", "14vjnVTDGm-TFcFxXSi5TZyvfiz5b90Je"),
            ("02_Kanner_Hwy_2.mp4", "16wIR1FTOP6R_kaujKUHuBBR2XBHden_e"),
            ("03_Kanner_Hwy_3.mp4", "1-UWeQ5BGOmLMxoHa1YtvrRrr94Q8pQJD"),
            ("04_1356_D01AE2117.mp4", "1cZNlOpDiCUFLVeYUglbyku2V4sgL9nSh"),
            ("05_1356_Fleet_Front.mp4", "1gJv8zYgywlACqIsBAcnM6-buSy4IfKyP"),
            ("06_1357_D01AF814V.mp4", "1E-knCDEeC1siExC_7xfMyhBKEsH5x1Ls"),
            ("07_1359_D01AG1733.mp4", "1iIYDi0NWDhO_8u68pTrIqBil4IK7MbT7"),
            ("08_1404_D01AE2117.mp4", "1gdTAmRDmVBKZDTiVy4hnS_WJnNJmneCz"),
            ("09_1408_D01AF814V.mp4", "1_JjHHDoMXR2mqV_Zghtddl8SeveY8jyl"),
            ("10_1414_D01AF814V.mp4", "1vOWztnAKJ2ZVCjFKUdUE97lBR4tp3K2C"),
            ("11_1421_D01AF814V.mp4", "1iekwzatiMCj7Ru4eH6STgry3IyeQqNpG"),
            ("12_1433_Fleet_Int.mp4", "1v6-oZB8i_pT5-jwom1NhE_lsmSWyvZYh"),
            ("13_Fraud_1.mp4", "1SvsAwvgQCFnvi4T_QL65QuILYIi5xNLy"),
            ("14_Fraud_short.mp4", "1M8yyfZ1ij3RW3XlbXx4Yv1hM4Tue-Bdt"),
            ("15_3rdParty_1080p.mp4", "190R7QZGz9OWxhL491axJOJDJVmKfiNRf"),
        ],
        "photos": [
            ("taylor_mugshot", "Marc Anthony Taylor mugshot Martin County Sheriff"),
            ("taylor_check", "Marc Anthony Taylor 1 million check Martin County"),
            ("midflorida_stuart", "MidFlorida Credit Union Kanner Highway Stuart Florida"),
            ("martin_sheriff", "Martin County Sheriff Office Florida patrol car"),
        ],
    },
    "s1_autumn_bardisa": {
        "bwc": [
            ("01_bardisa.mp4", "1Xu2ASm3FHX0KJ79qmu3SCQpNqGoBEY3t"),
            ("02_bardisa.mp4", "1sqsS4FmysZrn4RmbDd_gyz_-NXl76O5o"),
            ("03_bardisa.mp4", "1lN4Et16jn1uYpHn7EgTLyjzo02NIh7Rw"),
            ("04_bardisa.mp4", "1EFheVsE5crZxvy9onUoTb-0ST2i4suH9"),
        ],
        "photos": [
            ("bardisa_mugshot", "Autumn Marie Bardisa mugshot Flagler County"),
            ("adventhealth_pc", "AdventHealth Palm Coast hospital Florida exterior"),
        ],
    },
    "s2_whitney_rose": {
        "bwc": [
            ("01_CLEMENTI_DASH.mp4", "12n8KsHiO54cOqEiBdxvKa4GB6ItoCEQU"),
            ("02_CLEMENTI_BWC.mp4", "1iIUavwMBESqCALceejN1hg-t907Lhzys"),
            ("03_POWESKI_CABIN.mp4", "1fpGX8n1KTJSExqoevr6nNqv5pyr9Hcj_"),
            ("04_POWESKI_BWC.mp4", "145ueERL86A27WeB9bIfXYRxVmrGZxkCP"),
        ],
        "photos": [],
    },
    "s3_jermel_jones": {
        "bwc": [
            ("01_Cruz_33s.mp4", "1C429EH6-Ii--IkMQ1S0ErXRM-HocIL3j"),
            ("02_Cruz_59s.mp4", "1J-pbO2Mm5xv1BS-4YbllisPRmKj6pwnj"),
            ("03_Cruz_4m28s.mp4", "1q2Ry-zXvoivXa-b7onSyuJZ1j-tJmyRQ"),
            ("04_Wynn_10m43s.mp4", "1BVpmJd210DlEgMNqo8P0KopQ1-qs42nd"),
            ("05_Wynn_17m08s.mp4", "1yrEQog-XtZo_Wuy3mdk_coZXSghJA0I_"),
            ("06_3rdParty.mp4", "1U4Cjs1aDpth6mnSyf5oVK9NhoLU7Vzbv"),
        ],
        "photos": [
            ("jones_chuck_e", "Jermel Jones Chuck E Cheese Tallahassee arrest"),
            ("jones_mugshot", "Jermel Jones Tallahassee mugshot"),
        ],
    },
    "s4_orlando_airport": {
        "bwc": [
            ("01_mco.mp4", "1ZQfyxirLJorZeNGUwBh9Tl14TyDaw8Nv"),
            ("02_mco.mp4", "1UBYEdAb1m3YSMVJfYUT4fFPYT_HbSfKj"),
            ("03_mco.mp4", "1y7fgwDgQoGtWT9y1CqhmVCSptRR2bQ0e"),
            ("04_mco.mp4", "13uRvbAFMw1-Uh4z-1EyoXYIniy0Py2rM"),
        ],
        "photos": [],
    },
    "s5_alexis_carrington": {
        "bwc": [
            ("01_RP23_720p.mp4", "13NIH0nq-lJaAxcqnWGL5rRJai9nhgNHy"),
            ("02_RP23_1024.mp4", "1iaUKdrYXOlMwVbvcA35-bGNQSioXTQKW"),
            ("03_RP23_dash.mp4", "1pkKIdbneNep2Hb5X2gTkg-_dmnM2Oc9U"),
        ],
        "photos": [],
    },
}

HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"}
BAD_DOMAINS = ["shutterstock", "gettyimages", "istockphoto", "alamy", "dreamstime", "123rf", "depositphotos"]


def get_drive_token():
    data = urllib.parse.urlencode({
        "client_id": os.environ["GDRIVE_CLIENT_ID"],
        "client_secret": os.environ["GDRIVE_CLIENT_SECRET"],
        "refresh_token": os.environ["GDRIVE_REFRESH_TOKEN"],
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data)
    return json.loads(urllib.request.urlopen(req, timeout=30).read())["access_token"]


def download_drive_file(item, tok):
    fname, fid = item
    dst = os.path.join(RAW_DIR, fname)
    for attempt in range(4):
        try:
            req = urllib.request.Request(
                f"https://www.googleapis.com/drive/v3/files/{fid}?alt=media",
                headers={"Authorization": f"Bearer {tok}"},
            )
            total = 0
            with urllib.request.urlopen(req, timeout=300) as resp, open(dst, "wb") as f:
                while True:
                    chunk = resp.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    total += len(chunk)
            print(f"[DL OK] {fname} ({total/1e6:.1f} MB)", flush=True)
            return dst
        except Exception as e:
            print(f"[DL RETRY {attempt+1}] {fname}: {e}", flush=True)
            time.sleep(3)
    raise RuntimeError(f"Failed {fname}")


def probe_video(path):
    out = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", path
    ]).decode())
    dur = float(out.get("format", {}).get("duration", 0))
    v = next((s for s in out.get("streams", []) if s.get("codec_type") == "video"), {})
    return {"duration": round(dur, 2), "width": v.get("width", 0), "height": v.get("height", 0)}


def transcribe_all(bwc_list):
    from faster_whisper import WhisperModel
    model = WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=4)
    results = {}
    for fname, fid in bwc_list:
        path = os.path.join(RAW_DIR, fname)
        if not os.path.exists(path):
            continue
        meta = probe_video(path)
        dur = meta["duration"]
        # Transcribe first 12 minutes; if > 15 min, also transcribe middle 4 min and last 4 min
        windows = [(0.0, min(dur, 720.0))]
        if dur > 960.0:
            mid = max(720.0, dur * 0.50)
            windows.append((mid, min(dur, mid + 240.0)))
            tail = max(mid + 240.0, dur - 240.0)
            if tail < dur - 10:
                windows.append((tail, dur))
        segs_out = []
        for wi, (w0, w1) in enumerate(windows):
            wav = os.path.join(WORK_DIR, f"{fname}_w{wi}.wav")
            subprocess.run(
                ["ffmpeg", "-y", "-ss", str(w0), "-t", str(w1 - w0), "-i", path, "-vn", "-ac", "1", "-ar", "16000", wav],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
            if os.path.exists(wav) and os.path.getsize(wav) > 10000:
                segments, _ = model.transcribe(wav, vad_filter=True, beam_size=1)
                for s in segments:
                    txt = s.text.strip()
                    if len(txt) >= 3:
                        segs_out.append({"s": round(w0 + s.start, 1), "e": round(w0 + s.end, 1), "t": txt})
                os.remove(wav)
        results[fname] = {"id": fid, "meta": meta, "segments": segs_out}
        print(f"[TR] {fname} ({dur/60:.1f}m, {meta['width']}x{meta['height']}): {len(segs_out)} segs", flush=True)
    with open(os.path.join(OUT_DIR, f"{CASE_KEY}_transcripts.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    return results


def build_sheets(results):
    tw, th, cols = 280, 158, 6
    items = list(results.items())
    chunk_size = 6
    for pi in range(0, len(items), chunk_size):
        chunk = items[pi:pi + chunk_size]
        canvas = Image.new("RGB", (cols * (tw + 6) + 6, len(chunk) * (th + 24) + 10), (16, 18, 24))
        draw = ImageDraw.Draw(canvas)
        for ri, (fname, info) in enumerate(chunk):
            path = os.path.join(RAW_DIR, fname)
            dur = info["meta"]["duration"]
            times = np.linspace(max(1.5, dur * 0.04), max(3.0, dur * 0.92), cols)
            cap = cv2.VideoCapture(path)
            y = 6 + ri * (th + 24)
            for ci, t in enumerate(times):
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
                ok, frame = cap.read()
                x = 6 + ci * (tw + 6)
                if ok:
                    rgb = cv2.cvtColor(cv2.resize(frame, (tw, th)), cv2.COLOR_BGR2RGB)
                    canvas.paste(Image.fromarray(rgb), (x, y + 16))
                mm, ss = divmod(int(t), 60)
                lbl = f"{fname[:17]} {mm:02d}:{ss:02d}" if ci == 0 else f"{mm:02d}:{ss:02d} ({int(t)}s)"
                draw.text((x + 2, y + 1), lbl, fill=(255, 225, 95) if ci == 0 else (210, 230, 255))
            cap.release()
        canvas.save(os.path.join(OUT_DIR, f"{CASE_KEY}_qa_p{(pi//chunk_size)+1}.jpg"), quality=80)


def fetch_photos(photo_queries):
    if not photo_queries:
        return
    saved, seen = [], set()
    idx = 0
    for cat, q in photo_queries:
        u = f"https://www.bing.com/images/search?q={urllib.parse.quote_plus(q)}&form=HDRSC2&first=1"
        try:
            body = urllib.request.urlopen(urllib.request.Request(u, headers=HDR), timeout=20).read().decode("utf-8", errors="ignore")
            raw_urls = re.findall(r'murl&quot;:&quot;(https?://[^&]+?)&quot;', body) or re.findall(r'"murl":"(https?://[^"]+?)"', body)
            got = 0
            for ru in raw_urls[:12]:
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
                    if im.width < 480 or im.height < 270:
                        continue
                    seen.add(h)
                    fn = f"p{idx:02d}_{cat}.jpg"
                    im.save(os.path.join(IMG_DIR, fn), quality=90)
                    saved.append({"idx": idx, "cat": cat, "file": fn, "w": im.width, "h": im.height, "url": ru})
                    idx += 1
                    got += 1
                except Exception:
                    continue
        except Exception:
            pass
    with open(os.path.join(OUT_DIR, f"{CASE_KEY}_photos_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(saved, f, indent=2)
    if saved:
        tw, th, cols = 340, 210, 4
        rows = (len(saved) + cols - 1) // cols
        canvas = Image.new("RGB", (cols * (tw + 8) + 8, rows * (th + 26) + 10), (16, 18, 24))
        draw = ImageDraw.Draw(canvas)
        for i, it in enumerate(saved):
            r, c = divmod(i, cols)
            x, y = 8 + c * (tw + 8), 8 + r * (th + 26)
            im = Image.open(os.path.join(IMG_DIR, it["file"])).convert("RGB")
            im.thumbnail((tw, th))
            canvas.paste(im, (x + (tw - im.width) // 2, y + 18 + (th - im.height) // 2))
            draw.text((x + 2, y + 2), f"[{it['idx']:02d}] {it['cat'][:18]} {it['w']}x{it['h']}", fill=(255, 225, 95))
        canvas.save(os.path.join(OUT_DIR, f"{CASE_KEY}_photos_qa.jpg"), quality=84)
    print(f"[PHOTOS] {CASE_KEY}: {len(saved)} fetched", flush=True)


if __name__ == "__main__":
    cfg = CASES[CASE_KEY]
    tok = get_drive_token()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(lambda it: download_drive_file(it, tok), cfg["bwc"]))
    res = transcribe_all(cfg["bwc"])
    build_sheets(res)
    fetch_photos(cfg["photos"])
    print(f"BATCH AUDIT COMPLETE: {CASE_KEY}", flush=True)
