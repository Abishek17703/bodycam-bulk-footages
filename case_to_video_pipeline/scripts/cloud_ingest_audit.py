import concurrent.futures
import json
import os
import subprocess
import time
import urllib.parse
import urllib.request

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

WORK_DIR = os.environ.get("WORK_DIR", "/tmp/case_ingest")
RAW_DIR = os.path.join(WORK_DIR, "raw_bwc")
BROLL_DIR = os.path.join(WORK_DIR, "broll_cc")
OUT_DIR = os.path.join(WORK_DIR, "audit_out")
for d in (RAW_DIR, BROLL_DIR, OUT_DIR):
    os.makedirs(d, exist_ok=True)

BWC_FILES = [
    ("bwc_2106_clip12.mp4", "1qFWz0O30Wl5D7th4yC9cJtzwdxuSLJBX"),
    ("bwc_2111_X60A16257.mp4", "10JC6wJtlVuBqcftHwDZwCGBdhVPobx-C"),
    ("bwc_2218_X60A1781B.mp4", "1Hger6kRZ9bBtTsMcPhxJkt6kvjH17_hs"),
    ("fleet_2104_dual.mp4", "1mkZkaJT5cEMJZFUTxv0JXF3AFxvBm048"),
    ("bwc_0040_X60A47562.mp4", "15JeZAnlENIxhUTwHKPGDvWTsTIh7y11g"),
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
        "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate",
        "-of", "json", path
    ]
    out = json.loads(subprocess.check_output(cmd).decode())
    dur = float(out.get("format", {}).get("duration", 0))
    v = next((s for s in out.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in out.get("streams", []) if s.get("codec_type") == "audio"), None)
    return {"duration": round(dur, 2), "width": v.get("width", 0), "height": v.get("height", 0), "has_audio": a is not None}

