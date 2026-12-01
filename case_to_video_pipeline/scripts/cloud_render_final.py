import collections
import concurrent.futures
import json
import math
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request

import cv2
import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import uniform_filter1d

from cloud_build_sfx import build_all_sfx
from cloud_render_graphics import build_all_graphics, font as load_font, SANS_B, MONO_B

WORK_DIR = os.environ.get("WORK_DIR", "/tmp/case_render")
CASE_SLUG = os.environ.get("CASE_SLUG", "susan_lorincz_ajike_owens")
REPO_CASE_DIR = os.path.join("case_to_video_pipeline", "cases", CASE_SLUG)
SCRIPT_JSON = os.path.join(REPO_CASE_DIR, "script_10min.json")

RAW_DIR = os.path.join(WORK_DIR, "raw_bwc")
BROLL_DIR = os.path.join(WORK_DIR, "broll")
MG_DIR = os.path.join(WORK_DIR, "motion_graphics")
MUSIC_DIR = os.path.join(WORK_DIR, "music")
SFX_DIR = os.path.join(WORK_DIR, "sfx")
MODEL_DIR = os.path.join(WORK_DIR, "models")
SEG_DIR = os.path.join(WORK_DIR, "segments")
OUT_DIR = os.path.join(WORK_DIR, "output")
QA_DIR = os.path.join(WORK_DIR, "qa_out")

for d in (RAW_DIR, BROLL_DIR, MG_DIR, MUSIC_DIR, SFX_DIR, MODEL_DIR, SEG_DIR, OUT_DIR, QA_DIR):
    os.makedirs(d, exist_ok=True)

SR = 48000
FPS = 30
VOICE = "am_michael"
SPEED = 0.98

BWC_FILES = {
    "bwc_2106_clip12.mp4": "1qFWz0O30Wl5D7th4yC9cJtzwdxuSLJBX",
    "bwc_2111_X60A16257.mp4": "10JC6wJtlVuBqcftHwDZwCGBdhVPobx-C",
    "bwc_2218_X60A1781B.mp4": "1Hger6kRZ9bBtTsMcPhxJkt6kvjH17_hs",
    "fleet_2104_dual.mp4": "1mkZkaJT5cEMJZFUTxv0JXF3AFxvBm048",
    "bwc_0040_X60A47562.mp4": "15JeZAnlENIxhUTwHKPGDvWTsTIh7y11g",
}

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
    needed_bwc = sorted(set(script_cfg.get("required_bwc_files", list(BWC_FILES.keys()))))
    tasks = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for fn in needed_bwc:
            fid = BWC_FILES[fn]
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
        for bitem in script_cfg.get("broll_urls", []):
            tasks.append(ex.submit(download_url, bitem["url"], os.path.join(BROLL_DIR, bitem["filename"])))
        for t in concurrent.futures.as_completed(tasks):
            p = t.result()
            print(f"[ASSET OK] {os.path.basename(p)} ({os.path.getsize(p)/1e6:.1f} MB)", flush=True)

    # Convert MP3 music to 48kHz stereo WAV
    for mood, items in MUSIC_TRACKS.items():
        for fn, _ in items:
            src = os.path.join(MUSIC_DIR, fn)
            wav = src.replace(".mp3", ".wav")
            if not os.path.exists(wav):
                subprocess.run(
                    ["ffmpeg", "-y", "-i", src, "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", wav],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                )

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

