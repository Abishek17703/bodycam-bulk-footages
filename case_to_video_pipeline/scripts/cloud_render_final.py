import concurrent.futures
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request

import cv2
import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageEnhance, ImageFont
from scipy.ndimage import uniform_filter1d

from cloud_build_sfx import build_all_sfx

WORK_DIR = os.environ.get("WORK_DIR", "/tmp/case_render")
CASE_SLUG = os.environ.get("CASE_SLUG", "mackenzie_shirilla")
REPO_CASE_DIR = os.path.join("case_to_video_pipeline", "cases", CASE_SLUG)
SCRIPT_JSON = os.path.join(REPO_CASE_DIR, "script_10min.json")

RAW_DIR = os.path.join(WORK_DIR, "raw_bwc")
PHOTO_DIR = os.path.join(WORK_DIR, "photos")
MUSIC_DIR = os.path.join(WORK_DIR, "music")
SFX_DIR = os.path.join(WORK_DIR, "sfx")
MODEL_DIR = os.path.join(WORK_DIR, "models")
SEG_DIR = os.path.join(WORK_DIR, "segments")
OUT_DIR = os.path.join(WORK_DIR, "output")
QA_DIR = os.path.join(WORK_DIR, "qa_out")

for d in (RAW_DIR, PHOTO_DIR, MUSIC_DIR, SFX_DIR, MODEL_DIR, SEG_DIR, OUT_DIR, QA_DIR):
    os.makedirs(d, exist_ok=True)

SR = 48000
FPS = 30
VOICE = "am_michael"
SPEED = 0.98

SANS_B = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]

def load_font(paths, size):
    for p in paths:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()