def transcribe_bwc():
    from faster_whisper import WhisperModel
    model = WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=4)
    results = {}
    for fname, _ in BWC_FILES:
        path = os.path.join(RAW_DIR, fname)
        if not os.path.exists(path):
            continue
        meta = probe_video(path)
        print(f"[PROBE] {fname}: {meta}", flush=True)
        # Extract 16kHz mono wav (cap at 18 min per file for speed)
        wav = os.path.join(WORK_DIR, fname + ".wav")
        max_sec = min(meta["duration"], 1080)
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
        print(f"[TRANSCRIPT] {fname}: {len(segs_out)} segments", flush=True)
    with open(os.path.join(OUT_DIR, "transcripts_summary.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    return results

def build_bwc_contact_sheets(results):
    tw, th = 320, 180
    cols = 4
    for fname, info in results.items():
        path = os.path.join(RAW_DIR, fname)
        dur = info["meta"]["duration"]
        if dur < 5:
            continue
        # Sample 16 evenly spaced frames across the clip (cap at first 20 min)
        n_samples = 16
        max_t = min(dur - 2, 1200)
        times = np.linspace(3, max(4, max_t), n_samples)
        rows = int(np.ceil(n_samples / cols))
        canvas = Image.new("RGB", (cols * (tw + 8) + 8, rows * (th + 26) + 34), (16, 18, 24))
        draw = ImageDraw.Draw(canvas)
        draw.text((10, 6), f"{fname} ({dur/60:.1f}m, {info['meta']['width']}x{info['meta']['height']})", fill=(255, 220, 90))
        cap = cv2.VideoCapture(path)
        for idx, t in enumerate(times):
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, frame = cap.read()
            r, c = divmod(idx, cols)
            x = 8 + c * (tw + 8)
            y = 32 + r * (th + 26)
            if ok:
                rgb = cv2.cvtColor(cv2.resize(frame, (tw, th)), cv2.COLOR_BGR2RGB)
                canvas.paste(Image.fromarray(rgb), (x, y + 18))
            mm, ss = divmod(int(t), 60)
            draw.text((x + 4, y + 2), f"#{idx} {mm:02d}:{ss:02d} ({int(t)}s)", fill=(220, 235, 255))
        cap.release()
        out_jpg = os.path.join(OUT_DIR, f"qa_{fname.replace('.mp4', '')}.jpg")
        canvas.save(out_jpg, quality=80)
        print(f"[QA SHEET] {out_jpg}", flush=True)

def search_archive_videos(query, limit=6):
    q = urllib.parse.quote(f"({query}) AND mediatype:(movies) AND format:(MPEG4 OR h.264)")
    url = f"https://archive.org/advancedsearch.php?q={q}&fl[]=identifier,title,licenseurl&rows={limit}&output=json"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BodycamDocAutomation/1.0"})
        data = json.loads(urllib.request.urlopen(req, timeout=20).read().decode())
        return data.get("response", {}).get("docs", [])
    except Exception:
        return []

def search_wikimedia_videos(query, limit=6):
    q = urllib.parse.quote(f"{query} filetype:video")
    url = f"https://commons.wikimedia.org/w/api.php?action=query&list=search&srsearch={q}&srnamespace=6&srlimit={limit}&format=json"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BodycamDocAutomation/1.0 (https://github.com/Abishek17703)"})
        data = json.loads(urllib.request.urlopen(req, timeout=20).read().decode())
        out = []
        for it in data.get("query", {}).get("search", []):
            title = it["title"]
            u2 = f"https://commons.wikimedia.org/w/api.php?action=query&titles={urllib.parse.quote(title)}&prop=imageinfo&iiprop=url|size|mime&format=json"
            r2 = json.loads(urllib.request.urlopen(urllib.request.Request(u2, headers={"User-Agent": "BodycamDocAutomation/1.0"}), timeout=20).read().decode())
            for p in r2.get("query", {}).get("pages", {}).values():
                ii = (p.get("imageinfo") or [{}])[0]
                if ii.get("url") and ("video" in ii.get("mime", "")):
                    out.append({"title": title, "url": ii["url"], "mime": ii.get("mime", "")})
        return out
    except Exception:
        return []

def test_broll_and_music_sources():
    # Test YouTube CC via yt-dlp AND Wikimedia/Archive.org/Incompetech availability from GitHub runner
    import yt_dlp
    status = {"yt_cc_ok": False, "broll": {}, "music": []}
    # Quick test if YouTube works on this runner
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True}) as ydl:
            res = ydl.extract_info("https://www.youtube.com/results?search_query=police+car+lights+night+footage&sp=EgIwAQ%253D%253D", download=False)
            entries = res.get("entries", []) if res else []
            if entries:
                vid = entries[0]["id"]
                with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl2:
                    info = ydl2.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
                    if info and info.get("formats"):
                        status["yt_cc_ok"] = True
    except Exception as e:
        status["yt_cc_err"] = str(e)[:120]

    # Test Incompetech (Kevin MacLeod CC-BY 4.0) serious dark documentary tracks (direct MP3, 100% CC-BY, never blocked!)
    incompetech_tracks = [
        ("tension_1", "Darkling", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Darkling.mp3"),
        ("tension_2", "Anxiety", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Anxiety.mp3"),
        ("investigative_1", "Bent and Broken", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Bent%20and%20Broken.mp3"),
        ("investigative_2", "Controlled Chaos", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Controlled%20Chaos.mp3"),
        ("reflective_1", "Darkest Child", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Darkest%20Child.mp3"),
        ("reflective_2", "Long Note Three", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Long%20Note%20Three.mp3"),
    ]
    for key, name, url in incompetech_tracks:
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                status["music"].append({"key": key, "name": name, "url": url, "status": r.status, "bytes": int(r.headers.get("Content-Length", 0))})
        except Exception as e:
            status["music"].append({"key": key, "name": name, "url": url, "err": str(e)[:60]})

    # Test Wikimedia Commons HD landscape B-roll candidates
    wiki_queries = {
        "florida_suburb": "Florida neighborhood street aerial",
        "police_lights": "police car lights patrol",
        "courthouse": "courthouse florida building",
        "community_rally": "protest march community crowd",
    }
    for k, q in wiki_queries.items():
        status["broll"][k] = search_wikimedia_videos(q, limit=4)

    with open(os.path.join(OUT_DIR, "cloud_sources_check.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, indent=2)
    print(f"[SOURCES] yt_cc_ok={status['yt_cc_ok']} | music_ok={sum(1 for m in status['music'] if m.get('status')==200)}", flush=True)

if __name__ == "__main__":
    tok = get_drive_token()
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        list(ex.map(lambda it: download_drive_file(it, tok), BWC_FILES))
    res = transcribe_bwc()
    build_bwc_contact_sheets(res)
    test_broll_and_music_sources()
    print("CLOUD INGEST & AUDIT COMPLETE", flush=True)