def wrap_caption(text: str, max_chars: int = 44):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > max_chars:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    if len(lines) <= 2:
        return ["\\N".join(lines)]
    # Split into chunks of max 2 lines
    chunks = []
    for i in range(0, len(lines), 2):
        chunks.append("\\N".join(lines[i:i+2]))
    return chunks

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
    os.environ["OMP_NUM_THREADS"] = "4"
    kokoro = Kokoro(
        os.path.join(MODEL_DIR, "kokoro-v1.0.onnx"),
        os.path.join(MODEL_DIR, "voices-v1.0.bin"),
    )

    # First synthesize all narration beats at 24kHz, master each cleanly to 48kHz broadcast voice,
    # and extract live raw BWC audio clips at 48kHz stereo!
    lead_in = 1.0  # 1.0s cinematic opening lead-in
    narrator_track = [np.zeros((int(lead_in * SR), 2), dtype=np.float32)]
    bwc_audio_track = [np.zeros((int(lead_in * SR), 2), dtype=np.float32)]
    timeline_beats = []
    sub_events = []  # (start, end, style, text)
    cur_t = lead_in

    for bi, beat in enumerate(script_cfg["beats"]):
        btype = beat.get("type", "narration")
        pause = float(beat.get("pause", 0.50))
        is_pivot = bool(beat.get("pivot", False))
        if is_pivot and pause < 1.35:
            pause = 1.50

        if btype == "narration":
            sents = split_sentences(beat["text"])
            raw_chunks = []
            sent_meta = []
            local_t = 0.0
            sr_tts = 24000
            for si, sent in enumerate(sents):
                samples, sr = kokoro.create(sent, voice=VOICE, speed=SPEED, lang="en-us")
                sr_tts = sr
                nz = np.where(np.abs(samples) > 0.008)[0]
                if len(nz) > 0:
                    pad = int(0.05 * sr)
                    samples = samples[max(0, nz[0] - pad):min(len(samples), nz[-1] + pad)]
                dur = len(samples) / sr
                sent_meta.append((local_t, dur, sent))
                raw_chunks.append(samples.astype(np.float32))
                local_t += dur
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
            scale_r = speech_dur / max(0.01, local_t)

            for lt, ldur, stxt in sent_meta:
                s0 = cur_t + lt * scale_r
                s1 = cur_t + (lt + ldur) * scale_r
                chunks = wrap_caption(stxt, 44)
                cdur = (s1 - s0) / max(1, len(chunks))
                for ci, ctxt in enumerate(chunks):
                    sub_events.append((s0 + ci * cdur, s0 + (ci + 1) * cdur, "Narrator", ctxt))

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
                "sfx": beat.get("sfx"),
                "pivot": is_pivot,
                "visuals": beat.get("visuals", []),
                "motion_graphic": beat.get("motion_graphic"),
                "start": round(cur_t, 4),
                "speech_end": round(cur_t + speech_dur, 4),
                "end": round(cur_t + dur_total, 4),
                "duration": round(dur_total, 4),
            })
            cur_t += dur_total
            print(f"[VO] {beat['id']} | {speech_dur:.1f}s + {pause:.2f}s pause -> total={cur_t:.1f}s", flush=True)

        elif btype == "bwc_clip":
            src_file = os.path.join(RAW_DIR, beat["bwc_file"])
            ss = float(beat["bwc_start"])
            clip_dur = float(beat["bwc_duration"])
            bwc_wav = os.path.join(WORK_DIR, f"bwc_{bi:03d}.wav")
            # Extract & clean live bodycam audio (voice clarity, leveled cleanly to -16 LUFS)
            af = f"highpass=f=110,lowpass=f=7500,acompressor=threshold=-24dB:ratio=3.2:attack=12:release=140:makeup=3.5,loudnorm=I=-16:TP=-1.5:LRA=9,aresample={SR}"
            subprocess.run(
                ["ffmpeg", "-y", "-ss", f"{ss:.3f}", "-t", f"{clip_dur:.3f}", "-i", src_file, "-vn", "-af", af, "-ac", "2", bwc_wav],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
            )
            b_arr, _ = sf.read(bwc_wav, dtype="float32")
            if b_arr.ndim == 1:
                b_arr = np.column_stack([b_arr, b_arr])
            # Gentle 0.18s fade in/out on live BWC audio
            fn = min(int(0.18 * SR), len(b_arr) // 4)
            if fn > 10:
                b_arr[:fn] *= np.linspace(0, 1, fn)[:, None]
                b_arr[-fn:] *= np.linspace(1, 0, fn)[:, None]
            actual_dur = len(b_arr) / SR
            pause_n = int(round(pause * SR))
            seg_total = len(b_arr) + pause_n

            narrator_track.append(np.zeros((seg_total, 2), dtype=np.float32))
            bwc_audio_track.append(b_arr)
            bwc_audio_track.append(np.zeros((pause_n, 2), dtype=np.float32))

            # Add live dialogue captions for BWC clip
            for cap in beat.get("captions", []):
                c0 = cur_t + float(cap["offset"])
                c1 = min(cur_t + actual_dur, cur_t + float(cap["end"]))
                spk = cap.get("speaker", "DEPUTY")
                style = "BWC_Deputy" if spk == "DEPUTY" else ("BWC_Suspect" if spk == "SUSPECT" else "BWC_Witness")
                prefix = f"[{spk}] " if spk else ""
                chunks = wrap_caption(prefix + cap["text"], 44)
                cdur = max(0.3, (c1 - c0) / max(1, len(chunks)))
                for ci, ctxt in enumerate(chunks):
                    sub_events.append((c0 + ci * cdur, c0 + (ci + 1) * cdur, style, ctxt))

            dur_total = seg_total / SR
            timeline_beats.append({
                "id": beat["id"],
                "type": "bwc_clip",
                "mood": beat.get("mood", "tension"),
                "sfx": beat.get("sfx"),
                "pivot": is_pivot,
                "bwc_file": beat["bwc_file"],
                "bwc_start": ss,
                "bwc_duration": actual_dur,
                "hud_label": beat.get("hud_label", "MARION COUNTY SO // AXON BODY 3"),
                "start": round(cur_t, 4),
                "speech_end": round(cur_t + actual_dur, 4),
                "end": round(cur_t + dur_total, 4),
                "duration": round(dur_total, 4),
            })
            cur_t += dur_total
            print(f"[BWC LIVE] {beat['id']} | {beat['bwc_file']} @{ss:.1f}s ({actual_dur:.1f}s) -> total={cur_t:.1f}s", flush=True)

    # Outro tail 2.5s
    tail_n = int(2.5 * SR)
    narrator_track.append(np.zeros((tail_n, 2), dtype=np.float32))
    bwc_audio_track.append(np.zeros((tail_n, 2), dtype=np.float32))

    narrator = np.concatenate(narrator_track, axis=0)
    bwc_aud = np.concatenate(bwc_audio_track, axis=0)
    n_samples = len(narrator)
    total_dur = n_samples / SR

    # Export SRT & Solid-Black ASS subtitles
    srt_path = os.path.join(OUT_DIR, "subtitles.srt")
    ass_path = os.path.join(OUT_DIR, "subtitles.ass")
    with open(srt_path, "w", encoding="utf-8") as fs:
        for i, (s0, s1, _, txt) in enumerate(sub_events, 1):
            fs.write(f"{i}\n{format_srt_time(s0)} --> {format_srt_time(s1)}\n{txt.replace(chr(92)+'N', chr(10))}\n\n")

    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Narrator,DejaVu Sans,44,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,3,13,0,2,90,90,62,1
Style: BWC_Deputy,DejaVu Sans,44,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,3,13,0,2,90,90,62,1
Style: BWC_Witness,DejaVu Sans,44,&H0066E8FF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,3,13,0,2,90,90,62,1
Style: BWC_Suspect,DejaVu Sans,44,&H0078D4FF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,3,13,0,2,90,90,62,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(ass_path, "w", encoding="utf-8") as fa:
        fa.write(ass_header)
        for s0, s1, style, txt in sub_events:
            fa.write(f"Dialogue: 0,{format_ass_time(s0)},{format_ass_time(s1)},{style},,0,0,0,,{txt}\n")

    # Mix Epic Orchestral Score + Studio SFX + Narrator + Live BWC Audio with Sidechain Ducking
    mood_pools = {}
    for mood, items in MUSIC_TRACKS.items():
        pool = []
        for fn, _ in items:
            wav = os.path.join(MUSIC_DIR, fn.replace(".mp3", ".wav"))
            arr, _ = sf.read(wav, dtype="float32")
            if arr.ndim == 1:
                arr = np.column_stack([arr, arr])
            # Normalize each music track RMS gently
            rms = np.sqrt(np.mean(arr ** 2)) + 1e-6
            arr = arr * (0.14 / rms)
            pool.append(arr)
        mood_pools[mood] = pool

    music = np.zeros((n_samples, 2), dtype=np.float32)
    xfade = int(2.6 * SR)
    runs = []
    for b in timeline_beats:
        m = b["mood"] if b["mood"] in mood_pools else "investigative"
        if runs and runs[-1]["mood"] == m and (b["end"] - runs[-1]["start"]) < 130.0:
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

    # Envelope-following sidechain ducking:
    # - Under live BWC dialogue -> 0.08 (keeps real police audio crisp & intelligible)
    # - Under narrator VO -> 0.20 (rich cinematic documentary presence)
    # - During pauses/pivots -> 0.48 (dramatic orchestral swell)
    vo_env = uniform_filter1d(np.mean(np.abs(narrator), axis=1), size=int(0.25 * SR))
    bwc_env = uniform_filter1d(np.mean(np.abs(bwc_aud), axis=1), size=int(0.25 * SR))
    duck = np.where(bwc_env > 0.006, 0.08, np.where(vo_env > 0.010, 0.21, 0.48)).astype(np.float32)
    duck = uniform_filter1d(duck, size=int(0.42 * SR))
    music *= duck[:, None]

    # Fade in & out
    fi_n, fo_n = int(1.0 * SR), int(2.5 * SR)
    music[:fi_n] *= np.linspace(0, 1, fi_n)[:, None]
    music[-fo_n:] *= np.linspace(1, 0, fo_n)[:, None]

    # Layer SFX at opening, pivots, motion graphics, and beat accents
    sfx_bus = np.zeros((n_samples, 2), dtype=np.float32)
    def add_sfx(name, sec, gain=0.42):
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

    add_sfx("epic_braam", 0.05, 0.45)
    for b in timeline_beats:
        if b.get("sfx"):
            add_sfx(b["sfx"], max(0.0, b["start"] - 0.08), 0.36)
        if b.get("motion_graphic"):
            mg_name = b["motion_graphic"]
            if "editorial" in mg_name:
                add_sfx("paper_flip", b["start"], 0.32)
                add_sfx("camera_shutter", b["start"] + 0.12, 0.28)
            else:
                add_sfx("boom_impact", b["start"], 0.35)
                add_sfx("whoosh_fast", max(0.0, b["start"] - 0.15), 0.28)
        if b.get("pivot"):
            add_sfx("epic_braam", max(0.0, b["speech_end"] + 0.10), 0.38)
    add_sfx("outro_swell", max(0.0, total_dur - 2.6), 0.40)

    pre_mix = narrator * 0.96 + bwc_aud * 0.96 + music * 0.92 + sfx_bus
    # Soft-clip limiter
    pre_mix = np.tanh(pre_mix * 0.95) / 0.95
    pre_wav = os.path.join(WORK_DIR, "master_pre.wav")
    final_wav = os.path.join(WORK_DIR, "master_audio.wav")
    sf.write(pre_wav, pre_mix.astype(np.float32), SR)
    subprocess.run(
        ["ffmpeg", "-y", "-i", pre_wav, "-af", "loudnorm=I=-14:TP=-1.2:LRA=9", "-ar", str(SR), "-ac", "2", final_wav],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )
    print(f"[AUDIO MASTER OK] {total_dur/60:.2f} min ({total_dur:.1f}s) -> {final_wav}", flush=True)
    return {"total_duration": total_dur, "beats": timeline_beats}, final_wav, ass_path, srt_path

def render_segment_job(job):
    idx, src, ss, n_frames, out_p, mode, hud_label, fade_in, fade_out = job
    dur_s = n_frames / FPS
    if mode == "mg":
        vf_parts = [f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,fps={FPS},setpts=PTS-STARTPTS"]
    elif mode == "bwc":
        # Authentic raw bodycam framing + crisp scale + subtle top-left tactical HUD badge
        safe_lbl = hud_label.replace(":", "\\:").replace("'", "")
        vf_parts = [
            f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,fps={FPS}",
            "eq=contrast=1.05:saturation=0.95",
            "drawbox=x=44:y=38:w=560:h=46:color=black@0.72:t=fill",
            "drawbox=x=44:y=38:w=6:h=46:color=0xE53935@1.0:t=fill",
            f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf:text='{safe_lbl}':x=64:y=51:fontsize=20:fontcolor=white",
            "setpts=PTS-STARTPTS"
        ]
    else:
        # Cinematic documentary film grade on B-roll
        vf_parts = [
            f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,fps={FPS}",
            "eq=contrast=1.08:saturation=0.86:brightness=-0.02",
            "colorbalance=rs=-0.025:gs=-0.008:bs=0.035:rh=0.025:gh=0.008:bh=-0.018",
            "vignette=PI/5.2",
            "setpts=PTS-STARTPTS"
        ]
    if fade_in:
        vf_parts.append("fade=t=in:st=0:d=0.40")
    if fade_out:
        st_out = max(0.0, dur_s - 0.42)
        vf_parts.append(f"fade=t=out:st={st_out:.3f}:d=0.40")

    vf = ",".join(vf_parts)
    # Use -stream_loop -1 if MG or B-roll could be slightly shorter than n_frames
    in_args = ["-stream_loop", "-1", "-ss", f"{ss:.3f}", "-i", src] if mode != "bwc" else ["-ss", f"{ss:.3f}", "-i", src]
    cmd = [
        "ffmpeg", "-y", *in_args,
        "-an", "-vf", vf,
        "-frames:v", str(n_frames),
        "-video_track_timescale", "30000",
        "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p",
        out_p
    ]
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise RuntimeError(f"Seg {idx} failed ({src}): {r.stderr.decode()[-200:]}")
    return idx, out_p

def assemble_video(script_cfg, timeline, master_wav, ass_path):
    total_dur = timeline["total_duration"]
    total_frames = int(round(total_dur * FPS))
    beats = timeline["beats"]

    # Build exact frame-aligned cut schedule covering frame 0 -> total_frames
    cuts = []  # (src, ss, n_frames, mode, hud_label, fade_in, fade_out)
    cur_f = 0

    def add_cut(src, ss, n_f, mode, hud="", fi=False, fo=False):
        nonlocal cur_f
        if n_f <= 0:
            return
        cuts.append((src, ss, n_f, mode, hud, fi, fo))
        cur_f += n_f

    # Opening 1.0s lead-in using first visual (fade in from black)
    intro_src = os.path.join(RAW_DIR, script_cfg["intro_visual"]["file"])
    intro_ss = float(script_cfg["intro_visual"]["start"])
    first_beat_f = int(round(beats[0]["start"] * FPS))
    add_cut(intro_src, intro_ss, first_beat_f, "bwc", "MARION COUNTY SO // JUNE 2, 2023", fi=True, fo=False)

    prev_pivot = False
    for bi, b in enumerate(beats):
        target_end_f = int(round(b["end"] * FPS))
        rem_f = target_end_f - cur_f
        if rem_f <= 0:
            continue
        is_pivot = bool(b.get("pivot", False))

        if b["type"] == "bwc_clip":
            src = os.path.join(RAW_DIR, b["bwc_file"])
            add_cut(src, float(b["bwc_start"]), rem_f, "bwc", b.get("hud_label", "LIVE BODYCAM // MARION COUNTY SO"), fi=prev_pivot, fo=is_pivot)
        else:
            # Narration beat: optional bespoke animated motion graphic first (4.5-5.0s), then crisp 3.5-4.5s cuts across curated visuals
            vis_list = list(b.get("visuals", []))
            if b.get("motion_graphic"):
                mg_p = os.path.join(MG_DIR, b["motion_graphic"])
                mg_f = min(rem_f, int(4.5 * FPS))
                add_cut(mg_p, 0.0, mg_f, "mg", "", fi=prev_pivot, fo=(is_pivot and mg_f == rem_f))
                rem_f -= mg_f
                prev_pivot = False

            if rem_f > 0 and vis_list:
                # Split remaining beat frames evenly across curated visual cuts (~3.5-5.0s per cut)
                n_v = len(vis_list)
                base_f = rem_f // n_v
                for vi, v in enumerate(vis_list):
                    nf = (rem_f - base_f * (n_v - 1)) if vi == n_v - 1 else base_f
                    vmode = v.get("mode", "bwc")
                    if vmode == "bwc":
                        src = os.path.join(RAW_DIR, v["file"])
                        hud = v.get("hud", "MARION COUNTY SO // AXON BWC")
                    else:
                        src = os.path.join(BROLL_DIR, v["file"])
                        hud = ""
                    add_cut(src, float(v.get("start", 0.0)), nf, vmode, hud,
                            fi=(prev_pivot and vi == 0), fo=(is_pivot and vi == n_v - 1))
            elif rem_f > 0:
                add_cut(intro_src, intro_ss + 10.0, rem_f, "bwc", "MARION COUNTY SO // ARCHIVE", fi=prev_pivot, fo=is_pivot)

        prev_pivot = is_pivot

    # Fill any trailing outro frames cleanly with fade to black
    if cur_f < total_frames:
        outro_v = script_cfg.get("outro_visual", script_cfg["intro_visual"])
        src = os.path.join(RAW_DIR if outro_v.get("mode", "bwc") == "bwc" else BROLL_DIR, outro_v["file"])
        add_cut(src, float(outro_v.get("start", 0.0)), total_frames - cur_f, outro_v.get("mode", "bwc"), "OCALA, FLORIDA // CASE CLOSED", fi=False, fo=True)

    print(f"[ASSEMBLY] Rendering {len(cuts)} frame-exact 1080p30 segments ({cur_f} frames = {cur_f/FPS:.2f}s)...", flush=True)
    jobs = []
    for idx, (src, ss, nf, mode, hud, fi, fo) in enumerate(cuts):
        out_p = os.path.join(SEG_DIR, f"seg_{idx:04d}.mp4")
        jobs.append((idx, src, ss, nf, out_p, mode, hud, fi, fo))

    seg_paths = [None] * len(jobs)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for idx, p in ex.map(render_segment_job, jobs):
            seg_paths[idx] = p
            if (idx + 1) % 20 == 0 or idx == len(jobs) - 1:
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

def generate_thumbnail(final_mp4, script_cfg):
    # Grab a high-contrast bodycam frame and craft a sharp 1280x720 true-crime documentary thumbnail
    cap = cv2.VideoCapture(final_mp4)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * 0.14))
    ok, frame = cap.read()
    cap.release()
    if ok:
        bg = Image.fromarray(cv2.cvtColor(cv2.resize(frame, (1280, 720)), cv2.COLOR_BGR2RGB)).convert("RGBA")
    else:
        bg = Image.new("RGBA", (1280, 720), (18, 22, 30, 255))
    # Dark dramatic left-side gradient vignette
    ov = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov, "RGBA")
    for x in range(1280):
        a = int(215 * max(0.15, 1.0 - (x / 1080.0)))
        d.line([(x, 0), (x, 720)], fill=(10, 12, 18, a))
    comp = Image.alpha_composite(bg, ov).convert("RGB")
    dr = ImageDraw.Draw(comp)
    dr.rectangle([48, 52, 430, 102], fill=(215, 35, 35))
    dr.text((66, 62), "RAW BODYCAM CASE FILE", font=load_font(MONO_B, 24), fill=(255, 255, 255))
    dr.text((48, 160), "SHOT THROUGH", font=load_font(SANS_B, 86), fill=(255, 255, 255))
    dr.text((48, 258), "A LOCKED DOOR", font=load_font(SANS_B, 86), fill=(255, 215, 65))
    dr.text((48, 390), "THE OCALA 'STAND YOUR GROUND' CASE", font=load_font(SANS_B, 34), fill=(225, 232, 242))
    dr.rectangle([48, 585, 495, 655], fill=(18, 20, 26), outline=(235, 65, 65), width=3)
    dr.text((70, 603), "25 YEARS IN PRISON", font=load_font(SANS_B, 34), fill=(255, 95, 85))
    thumb_path = os.path.join(OUT_DIR, "YouTube_Thumbnail.png")
    comp.save(thumb_path)
    comp.save(os.path.join(QA_DIR, "YouTube_Thumbnail.png"))
    print(f"[THUMB OK] {thumb_path}", flush=True)
    return thumb_path