MUSIC_TRACKS = {
    "tension": [
        ("Darkling.mp3", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Darkling.mp3"),
        ("Anxiety.mp3", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Anxiety.mp3"),
    ],
    "investigative": [
        ("Bent_and_Broken.mp3", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Bent%20and%20Broken.mp3"),
        ("Controlled_Chaos.mp3", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Controlled%20Chaos.mp3"),
    ],
    "reflective": [
        ("Darkest_Child.mp3", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Darkest%20Child.mp3"),
        ("Long_Note_Three.mp3", "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Long%20Note%20Three.mp3"),
    ],
}

KOKORO_URLS = {
    "kokoro-v1.0.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
    "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
}

def get_drive_token():
    data = urllib.parse.urlencode({
        "client_id": os.environ["GDRIVE_CLIENT_ID"],
        "client_secret": os.environ["GDRIVE_CLIENT_SECRET"],
        "refresh_token": os.environ["GDRIVE_REFRESH_TOKEN"],
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data)
    return json.loads(urllib.request.urlopen(req, timeout=30).read())["access_token"]

def download_url(url, dst, headers=None):
    if os.path.exists(dst) and os.path.getsize(dst) > 50_000:
        return dst
    hdrs = {"User-Agent": "BodycamDocAutomation/1.0"}
    if headers:
        hdrs.update(headers)
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=300) as r, open(dst + ".part", "wb") as f:
                while True:
                    chunk = r.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
            os.replace(dst + ".part", dst)
            return dst
        except Exception as e:
            print(f"[DL RETRY {attempt+1}] {os.path.basename(dst)}: {e}", flush=True)
            time.sleep(3)
    raise RuntimeError(f"Download failed: {url}")

def download_assets(script_cfg):
    tok = get_drive_token()
    bwc_map = script_cfg["bwc_files"]
    tasks = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for fn, fid in bwc_map.items():
            tasks.append(ex.submit(
                download_url,
                f"https://www.googleapis.com/drive/v3/files/{fid}?alt=media",
                os.path.join(RAW_DIR, fn),
                {"Authorization": f"Bearer {tok}"}
            ))
        for fn, url in KOKORO_URLS.items():
            tasks.append(ex.submit(download_url, url, os.path.join(MODEL_DIR, fn)))
        for mood, items in MUSIC_TRACKS.items():
            for fn, url in items:
                tasks.append(ex.submit(download_url, url, os.path.join(MUSIC_DIR, fn)))
        for pfn, purl in script_cfg.get("case_photos", {}).items():
            tasks.append(ex.submit(
                download_url, purl, os.path.join(PHOTO_DIR, pfn),
                {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36", "Referer": "https://www.bing.com/"}
            ))
        for t in concurrent.futures.as_completed(tasks):
            p = t.result()
            print(f"[ASSET OK] {os.path.basename(p)} ({os.path.getsize(p)/1e6:.1f} MB)", flush=True)

    for mood, items in MUSIC_TRACKS.items():
        for fn, _ in items:
            src = os.path.join(MUSIC_DIR, fn)
            wav = src.replace(".mp3", ".wav")
            if not os.path.exists(wav):
                subprocess.run(
                    ["ffmpeg", "-y", "-i", src, "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", wav],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                )

def probe_dims(path):
    out = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "json", path
    ]).decode())
    s = (out.get("streams") or [{}])[0]
    return int(s.get("width", 1920)), int(s.get("height", 1080))

def split_sentences(text: str):
    parts = re.split(r'(?<=[.!?])\s+', text.strip())
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if len(p.split()) > 26:
            m = re.split(r'(?<=—)\s+|(?<=;)\s+', p)
            if len(m) > 1:
                out.extend([x.strip() for x in m if x.strip()])
                continue
        out.append(p)
    return out

def clean_display_text(text: str) -> str:
    reps = [
        (r"\bnine-one-one\b", "911"),
        (r"\bthree-eighty\b", ".380"),
        (r"\btwenty twenty-one\b", "2021"),
        (r"\btwenty twenty-two\b", "2022"),
        (r"\btwenty twenty-three\b", "2023"),
        (r"\btwenty twenty-four\b", "2024"),
        (r"\btwenty twenty-five\b", "2025"),
        (r"\btwenty twenty-six\b", "2026"),
        (r"\btwenty twenty\b", "2020"),
        (r"\bone million dollars\b", "$1,000,000"),
        (r"\bone-million-dollar\b", "$1,000,000"),
        (r"\bfour thousand four hundred eighty-six\b", "4,486"),
        (r"\bfifty thousand dollars\b", "$50,000"),
        (r"\bJuly thirty-first\b", "July 31"),
        (r"\bforty-eight hours\b", "48 hours"),
        (r"\bfive thirty-five A\.M\.\b", "5:35 AM"),
        (r"\bfive-thirty A\.M\.\b", "5:30 AM"),
        (r"\bInterstate Seventy-One\b", "Interstate 71"),
        (r"\bForty-five minutes\b", "45 minutes"),
        (r"\bseventeen-year-old\b", "17-year-old"),
        (r"\bnineteen-year-old\b", "19-year-old"),
        (r"\btwenty-year-old\b", "20-year-old"),
        (r"\bone hundred percent\b", "100%"),
        (r"\bone hundred miles per hour\b", "100 MPH"),
        (r"\bone-hundred-mile-an-hour\b", "100-MPH"),
        (r"\bninety miles an hour\b", "90 MPH"),
        (r"\bfifteen years to life\b", "15 years to life"),
        (r"\btwelve counts\b", "12 counts"),
    ]
    out = text
    for pat, rep in reps:
        out = re.sub(pat, rep, out, flags=re.IGNORECASE)
    return out

def group_words_into_captions(timed_words, base_offset: float, style: str, max_chars: int = 40, max_words: int = 8):
    if not timed_words:
        return []
    events = []
    cur_words, cur_start, cur_end = [], None, None

    def flush():
        nonlocal cur_words, cur_start, cur_end
        if not cur_words:
            return
        text = " ".join(cur_words).strip()
        if len(text) > max_chars:
            ws = text.split()
            best_i, best_diff = len(ws) // 2, 999
            for i in range(1, len(ws)):
                l1, l2 = " ".join(ws[:i]), " ".join(ws[i:])
                diff = abs(len(l1) - len(l2))
                if diff < best_diff and len(l1) <= max_chars + 4 and len(l2) <= max_chars + 4:
                    best_diff, best_i = diff, i
            text = " ".join(ws[:best_i]) + "\\N" + " ".join(ws[best_i:])
        s0 = base_offset + max(0.0, cur_start - 0.03)
        s1 = base_offset + max(cur_start + 0.28, cur_end + 0.06)
        events.append([s0, s1, style, text])
        cur_words, cur_start, cur_end = [], None, None

    for w, ws, we in timed_words:
        if cur_words:
            gap = ws - cur_end
            proj_len = sum(len(x) + 1 for x in cur_words) + len(w)
            ends_punct = cur_words[-1].endswith((".", "!", "?", "—", ";"))
            if gap > 0.55 or len(cur_words) >= max_words or proj_len > (max_chars * 1.85) or (ends_punct and len(cur_words) >= 3):
                flush()
        if cur_start is None:
            cur_start = ws
        cur_words.append(w)
        cur_end = we
    flush()

    for i in range(len(events) - 1):
        if events[i][1] > events[i + 1][0]:
            events[i][1] = max(events[i][0] + 0.15, events[i + 1][0] - 0.01)
    return [tuple(e) for e in events]

def whisper_bwc_words(model, wav_path: str, prompt: str):
    segs, _ = model.transcribe(
        wav_path,
        language="en",
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 350, "threshold": 0.35},
        beam_size=5,
        condition_on_previous_text=False,
        no_speech_threshold=0.72,
        log_prob_threshold=-1.5,
        compression_ratio_threshold=2.1,
        initial_prompt=prompt,
    )
    words = []
    last_inaudible_end = -10.0
    for seg in segs:
        nsp = float(getattr(seg, "no_speech_prob", 0.0))
        alp = float(getattr(seg, "avg_logprob", 0.0))
        if nsp > 0.72:
            continue
        seg_words = []
        if alp >= -1.25 and seg.words:
            for wd in seg.words:
                txt = wd.word.strip()
                prob = float(getattr(wd, "probability", 1.0))
                if txt and prob >= 0.25:
                    seg_words.append((txt, float(wd.start), float(wd.end)))
        if seg_words:
            words.extend(seg_words)
        elif nsp <= 0.55 and (float(seg.end) - float(seg.start)) >= 1.2 and float(seg.start) - last_inaudible_end >= 4.0:
            words.append(("[inaudible]", float(seg.start), min(float(seg.end), float(seg.start) + 1.8)))
            last_inaudible_end = float(seg.end)
    return words

def format_srt_time(sec: float) -> str:
    ms = int(round(max(0.0, sec) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def format_ass_time(sec: float) -> str:
    cs = int(round(max(0.0, sec) * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

def build_audio_and_timeline(script_cfg):
    from kokoro_onnx import Kokoro
    from faster_whisper import WhisperModel

    os.environ["OMP_NUM_THREADS"] = "4"
    kokoro = Kokoro(
        os.path.join(MODEL_DIR, "kokoro-v1.0.onnx"),
        os.path.join(MODEL_DIR, "voices-v1.0.bin"),
    )
    whisper = WhisperModel("small.en", device="cpu", compute_type="int8", cpu_threads=4)
    w_prompt = script_cfg.get("whisper_prompt", "")

    lead_in = 0.15
    narrator_track = [np.zeros((int(lead_in * SR), 2), dtype=np.float32)]
    bwc_audio_track = [np.zeros((int(lead_in * SR), 2), dtype=np.float32)]
    timeline_beats = []
    all_subs = []
    cur_t = lead_in

    for bi, beat in enumerate(script_cfg["beats"]):
        btype = beat.get("type", "narration")
        pause = float(beat.get("pause", 0.45))
        is_pivot = bool(beat.get("pivot", False))
        if is_pivot and pause < 1.15:
            pause = 1.25

        if btype == "freeze":
            dur = float(beat.get("duration", 1.7))
            n_s = int(round(dur * SR))
            narrator_track.append(np.zeros((n_s, 2), dtype=np.float32))
            bwc_audio_track.append(np.zeros((n_s, 2), dtype=np.float32))
            timeline_beats.append({
                "id": beat["id"],
                "type": "freeze",
                "mood": beat.get("mood", "tension"),
                "sfx_cues": beat.get("sfx_cues", []),
                "pivot": False,
                "bwc_file": beat["bwc_file"],
                "bwc_time": float(beat["bwc_time"]),
                "start": round(cur_t, 4),
                "speech_end": round(cur_t + dur, 4),
                "end": round(cur_t + dur, 4),
                "duration": round(dur, 4),
            })
            cur_t += dur
            print(f"[FREEZE] {beat['id']} | {beat['bwc_file']} @{beat['bwc_time']}s ({dur:.1f}s) -> total={cur_t:.1f}s", flush=True)

        elif btype == "narration":
            sents = split_sentences(beat["text"])
            raw_chunks, sent_spans = [], []
            sr_tts = 24000
            local_t = 0.0
            for si, sent in enumerate(sents):
                samples, sr = kokoro.create(
                    sent,
                    voice=script_cfg.get("voice", VOICE),
                    speed=float(script_cfg.get("speed", SPEED)),
                    lang="en-us",
                )
                sr_tts = sr
                nz = np.where(np.abs(samples) > 0.008)[0]
                if len(nz) > 0:
                    pad = int(0.05 * sr)
                    samples = samples[max(0, nz[0] - pad):min(len(samples), nz[-1] + pad)]
                sdur = len(samples) / sr
                sent_spans.append((local_t, local_t + sdur, sent))
                raw_chunks.append(samples.astype(np.float32))
                local_t += sdur
                if si < len(sents) - 1:
                    gap = 0.18
                    raw_chunks.append(np.zeros(int(gap * sr), dtype=np.float32))
                    local_t += gap
            beat_raw = np.concatenate(raw_chunks)
            raw_wav = os.path.join(WORK_DIR, f"vo_{bi:03d}_raw.wav")
            mst_wav = os.path.join(WORK_DIR, f"vo_{bi:03d}_mst.wav")
            sf.write(raw_wav, beat_raw, sr_tts)
            af = (
                "highpass=f=60,"
                "equalizer=f=105:t=q:w=1.0:g=3.0,"
                "equalizer=f=280:t=q:w=1.4:g=-1.5,"
                "equalizer=f=3400:t=q:w=1.2:g=2.2,"
                "acompressor=threshold=-20dB:ratio=3.0:attack=10:release=120:makeup=2.8,"
                "loudnorm=I=-15:TP=-1.5:LRA=8,"
                f"aresample={SR}"
            )
            subprocess.run(["ffmpeg", "-y", "-i", raw_wav, "-af", af, "-ac", "2", mst_wav],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            v_arr, _ = sf.read(mst_wav, dtype="float32")
            if v_arr.ndim == 1:
                v_arr = np.column_stack([v_arr, v_arr])
            speech_dur = len(v_arr) / SR

            # Mathematically zero-drift sentence-anchored clean display subtitles
            scale_r = speech_dur / max(0.01, local_t)
            vo_timed = []
            for st0, st1, stxt in sent_spans:
                ws = clean_display_text(stxt).split()
                if not ws:
                    continue
                rs0, rs1 = st0 * scale_r, st1 * scale_r
                tot_c = sum(max(1, len(w)) for w in ws)
                t_cur = rs0
                for w in ws:
                    wdur = (rs1 - rs0) * (max(1, len(w)) / tot_c)
                    vo_timed.append((w, t_cur, t_cur + wdur))
                    t_cur += wdur
            all_subs.extend(group_words_into_captions(vo_timed, cur_t, "Narrator", max_chars=42, max_words=9))

            pause_n = int(round(pause * SR))
            seg_total = len(v_arr) + pause_n
            narrator_track.append(v_arr)
            narrator_track.append(np.zeros((pause_n, 2), dtype=np.float32))
            bwc_audio_track.append(np.zeros((seg_total, 2), dtype=np.float32))

            dur_total = seg_total / SR
            timeline_beats.append({
                "id": beat["id"],
                "type": "narration",
                "mood": beat.get("mood", "investigative"),
                "sfx_cues": beat.get("sfx_cues", []),
                "pivot": is_pivot,
                "visuals": beat.get("visuals", []),
                "scene_stamp": beat.get("scene_stamp", ""),
                "start": round(cur_t, 4),
                "speech_end": round(cur_t + speech_dur, 4),
                "end": round(cur_t + dur_total, 4),
                "duration": round(dur_total, 4),
            })
            cur_t += dur_total
            print(f"[VO] {beat['id']} | {speech_dur:.1f}s -> total={cur_t:.1f}s", flush=True)

        elif btype == "bwc_clip":
            src_file = os.path.join(RAW_DIR, beat["bwc_file"])
            ss = float(beat["bwc_start"])
            clip_dur = float(beat["bwc_duration"])
            bwc_wav = os.path.join(WORK_DIR, f"bwc_{bi:03d}.wav")
            af = f"highpass=f=110,lowpass=f=7600,acompressor=threshold=-24dB:ratio=3.2:attack=10:release=130:makeup=3.8,loudnorm=I=-15.5:TP=-1.5:LRA=9,aresample={SR}"
            subprocess.run(
                ["ffmpeg", "-y", "-ss", f"{ss:.3f}", "-t", f"{clip_dur:.3f}", "-i", src_file, "-vn", "-af", af, "-ac", "2", bwc_wav],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
            )
            b_arr, _ = sf.read(bwc_wav, dtype="float32")
            if b_arr.ndim == 1:
                b_arr = np.column_stack([b_arr, b_arr])
            fn = min(int(0.15 * SR), len(b_arr) // 4)
            if fn > 10:
                b_arr[:fn] *= np.linspace(0, 1, fn)[:, None]
                b_arr[-fn:] *= np.linspace(1, 0, fn)[:, None]
            actual_dur = len(b_arr) / SR

            w_words = whisper_bwc_words(whisper, bwc_wav, w_prompt)
            clean_w = [(w, ws, we) for (w, ws, we) in w_words if we <= actual_dur + 0.05]
            spk = beat.get("default_speaker", "DEPUTY")
            style = "BWC_Deputy" if spk == "DEPUTY" else "BWC_Live"
            all_subs.extend(group_words_into_captions(clean_w, cur_t, style, max_chars=40, max_words=8))

            pause_n = int(round(pause * SR))
            seg_total = len(b_arr) + pause_n
            narrator_track.append(np.zeros((seg_total, 2), dtype=np.float32))
            bwc_audio_track.append(b_arr)
            bwc_audio_track.append(np.zeros((pause_n, 2), dtype=np.float32))

            dur_total = seg_total / SR
            timeline_beats.append({
                "id": beat["id"],
                "type": "bwc_clip",
                "mood": beat.get("mood", "tension"),
                "sfx_cues": beat.get("sfx_cues", []),
                "pivot": is_pivot,
                "bwc_file": beat.get("video_override_file", beat["bwc_file"]),
                "bwc_start": float(beat.get("video_override_start", ss)),
                "bwc_duration": actual_dur,
                "scene_stamp": beat.get("scene_stamp", ""),
                "start": round(cur_t, 4),
                "speech_end": round(cur_t + actual_dur, 4),
                "end": round(cur_t + dur_total, 4),
                "duration": round(dur_total, 4),
            })
            cur_t += dur_total
            print(f"[BWC LIVE] {beat['id']} | {actual_dur:.1f}s ({len(clean_w)} high-conf words) -> total={cur_t:.1f}s", flush=True)

    tail_n = int(2.4 * SR)
    narrator_track.append(np.zeros((tail_n, 2), dtype=np.float32))
    bwc_audio_track.append(np.zeros((tail_n, 2), dtype=np.float32))

    narrator = np.concatenate(narrator_track, axis=0)
    bwc_aud = np.concatenate(bwc_audio_track, axis=0)
    n_samples = len(narrator)
    total_dur = n_samples / SR

    srt_path = os.path.join(OUT_DIR, "subtitles.srt")
    ass_path = os.path.join(OUT_DIR, "subtitles.ass")
    with open(srt_path, "w", encoding="utf-8") as fs:
        for i, (s0, s1, _, txt) in enumerate(all_subs, 1):
            fs.write(f"{i}\n{format_srt_time(s0)} --> {format_srt_time(s1)}\n{txt.replace(chr(92)+'N', chr(10))}\n\n")

    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Narrator,DejaVu Sans,48,&H00FFFFFF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,4,2,2,110,110,66,1
Style: BWC_Deputy,DejaVu Sans,48,&H00FFF0B8,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,4,2,2,110,110,66,1
Style: BWC_Live,DejaVu Sans,48,&H005EE8FF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,4,2,2,110,110,66,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(ass_path, "w", encoding="utf-8") as fa:
        fa.write(ass_header)
        for s0, s1, style, txt in all_subs:
            fa.write(f"Dialogue: 0,{format_ass_time(s0)},{format_ass_time(s1)},{style},,0,0,0,,{txt}\n")

    # Orchestral score + sidechain ducking (ultra-subtle 0.045 under live BWC!)
    mood_pools = {}
    for mood, items in MUSIC_TRACKS.items():
        pool = []
        for fn, _ in items:
            wav = os.path.join(MUSIC_DIR, fn.replace(".mp3", ".wav"))
            arr, _ = sf.read(wav, dtype="float32")
            if arr.ndim == 1:
                arr = np.column_stack([arr, arr])
            rms = np.sqrt(np.mean(arr ** 2)) + 1e-6
            pool.append(arr * (0.14 / rms))
        mood_pools[mood] = pool

    music = np.zeros((n_samples, 2), dtype=np.float32)
    xfade = int(2.6 * SR)
    runs = []
    for b in timeline_beats:
        m = b["mood"] if b["mood"] in mood_pools else "investigative"
        if runs and runs[-1]["mood"] == m and (b["end"] - runs[-1]["start"]) < 140.0:
            runs[-1]["end"] = b["end"]
        else:
            runs.append({"mood": m, "start": b["start"], "end": b["end"]})
    if runs:
        runs[0]["start"] = 0.0
        runs[-1]["end"] = total_dur

    rr = {}
    for ri, r in enumerate(runs):
        m = r["mood"]
        idx = rr.get(m, 0) % len(mood_pools[m])
        rr[m] = idx + 1
        track = mood_pools[m][idx]
        i0 = max(0, int(r["start"] * SR) - (xfade // 2 if ri > 0 else 0))
        i1 = min(n_samples, int(r["end"] * SR) + (xfade // 2 if ri < len(runs) - 1 else 0))
        seg_len = i1 - i0
        if seg_len <= 0:
            continue
        reps = int(np.ceil(seg_len / len(track))) + 1
        tiled = np.tile(track, (reps, 1))[:seg_len].copy()
        if ri > 0 and seg_len > xfade:
            tiled[:xfade] *= np.linspace(0, 1, xfade)[:, None]
        if ri < len(runs) - 1 and seg_len > xfade:
            tiled[-xfade:] *= np.linspace(1, 0, xfade)[:, None]
        music[i0:i1] += tiled

    bwc_mask = np.zeros(n_samples, dtype=np.float32)
    for b in timeline_beats:
        if b["type"] == "bwc_clip":
            bwc_mask[max(0, int(b["start"] * SR)):min(n_samples, int(b["speech_end"] * SR))] = 1.0

    vo_env = uniform_filter1d(np.mean(np.abs(narrator), axis=1), size=int(0.25 * SR))
    duck = np.where(bwc_mask > 0.5, 0.045, np.where(vo_env > 0.010, 0.21, 0.46)).astype(np.float32)
    duck = uniform_filter1d(duck, size=int(0.45 * SR))
    music *= duck[:, None]

    fo_n = int(2.4 * SR)
    music[-fo_n:] *= np.linspace(1, 0, fo_n)[:, None]

    sfx_bus = np.zeros((n_samples, 2), dtype=np.float32)
    sfx_count = 0
    def add_sfx(name, sec, gain=0.40):
        nonlocal sfx_count
        p = os.path.join(SFX_DIR, f"{name}.wav")
        if not os.path.exists(p):
            return
        arr, _ = sf.read(p, dtype="float32")
        if arr.ndim == 1:
            arr = np.column_stack([arr, arr])
        i0 = max(0, int(sec * SR))
        i1 = min(n_samples, i0 + len(arr))
        if i1 > i0:
            sfx_bus[i0:i1] += arr[:i1 - i0] * gain
            sfx_count += 1

    for b in timeline_beats:
        for cue in b.get("sfx_cues", []):
            base_t = b["speech_end"] if cue.get("from_end") else b["start"]
            t_pos = max(0.0, min(total_dur - 0.5, base_t + float(cue.get("offset", 0.0))))
            add_sfx(cue["name"], t_pos, float(cue.get("gain", 0.36)))
        if b.get("pivot"):
            add_sfx("epic_braam", max(0.0, b["speech_end"] + 0.12), 0.36)
    add_sfx("outro_swell", max(0.0, total_dur - 2.5), 0.40)

    pre_mix = narrator * 0.96 + bwc_aud * 0.98 + music * 0.92 + sfx_bus
    pre_mix = np.tanh(pre_mix * 0.95) / 0.95
    pre_wav = os.path.join(WORK_DIR, "master_pre.wav")
    final_wav = os.path.join(WORK_DIR, "master_audio.wav")
    sf.write(pre_wav, pre_mix.astype(np.float32), SR)
    subprocess.run(
        ["ffmpeg", "-y", "-i", pre_wav, "-af", "loudnorm=I=-14:TP=-1.2:LRA=9", "-ar", str(SR), "-ac", "2", final_wav],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )
    live_s = sum(b["duration"] for b in timeline_beats if b["type"] == "bwc_clip")
    print(f"[AUDIO MASTER] {total_dur/60:.2f}m ({total_dur:.1f}s) | Live BWC={live_s/total_dur*100:.0f}% | SFX={sfx_count} | Total Synced Subs={len(all_subs)}", flush=True)
    return {"total_duration": total_dur, "beats": timeline_beats}, final_wav, ass_path, srt_path

def fit_frame_to_1080p(rgb):
    """Preserve portrait/4:3 BWC cleanly over a blurred darkened backdrop; full-bleed for landscape."""
    h, w = rgb.shape[:2]
    if w >= h * 1.25:
        sc = max(1920 / w, 1080 / h)
        nw, nh = int(round(w * sc)), int(round(h * sc))
        rs = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_CUBIC)
        x0, y0 = (nw - 1920) // 2, (nh - 1080) // 2
        return rs[y0:y0 + 1080, x0:x0 + 1920].copy()
    # Portrait / 4:3 BWC: soft dark blurred backdrop + full sharp centered frame (zero cropped heads!)
    bg = cv2.resize(rgb, (1920, 1080), interpolation=cv2.INTER_AREA)
    bg = cv2.GaussianBlur(bg, (0, 0), 28)
    bg = (bg.astype(np.float32) * 0.42).astype(np.uint8)
    sc = 1080.0 / h
    fw = min(1920, int(round(w * sc)))
    fg = cv2.resize(rgb, (fw, 1080), interpolation=cv2.INTER_CUBIC)
    x0 = (1920 - fw) // 2
    bg[:, x0:x0 + fw] = fg
    return bg

def render_freeze_segment(src, time_sec, n_frames, out_p):
    cap = cv2.VideoCapture(src)
    cap.set(cv2.CAP_PROP_POS_MSEC, time_sec * 1000.0)
    ok, bgr = cap.read()
    cap.release()
    if not ok:
        bgr = np.zeros((1080, 1920, 3), dtype=np.uint8)
    base = fit_frame_to_1080p(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    pil = ImageEnhance.Color(ImageEnhance.Contrast(Image.fromarray(base)).enhance(1.14)).enhance(0.75)
    base = np.asarray(pil, dtype=np.uint8)

    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", "1920x1080", "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-",
        "-an", "-frames:v", str(n_frames), "-video_track_timescale", "30000",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p",
        out_p
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cx, cy = 960.0, 540.0
    for fi in range(n_frames):
        p = fi / max(1, n_frames - 1)
        zoom = 1.0 + 0.065 * p
        M = np.array([[zoom, 0, cx * (1 - zoom)], [0, zoom, cy * (1 - zoom)]], dtype=np.float32)
        fr = cv2.warpAffine(base, M, (1920, 1080), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        if fi < 3:
            alpha = 0.55 * (1.0 - fi / 3.0)
            fr = np.clip(fr.astype(np.float32) * (1 - alpha) + 255.0 * alpha, 0, 255).astype(np.uint8)
        proc.stdin.write(fr.tobytes())
    proc.stdin.close()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"Freeze segment failed: {out_p}")
    return out_p

def render_photo_segment(src_img, n_frames, out_p, label="", fade_in=False, fade_out=False, pan_dir=1, crop_bottom=0.0):
    """Smooth zero-jitter documentary Ken Burns zoom over real case photography (no AI slides)."""
    pil_raw = Image.open(src_img).convert("RGB")
    if crop_bottom > 0.0:
        w0, h0 = pil_raw.size
        pil_raw = pil_raw.crop((0, 0, w0, int(h0 * (1.0 - crop_bottom))))
    base = fit_frame_to_1080p(np.asarray(pil_raw, dtype=np.uint8))
    # Subtle documentary contrast/vignette grade
    yy, xx = np.ogrid[:1080, :1920]
    vig = np.clip(1.0 - 0.34 * (((xx - 960) / 1150.0) ** 2 + ((yy - 540) / 720.0) ** 2), 0.55, 1.0)
    base_f = np.clip(base.astype(np.float32) * vig[:, :, None], 0, 255).astype(np.uint8)

    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", "1920x1080", "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-",
        "-an", "-frames:v", str(n_frames), "-video_track_timescale", "30000",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p",
        out_p
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cx, cy = 960.0, 540.0
    f_lbl = load_font(SANS_B, 28)
    fade_n = 10
    for fi in range(n_frames):
        p = fi / max(1, n_frames - 1)
        zoom = 1.01 + 0.065 * p
        shift_x = pan_dir * (18.0 * (p - 0.5))
        M = np.array([[zoom, 0, cx * (1 - zoom) + shift_x], [0, zoom, cy * (1 - zoom)]], dtype=np.float32)
        fr = cv2.warpAffine(base_f, M, (1920, 1080), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        if label and fi >= 6:
            pil_fr = Image.fromarray(fr)
            dr = ImageDraw.Draw(pil_fr)
            for ox, oy in [(-2, 0), (2, 0), (0, -2), (0, 2)]:
                dr.text((58 + ox, 52 + oy), label, font=f_lbl, fill=(0, 0, 0))
            dr.text((58, 52), label, font=f_lbl, fill=(248, 248, 248))
            fr = np.asarray(pil_fr, dtype=np.uint8)
        if fade_in and fi < fade_n:
            fr = (fr.astype(np.float32) * ((fi + 1) / fade_n)).astype(np.uint8)
        if fade_out and fi >= n_frames - fade_n:
            fr = (fr.astype(np.float32) * ((n_frames - fi) / fade_n)).astype(np.uint8)
        proc.stdin.write(fr.tobytes())
    proc.stdin.close()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"Photo segment failed: {out_p}")
    return out_p

def render_segment_job(job):
    idx, kind, src, ss, n_frames, out_p, scene_stamp, fade_in, fade_out, is_portrait, crop_bottom = job
    if kind == "freeze":
        return idx, render_freeze_segment(src, ss, n_frames, out_p)
    if kind == "photo":
        return idx, render_photo_segment(src, n_frames, out_p, label=scene_stamp, fade_in=fade_in, fade_out=fade_out, pan_dir=(1 if idx % 2 == 0 else -1), crop_bottom=crop_bottom)

    dur_s = n_frames / FPS
    post = ["eq=contrast=1.05:saturation=0.98"]
    if scene_stamp:
        safe = scene_stamp.replace(":", "\\:").replace("'", "")
        post.append(
            f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:text='{safe}':"
            "x=56:y=52:fontsize=24:fontcolor=white@0.92:shadowcolor=black@0.85:shadowx=2:shadowy=2:"
            "enable='between(t,0.25,3.75)'"
        )
    post.append("setpts=PTS-STARTPTS")
    if fade_in:
        post.append("fade=t=in:st=0:d=0.35")
    if fade_out:
        post.append(f"fade=t=out:st={max(0.0, dur_s - 0.38):.3f}:d=0.35")
    post_str = ",".join(post)

    if is_portrait:
        # Clean centered 4:3/portrait BWC over soft darkened blurred backdrop (preserves faces & interview table!)
        fc = (
            f"[0:v]fps={FPS},split=2[bg][fg];"
            "[bg]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,gblur=sigma=24,eq=brightness=-0.22:saturation=0.7[b];"
            "[fg]scale=-2:1080[f];"
            f"[b][f]overlay=(W-w)/2:(H-h)/2,{post_str}[vout]"
        )
        cmd = [
            "ffmpeg", "-y", "-ss", f"{ss:.3f}", "-i", src,
            "-an", "-filter_complex", fc, "-map", "[vout]",
            "-frames:v", str(n_frames), "-video_track_timescale", "30000",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p",
            out_p
        ]
    else:
        vf = f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,fps={FPS},{post_str}"
        cmd = [
            "ffmpeg", "-y", "-ss", f"{ss:.3f}", "-i", src,
            "-an", "-vf", vf,
            "-frames:v", str(n_frames), "-video_track_timescale", "30000",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p",
            out_p
        ]

    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise RuntimeError(f"Seg {idx} failed ({src}): {r.stderr.decode()[-250:]}")
    return idx, out_p

def assemble_video(script_cfg, timeline, master_wav, ass_path):
    total_dur = timeline["total_duration"]
    total_frames = int(round(total_dur * FPS))
    beats = timeline["beats"]

    # Cache portrait vs landscape check for every source file
    portrait_map = {}
    for fn in script_cfg["bwc_files"]:
        w, h = probe_dims(os.path.join(RAW_DIR, fn))
        portrait_map[fn] = (w < h * 1.25)

    cuts = []
    cur_f = 0
    def add_cut(kind, fname, ss, n_f, stamp="", fi=False, fo=False, cb=0.0):
        nonlocal cur_f
        if n_f <= 0:
            return
        base_dir = PHOTO_DIR if kind == "photo" else RAW_DIR
        cuts.append((kind, os.path.join(base_dir, fname), ss, n_f, stamp, fi, fo, portrait_map.get(fname, False), cb))
        cur_f += n_f

    first_f = int(round(beats[0]["start"] * FPS))
    if first_f > 0:
        iv = script_cfg["intro_visual"]
        add_cut(iv.get("kind", "bwc"), iv["file"], float(iv.get("start", 0.0)), first_f, "", fi=True, fo=False)

    prev_pivot = False
    for b in beats:
        target_end_f = int(round(b["end"] * FPS))
        rem_f = target_end_f - cur_f
        if rem_f <= 0:
            continue
        is_pivot = bool(b.get("pivot", False))

        if b["type"] == "freeze":
            add_cut("freeze", b["bwc_file"], float(b["bwc_time"]), rem_f, "", fi=False, fo=False)
        elif b["type"] == "bwc_clip":
            add_cut("bwc", b["bwc_file"], float(b["bwc_start"]), rem_f, b.get("scene_stamp", ""), fi=prev_pivot, fo=is_pivot)
        else:
            vis_list = list(b.get("visuals", []))
            n_v = len(vis_list)
            base_f = rem_f // n_v
            for vi, v in enumerate(vis_list):
                nf = (rem_f - base_f * (n_v - 1)) if vi == n_v - 1 else base_f
                vkind = v.get("kind", "bwc")
                stmp = v.get("label", b.get("scene_stamp", "") if vi == 0 else "")
                add_cut(vkind, v["file"], float(v.get("start", 0.0)), nf, stmp,
                        fi=(prev_pivot and vi == 0), fo=(is_pivot and vi == n_v - 1), cb=float(v.get("crop_bottom", 0.0)))
        prev_pivot = is_pivot

    if cur_f < total_frames:
        ov = script_cfg.get("outro_visual", script_cfg["intro_visual"])
        add_cut(ov.get("kind", "bwc"), ov["file"], float(ov.get("start", 0.0)), total_frames - cur_f, "", fi=False, fo=True)

    print(f"[ASSEMBLY] Rendering {len(cuts)} frame-exact 1080p30 segments ({cur_f} frames = {cur_f/FPS:.2f}s)...", flush=True)
    # Strict Zero-Repetition Audit: verify no photo file is reused and no BWC clip overlaps a previously used window!
    used_photos = set()
    used_bwc_ranges = {}
    for idx, (kind, src, ss, nf, stmp, fi, fo, is_p, cb) in enumerate(cuts):
        if idx == 0 or idx == len(cuts) - 1:
            continue  # ignore 0.15s lead-in and 2.4s outro fade continuation
        if kind == "photo":
            fn = os.path.basename(src)
            if fn in used_photos:
                raise RuntimeError(f"REPEATED PHOTO DETECTED at cut #{idx}: {fn}")
            used_photos.add(fn)
        elif kind == "bwc":
            fn = os.path.basename(src)
            t0, t1 = ss, ss + nf / FPS
            for (a, b) in used_bwc_ranges.get(fn, []):
                if min(t1, b) - max(t0, a) > 1.5:
                    raise RuntimeError(f"REPEATED BWC WINDOW DETECTED at cut #{idx}: {fn} [{t0:.1f}-{t1:.1f}] overlaps [{a:.1f}-{b:.1f}]")
            used_bwc_ranges.setdefault(fn, []).append((t0, t1))
    print(f"[ANTI-REPEAT PASS] Verified {len(cuts)} cuts — 0 repeated photos, 0 overlapping BWC windows!", flush=True)
    jobs = [(idx, kind, src, ss, nf, os.path.join(SEG_DIR, f"seg_{idx:04d}.mp4"), stmp, fi, fo, is_p, cb)
            for idx, (kind, src, ss, nf, stmp, fi, fo, is_p, cb) in enumerate(cuts)]

    seg_paths = [None] * len(jobs)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for idx, p in ex.map(render_segment_job, jobs):
            seg_paths[idx] = p
            if (idx + 1) % 12 == 0 or idx == len(jobs) - 1:
                print(f"  rendered {idx+1}/{len(jobs)} segments", flush=True)

    concat_txt = os.path.join(WORK_DIR, "concat.txt")
    with open(concat_txt, "w", encoding="utf-8") as fc:
        for p in seg_paths:
            fc.write(f"file '{p}'\n")

    nosubs_mp4 = os.path.join(WORK_DIR, "video_nosubs.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", nosubs_mp4],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )

    final_mp4 = os.path.join(OUT_DIR, script_cfg["output_filename"])
    ass_esc = ass_path.replace("\\", "/").replace(":", "\\:")
    subprocess.run([
        "ffmpeg", "-y", "-i", nosubs_mp4, "-i", master_wav,
        "-vf", f"subtitles='{ass_esc}'",
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p",
        "-video_track_timescale", "30000",
        "-c:a", "aac", "-b:a", "192k", "-ar", str(SR),
        "-movflags", "+faststart", "-shortest",
        final_mp4
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    print(f"[FINAL VIDEO OK] {final_mp4} ({os.path.getsize(final_mp4)/1e6:.1f} MB)", flush=True)
    return final_mp4

def _load_thumb_panel(panel_cfg):
    """Load either a case photo or a raw BWC frame as RGB PIL Image."""
    if panel_cfg.get("kind") == "bwc":
        cap = cv2.VideoCapture(os.path.join(RAW_DIR, panel_cfg["file"]))
        cap.set(cv2.CAP_PROP_POS_MSEC, float(panel_cfg.get("time_sec", 0.0)) * 1000.0)
        ok, bgr = cap.read()
        cap.release()
        if not ok:
            bgr = np.zeros((720, 1280, 3), dtype=np.uint8)
        im = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    else:
        im = Image.open(os.path.join(PHOTO_DIR, panel_cfg["file"])).convert("RGB")
    cb = float(panel_cfg.get("crop_bottom", 0.0))
    if cb > 0.0:
        w0, h0 = im.size
        im = im.crop((0, 0, w0, int(h0 * (1.0 - cb))))
    return im

def generate_dramatic_thumbnail(script_cfg):
    tsrc = script_cfg["thumbnail_source"]
    def cover_crop(im, tw, th, focus_x=0.5, focus_y=0.45):
        w, h = im.size
        sc = max(tw / w, th / h)
        rs = im.resize((int(round(w * sc)), int(round(h * sc))), Image.Resampling.LANCZOS)
        x0 = int(max(0, min(rs.width - tw, (rs.width - tw) * focus_x)))
        y0 = int(max(0, min(rs.height - th, (rs.height - th) * focus_y)))
        return rs.crop((x0, y0, x0 + tw, y0 + th))

    if tsrc.get("mode") in ("split_photo", "split_hybrid"):
        if tsrc["mode"] == "split_hybrid":
            lp = _load_thumb_panel(tsrc["left"])
            rp = _load_thumb_panel(tsrc["right"])
            lfx, lfy = float(tsrc["left"].get("focus_x", 0.5)), float(tsrc["left"].get("focus_y", 0.45))
            rfx, rfy = float(tsrc["right"].get("focus_x", 0.5)), float(tsrc["right"].get("focus_y", 0.45))
        else:
            lp = Image.open(os.path.join(PHOTO_DIR, tsrc["left_photo"])).convert("RGB")
            lw, lh = lp.size
            lp = lp.crop((0, 0, lw, int(lh * 0.90)))
            rp = Image.open(os.path.join(PHOTO_DIR, tsrc["right_photo"])).convert("RGB")
            lfx, lfy, rfx, rfy = 0.55, 0.5, 0.25, 0.5

        left_half = np.asarray(cover_crop(lp, 740, 720, lfx, lfy), dtype=np.float32)
        right_half = np.asarray(cover_crop(rp, 740, 720, rfx, rfy), dtype=np.float32)
        canvas = np.zeros((720, 1280, 3), dtype=np.float32)
        canvas[:, :640] = left_half[:, :640]
        canvas[:, 640:] = right_half[:, 100:]
        blend_w = 110
        x_start = 640 - blend_w // 2
        alpha = np.linspace(0.0, 1.0, blend_w)[None, :, None]
        canvas[:, x_start:x_start + blend_w] = (
            left_half[:, x_start:x_start + blend_w] * (1.0 - alpha)
            + right_half[:, 100 - blend_w // 2:100 + blend_w // 2] * alpha
        )
        crop = cv2.cvtColor(np.clip(canvas, 0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    else:
        src_p = os.path.join(RAW_DIR, tsrc["file"])
        cap = cv2.VideoCapture(src_p)
        cap.set(cv2.CAP_PROP_POS_MSEC, float(tsrc["time_sec"]) * 1000.0)
        ok, bgr = cap.read()
        cap.release()
        if not ok:
            bgr = np.zeros((720, 1280, 3), dtype=np.uint8)
        crop = cv2.resize(bgr, (1280, 720), interpolation=cv2.INTER_CUBIC)

    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.4, tileGridSize=(8, 8)).apply(l)
    rgb = cv2.cvtColor(cv2.merge([l, a, b]), cv2.COLOR_LAB2RGB).astype(np.float32)

    yy, xx = np.ogrid[:720, :1280]
    vig = np.clip(1.0 - 0.52 * (((xx - 640) / 760.0) ** 2 + ((yy - 360) / 480.0) ** 2), 0.36, 1.0)
    rgb *= vig[:, :, None]
    red_glow = np.exp(-((xx - 80) ** 2 / (2 * 280.0 ** 2) + (yy - 220) ** 2 / (2 * 260.0 ** 2)))
    blue_glow = np.exp(-((xx - 1200) ** 2 / (2 * 280.0 ** 2) + (yy - 500) ** 2 / (2 * 260.0 ** 2)))
    rgb[:, :, 0] += red_glow * 48.0
    rgb[:, :, 2] += blue_glow * 62.0

    pil = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))
    pil = ImageEnhance.Contrast(pil).enhance(1.22)
    pil = ImageEnhance.Color(pil).enhance(1.18)
    pil = ImageEnhance.Sharpness(pil).enhance(1.42)

    img = pil.convert("RGBA")
    ov = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov, "RGBA")

    # Glowing bright red circle around the brick building crash zone
    hx, hy = tsrc["target_xy"]
    for rad, alpha, width in [(86, 65, 14), (76, 140, 9), (66, 255, 6)]:
        d.ellipse([hx - rad, hy - rad, hx + rad, hy + rad], outline=(255, 32, 32, alpha), width=width)
    d.ellipse([hx - 62, hy - 62, hx + 62, hy + 62], outline=(255, 225, 225, 180), width=2)

    # Bold dramatic curved bright red arrow pointing straight at the circle
    p0 = np.array(tsrc["arrow_start_xy"], dtype=float)
    p1 = np.array(tsrc["arrow_ctrl_xy"], dtype=float)
    vec_to_t = np.array([hx, hy], dtype=float) - p1
    p2 = np.array([hx, hy], dtype=float) - (vec_to_t / (np.linalg.norm(vec_to_t) + 1e-6)) * 90.0
    pts = [tuple((1 - t) ** 2 * p0 + 2 * (1 - t) * t * p1 + t ** 2 * p2) for t in np.linspace(0.0, 1.0, 32)]
    for i in range(len(pts) - 1):
        d.line([pts[i], pts[i + 1]], fill=(0, 0, 0, 235), width=24)
    for i in range(len(pts) - 1):
        d.line([pts[i], pts[i + 1]], fill=(255, 36, 36, 255), width=15)
    v = p2 - np.array(pts[-3])
    v = v / (np.linalg.norm(v) + 1e-6)
    tip = p2 + v * 28.0
    perp = np.array([-v[1], v[0]])
    base_pt = tip - v * 48.0
    d.polygon([tuple(tip + v * 5), tuple(base_pt + perp * 34 - v * 4), tuple(base_pt - perp * 34 - v * 4)], fill=(0, 0, 0, 240))
    d.polygon([tuple(tip), tuple(base_pt + perp * 25), tuple(base_pt - perp * 25)], fill=(255, 36, 36, 255))

    # Optional crisp 2-3 word punch tag at arrow tail
    if tsrc.get("callout_text"):
        f_tag = load_font(SANS_B, 42)
        tx, ty = tsrc["callout_xy"]
        txt = tsrc["callout_text"]
        for ox, oy in [(-4, 0), (4, 0), (0, -4), (0, 4), (-3, -3), (3, 3), (-3, 3), (3, -3)]:
            d.text((tx + ox, ty + oy), txt, font=f_tag, fill=(0, 0, 0, 245))
        d.text((tx, ty), txt, font=f_tag, fill=(255, 228, 72, 255))

    # Clean white viewfinder corner brackets + REC + battery + cam icon
    m, bl, bw = 40, 58, 5
    col_w = (248, 248, 248, 235)
    d.line([(m, m), (m + bl, m)], fill=col_w, width=bw)
    d.line([(m, m), (m, m + bl)], fill=col_w, width=bw)
    d.line([(1280 - m - bl, m), (1280 - m, m)], fill=col_w, width=bw)
    d.line([(1280 - m, m), (1280 - m, m + bl)], fill=col_w, width=bw)
    d.line([(m, 720 - m), (m + bl, 720 - m)], fill=col_w, width=bw)
    d.line([(m, 720 - m - bl), (m, 720 - m)], fill=col_w, width=bw)
    d.line([(1280 - m - bl, 720 - m), (1280 - m, 720 - m)], fill=col_w, width=bw)
    d.line([(1280 - m, 720 - m - bl), (1280 - m, 720 - m)], fill=col_w, width=bw)

    d.ellipse([m + 24, m + 22, m + 46, m + 44], fill=(245, 32, 32, 255))
    d.text((m + 56, m + 18), "REC", font=load_font(SANS_B, 26), fill=(250, 250, 250, 245))

    bx, by = 1280 - m - 78, m + 22
    d.rectangle([bx, by, bx + 54, by + 26], outline=col_w, width=3)
    d.rectangle([bx + 54, by + 7, bx + 60, by + 19], fill=col_w)
    d.rectangle([bx + 5, by + 5, bx + 44, by + 21], fill=col_w)

    cx, cy = 1280 - m - 72, 720 - m - 46
    d.rounded_rectangle([cx, cy, cx + 40, cy + 28], radius=4, outline=col_w, width=3)
    d.polygon([(cx + 42, cy + 14), (cx + 56, cy + 4), (cx + 56, cy + 24)], outline=col_w, fill=None)

    final_thumb = Image.alpha_composite(img, ov).convert("RGB")
    out_name = tsrc.get("output_name", "YouTube_Thumbnail.png")
    thumb_path = os.path.join(OUT_DIR, out_name)
    final_thumb.save(thumb_path)
    final_thumb.save(os.path.join(QA_DIR, out_name))
    print(f"[DRAMATIC THUMB OK] {thumb_path}", flush=True)
    return thumb_path

def run_final_qa(final_mp4):
    pts_out = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "frame=best_effort_timestamp_time",
        "-read_intervals", "0%+20", "-of", "csv=p=0", final_mp4
    ]).decode().strip().splitlines()
    pts = []
    for x in pts_out:
        tok = x.split(",")[0].strip()
        if tok:
            try:
                pts.append(float(tok))
            except ValueError:
                pass
    dts = np.diff(pts) * 1000.0 if len(pts) > 2 else np.array([0.0])

    vol_proc = subprocess.run(
        ["ffmpeg", "-i", final_mp4, "-af", "volumedetect", "-f", "null", "-"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    ).stderr.decode(errors="ignore")
    mean_db = re.search(r"mean_volume:\s*([-\d.]+)", vol_proc)
    max_db = re.search(r"max_volume:\s*([-\d.]+)", vol_proc)

    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration,size:stream=width,height,r_frame_rate",
        "-of", "json", final_mp4
    ]).decode())

    cap = cv2.VideoCapture(final_mp4)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    tw, th = 400, 225
    canvas = Image.new("RGB", (4 * (tw + 8) + 8, 4 * (th + 24) + 34), (16, 18, 24))
    draw = ImageDraw.Draw(canvas)
    dur_s = float(probe["format"]["duration"])
    draw.text((10, 6), f"{CASE_SLUG.upper()} QA | {dur_s/60:.2f}m | PTS std={np.std(dts):.4f}ms", fill=(255, 225, 95))
    for i, frac in enumerate(np.linspace(0.02, 0.97, 16)):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total_f * frac))
        ok, frame = cap.read()
        r, c = divmod(i, 4)
        x, y = 8 + c * (tw + 8), 32 + r * (th + 24)
        if ok:
            rgb = cv2.cvtColor(cv2.resize(frame, (tw, th)), cv2.COLOR_BGR2RGB)
            canvas.paste(Image.fromarray(rgb), (x, y + 18))
        sec = int(dur_s * frac)
        draw.text((x + 4, y + 2), f"#{i+1:02d} {sec//60:02d}:{sec%60:02d}", fill=(220, 235, 255))
    cap.release()
    qa_img = os.path.join(QA_DIR, "final_qa_16frames.jpg")
    canvas.save(qa_img, quality=85)

    report = {
        "case_slug": CASE_SLUG,
        "duration_sec": round(dur_s, 2),
        "duration_min": round(dur_s / 60.0, 2),
        "size_mb": round(int(probe["format"]["size"]) / 1e6, 2),
        "pts_dt_min_ms": round(float(np.min(dts)), 3),
        "pts_dt_max_ms": round(float(np.max(dts)), 3),
        "pts_dt_std_ms": round(float(np.std(dts)), 4),
        "mean_volume_db": float(mean_db.group(1)) if mean_db else None,
        "max_volume_db": float(max_db.group(1)) if max_db else None,
    }
    with open(os.path.join(QA_DIR, "qa_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"[QA REPORT] {json.dumps(report)}", flush=True)
    return report, qa_img

def upload_to_drive(files_to_upload, folder_name, qa_dir=None):
    out_qa_dir = qa_dir or QA_DIR
    tok = get_drive_token()
    root_id = "1jchXKZ3sNlCuK1MlEEPsQmPdynFN-X1Z"

    def get_or_create(parent_id, name):
        esc = name.replace("'", "\\'")
        q = urllib.parse.quote(f"'{parent_id}' in parents and name='{esc}' and mimeType='application/vnd.google-apps.folder' and trashed=false")
        ex = json.loads(urllib.request.urlopen(urllib.request.Request(
            f"https://www.googleapis.com/drive/v3/files?q={q}&fields=files(id,name)",
            headers={"Authorization": f"Bearer {tok}"}
        )).read()).get("files", [])
        if ex:
            return ex[0]["id"]
        fid = json.loads(urllib.request.urlopen(urllib.request.Request(
            "https://www.googleapis.com/drive/v3/files?fields=id",
            data=json.dumps({"name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]}).encode(),
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
            method="POST"
        )).read())["id"]
        try:
            urllib.request.urlopen(urllib.request.Request(
                f"https://www.googleapis.com/drive/v3/files/{fid}/permissions",
                data=json.dumps({"role": "reader", "type": "anyone"}).encode(),
                headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                method="POST"
            ))
        except Exception:
            pass
        return fid

    samples_id = get_or_create(root_id, "AI Sample Videos")
    case_folder_id = get_or_create(samples_id, folder_name)

    uploaded = {}
    for local_path, mime in files_to_upload:
        fname = os.path.basename(local_path)
        size = os.path.getsize(local_path)
        init_req = urllib.request.Request(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name,webViewLink",
            data=json.dumps({"name": fname, "parents": [case_folder_id]}).encode(),
            headers={
                "Authorization": f"Bearer {tok}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": mime,
                "X-Upload-Content-Length": str(size),
            },
            method="POST"
        )
        with urllib.request.urlopen(init_req, timeout=60) as resp:
            upload_url = resp.headers["Location"]

        chunk_size = 16 * 1024 * 1024
        offset = 0
        file_meta = None
        with open(local_path, "rb") as f:
            while offset < size:
                chunk = f.read(chunk_size)
                end = offset + len(chunk) - 1
                req = urllib.request.Request(
                    upload_url, data=chunk,
                    headers={"Content-Length": str(len(chunk)), "Content-Range": f"bytes {offset}-{end}/{size}"},
                    method="PUT"
                )
                try:
                    with urllib.request.urlopen(req, timeout=300) as r:
                        file_meta = json.loads(r.read().decode())
                except urllib.error.HTTPError as e:
                    if e.code != 308:
                        raise
                offset += len(chunk)
        uploaded[fname] = file_meta
        print(f"[DRIVE UP OK] {fname} -> https://drive.google.com/file/d/{file_meta.get('id')}/view", flush=True)

    result = {
        "drive_folder_id": case_folder_id,
        "drive_folder_url": f"https://drive.google.com/drive/folders/{case_folder_id}",
        "files": uploaded,
    }
    with open(os.path.join(out_qa_dir, "drive_delivery.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    return result

if __name__ == "__main__":
    script_cfg = json.load(open(SCRIPT_JSON, "r", encoding="utf-8"))
    download_assets(script_cfg)
    build_all_sfx(SFX_DIR)
    timeline, master_wav, ass_path, srt_path = build_audio_and_timeline(script_cfg)
    final_mp4 = assemble_video(script_cfg, timeline, master_wav, ass_path)
    thumb_path = generate_dramatic_thumbnail(script_cfg)
    qa_report, qa_img = run_final_qa(final_mp4)
    upload_to_drive([
        (final_mp4, "video/mp4"),
        (thumb_path, "image/png"),
    ], script_cfg["drive_folder_name"])
    print("MACKENZIE SHIRILLA CLOUD RENDER & DRIVE DELIVERY COMPLETE!", flush=True)
