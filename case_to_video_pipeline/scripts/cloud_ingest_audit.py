import concurrent.futures
import json
import os
import subprocess
import time
import urllib.parse
import urllib.request

import cv2
import numpy as np
from PIL import Image, ImageDraw

WORK_DIR = os.environ.get("WORK_DIR", "/tmp/case_ingest")
RAW_DIR = os.path.join(WORK_DIR, "raw_bwc")
OUT_DIR = os.path.join(WORK_DIR, "audit_out")
for d in (RAW_DIR, OUT_DIR):
    os.makedirs(d, exist_ok=True)

# Top 10 most promising Mackenzie Shirilla clips spanning July 31 crash scene + morning recon + Aug 1-2 interviews (~1.6GB total)
BWC_FILES = [
    ("11_0731_0620_FRONT_1080p.mp4", "1mYRY-azsBCEhSF640c5uu_qPmjtCRJOL"),   # 563MB, 26.4m, 1080p
    ("17_0731_0623_FRONT_720p.mp4",  "1RUBMNBcKAThLuWcwvN1V-7kT72bfbvmq"),   # 143MB, 7.2m, 720p
    ("18_0731_0624_BWC.mp4",         "1luj5p-2JEPO6a-jtbdA4yZxC-zpq3Nvf"),   # 181MB, 9.9m
    ("30_0731_0746_BWC.mp4",         "18-YS89-X94AhnS4tejbc9kbaVAIBQ3Z1"),   # 148MB, 8.0m
    ("32_0731_0749_BWC.mp4",         "1PTXjJwhehTFF9DaIrfJQzrSnWAcv1eFC"),   # 162MB, 8.8m
    ("44_0731_0848_FRONT_720p.mp4",  "1QNh8cXvp8ztwy6QUQ-G6zxoG0-tcO9bn"),   # 79MB, 5.9m, 720p
    ("49_0731_0932_BWC.mp4",         "1NZJWUlkrOxdiOeR_HedvI1_tsHU6CMJY"),   # 118MB, 6.5m
    ("52_0801_1945_BWC.mp4",         "1SvWGunCdIypeht5oe00JtBdLG4xP1a5A"),   # 37MB, 1.9m
    ("53_0802_1704_BWC.mp4",         "12tu1f14nPxdthI1_81Wb5shJtiqYzBxc"),   # 141MB, 14.1m
    ("54_0802_1742_BWC.mp4",         "1cY710twUeX7rwAXu-bzKtQ6IMNn_O3Ui"),   # 119MB, 9.3m
    ("55_0802_1947_BWC.mp4",         "1jWDsaZurWrbc3WOFJKwmkUp5_uZaiZpQ"),   # 60MB, 3.3m
    ("56_0802_1955_BWC.mp4",         "1eM8680XCF2uDFElMP2b6eVQu3Svw4IkU"),   # 88MB, 4.8m
    ("57_0802_2004_BWC.mp4",         "1-1zIv1HnP-vOZBaTkz5cAwakVlQPJQnY"),   # 55MB, 3.1m
]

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
            print(f"[DRIVE OK] {fname} ({total/1e6:.1f} MB)", flush=True)
            return dst
        except Exception as e:
            print(f"[DRIVE RETRY {attempt+1}] {fname}: {e}", flush=True)
            time.sleep(3)
    raise RuntimeError(f"Failed downloading {fname}")

def probe_video(path):
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration:stream=codec_type,width,height",
        "-of", "json", path
    ]
    out = json.loads(subprocess.check_output(cmd).decode())
    dur = float(out.get("format", {}).get("duration", 0))
    v = next((s for s in out.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in out.get("streams", []) if s.get("codec_type") == "audio"), None)
    return {"duration": round(dur, 2), "width": v.get("width", 0), "height": v.get("height", 0), "has_audio": a is not None}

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
        max_sec = min(meta["duration"], 900)
        subprocess.run(
            ["ffmpeg", "-y", "-i", path, "-t", str(max_sec), "-vn", "-ac", "1", "-ar", "16000", wav],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
        )
        segs_out = []
        if os.path.exists(wav) and os.path.getsize(wav) > 10000:
            segments, _ = model.transcribe(wav, vad_filter=True, beam_size=1)
            for s in segments:
                txt = s.text.strip()
                if len(txt) >= 3:
                    segs_out.append({"s": round(s.start, 2), "e": round(s.end, 2), "t": txt})
            os.remove(wav)
        results[fname] = {"meta": meta, "segments": segs_out}
        print(f"[TRANSCRIPT] {fname} ({meta['width']}x{meta['height']}, {meta['duration']/60:.1f}m): {len(segs_out)} segs", flush=True)
    with open(os.path.join(OUT_DIR, "transcripts_shirilla.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    return results

def build_contact_sheets(results):
    tw, th = 320, 180
    # Build 2 combined multi-clip visual sheets (4 frames per clip -> 13 clips x 4 frames = 52 frames across 2 compact JPGs!)
    items = list(results.items())
    for page_idx, chunk in enumerate([items[:7], items[7:]], 1):
        if not chunk:
            continue
        rows = len(chunk)
        canvas = Image.new("RGB", (4 * (tw + 8) + 8, rows * (th + 26) + 12), (16, 18, 24))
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
        out_jpg = os.path.join(OUT_DIR, f"shirilla_qa_page{page_idx}.jpg")
        canvas.save(out_jpg, quality=80)
        print(f"[QA SHEET] {out_jpg}", flush=True)

if __name__ == "__main__":
    tok = get_drive_token()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(lambda it: download_drive_file(it, tok), BWC_FILES))
    res = transcribe_all()
    build_contact_sheets(res)
    print("SHIRILLA CLOUD INGEST & AUDIT COMPLETE!", flush=True)