def run_final_qa(final_mp4):
    # 1. Check PTS uniformity & loudness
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

    # 2. 16-frame full-timeline visual QA sheet
    cap = cv2.VideoCapture(final_mp4)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    tw, th = 400, 225
    canvas = Image.new("RGB", (4 * (tw + 8) + 8, 4 * (th + 24) + 34), (16, 18, 24))
    draw = ImageDraw.Draw(canvas)
    dur_s = float(probe["format"]["duration"])
    draw.text((10, 6), f"FINAL MASTER QA | {dur_s/60:.2f}m ({dur_s:.1f}s) | PTS dt std={np.std(dts):.3f}ms", fill=(255, 225, 95))
    for i, frac in enumerate(np.linspace(0.02, 0.97, 16)):
        fidx = int(total_f * frac)
        cap.set(cv2.CAP_PROP_POS_FRAMES, fidx)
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

def upload_to_drive(files_to_upload, folder_name):
    tok = get_drive_token()
    root_id = "1jchXKZ3sNlCuK1MlEEPsQmPdynFN-X1Z"  # BODYCAM AUTOMATION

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
        # Resumable upload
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
                    headers={
                        "Content-Length": str(len(chunk)),
                        "Content-Range": f"bytes {offset}-{end}/{size}",
                    },
                    method="PUT"
                )
                try:
                    with urllib.request.urlopen(req, timeout=300) as r:
                        file_meta = json.loads(r.read().decode())
                except urllib.error.HTTPError as e:
                    if e.code == 308:
                        pass
                    else:
                        raise
                offset += len(chunk)
        uploaded[fname] = file_meta
        print(f"[DRIVE UP OK] {fname} -> id={file_meta.get('id')}", flush=True)

    result = {
        "drive_folder_id": case_folder_id,
        "drive_folder_url": f"https://drive.google.com/drive/folders/{case_folder_id}",
        "files": uploaded,
    }
    with open(os.path.join(QA_DIR, "drive_delivery.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(f"[DELIVERY FOLDER] {result['drive_folder_url']}", flush=True)
    return result

if __name__ == "__main__":
    script_cfg = json.load(open(SCRIPT_JSON, "r", encoding="utf-8"))
    download_assets(script_cfg)
    build_all_sfx(SFX_DIR)
    build_all_graphics(MG_DIR)
    timeline, master_wav, ass_path, srt_path = build_audio_and_timeline(script_cfg)
    final_mp4 = assemble_video(script_cfg, timeline, master_wav, ass_path)
    thumb_path = generate_thumbnail(final_mp4, script_cfg)
    qa_report, qa_img = run_final_qa(final_mp4)
    upload_to_drive([
        (final_mp4, "video/mp4"),
        (srt_path, "text/plain"),
        (thumb_path, "image/png"),
        (qa_img, "image/jpeg"),
    ], script_cfg["drive_folder_name"])
    print("END-TO-END CLOUD RENDER & DRIVE DELIVERY COMPLETE!", flush=True)
