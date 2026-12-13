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
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import uniform_filter1d

from cloud_build_sfx import build_all_sfx
from cloud_render_final import (
    KOKORO_URLS,
    MUSIC_TRACKS,
    clean_display_text,
    download_url,
    format_ass_time,
    format_srt_time,
    get_drive_token,
    group_words_into_captions,
    load_font,
    split_sentences,
    upload_to_drive,
    whisper_bwc_words,
)

WORK_DIR = os.environ.get("WORK_DIR", "/tmp/short_render")
CASE_SLUG = os.environ.get("CASE_SLUG", "s1_autumn_bardisa")
REPO_CASE_DIR = os.path.join("case_to_video_pipeline", "cases", CASE_SLUG)
SCRIPT_JSON = os.path.join(REPO_CASE_DIR, "script_short.json")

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
W_OUT, H_OUT = 1080, 1920
SANS_B = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def download_short_assets(script_cfg):
    tok = get_drive_token()
    tasks = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for fn, fid in script_cfg["bwc_files"].items():
            tasks.append(ex.submit(
                download_url,
                f"https://www.googleapis.com/drive/v3/files/{fid}?alt=media",
                os.path.join(RAW_DIR, fn),
                {"Authorization": f"Bearer {tok}"},
            ))
        for fn, url in KOKORO_URLS.items():
            tasks.append(ex.submit(download_url, url, os.path.join(MODEL_DIR, fn)))
        mood = script_cfg.get("music_mood", "tension")
        for fn, url in MUSIC_TRACKS.get(mood, MUSIC_TRACKS["tension"])[:1]:
            tasks.append(ex.submit(download_url, url, os.path.join(MUSIC_DIR, fn)))
        for pfn, purl in script_cfg.get("case_photos", {}).items():
            tasks.append(ex.submit(
                download_url, purl, os.path.join(PHOTO_DIR, pfn),
                {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36", "Referer": "https://www.bing.com/"},
            ))
        for t in concurrent.futures.as_completed(tasks):
            p = t.result()
            print(f"[ASSET OK] {os.path.basename(p)} ({os.path.getsize(p)/1e6:.1f} MB)", flush=True)

    mood = script_cfg.get("music_mood", "tension")
    fn, _ = MUSIC_TRACKS.get(mood, MUSIC_TRACKS["tension"])[0]
    src = os.path.join(MUSIC_DIR, fn)
    wav = src.replace(".mp3", ".wav")
    if not os.path.exists(wav):
        subprocess.run(["ffmpeg", "-y", "-i", src, "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", wav],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return wav


def make_banner_png(banner_lines, out_path):
    """Create crisp @MidwestSafety / @CodeBlueCam top pinned headline bar PNG (1080x1920 transparent overlay)."""
    ov = Image.new("RGBA", (W_OUT, H_OUT), (0, 0, 0, 0))
    if not banner_lines:
        ov.save(out_path)
        return out_path
    d = ImageDraw.Draw(ov, "RGBA")
    font = load_font(SANS_B, 46)
    line_heights = []
    max_w = 0
    for ln in banner_lines:
        bbox = d.textbbox((0, 0), ln, font=font)
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        max_w = max(max_w, w)
        line_heights.append(h)
    pad_x, pad_y, gap = 34, 24, 14
    box_w = min(W_OUT - 72, max_w + pad_x * 2)
    box_h = sum(line_heights) + gap * (len(banner_lines) - 1) + pad_y * 2
    x0 = (W_OUT - box_w) // 2
    y0 = 165
    d.rounded_rectangle([x0, y0, x0 + box_w, y0 + box_h], radius=18, fill=(10, 12, 18, 215), outline=(255, 215, 65, 220), width=3)
    cy = y0 + pad_y
    for i, ln in enumerate(banner_lines):
        bbox = d.textbbox((0, 0), ln, font=font)
        tw = bbox[2] - bbox[0]
        tx = (W_OUT - tw) // 2
        col = (255, 230, 82, 255) if i == 0 else (255, 255, 255, 255)
        for ox, oy in [(-2, 0), (2, 0), (0, -2), (0, 2)]:
            d.text((tx + ox, cy + oy), ln, font=font, fill=(0, 0, 0, 240))
        d.text((tx, cy), ln, font=font, fill=col)
        cy += line_heights[i] + gap
    ov.save(out_path)
    return out_path


def build_short_audio(script_cfg, music_wav):
    from kokoro_onnx import Kokoro
    from faster_whisper import WhisperModel

    os.environ["OMP_NUM_THREADS"] = "4"
    kokoro = Kokoro(
        os.path.join(MODEL_DIR, "kokoro-v1.0.onnx"),
        os.path.join(MODEL_DIR, "voices-v1.0.bin"),
    )
    whisper = WhisperModel("small.en", device="cpu", compute_type="int8", cpu_threads=4)
    voice = script_cfg.get("voice", "am_adam")
    speed = float(script_cfg.get("speed", 1.04))
    w_prompt = script_cfg.get("whisper_prompt", "")

    lead_in = 0.08
    narrator_track = [np.zeros((int(lead_in * SR), 2), dtype=np.float32)]
    bwc_audio_track = [np.zeros((int(lead_in * SR), 2), dtype=np.float32)]
    timeline_beats = []
    all_subs = []
    cur_t = lead_in

    for bi, beat in enumerate(script_cfg["beats"]):
        btype = beat.get("type", "narration")
        pause = float(beat.get("pause", 0.22))

        if btype == "narration":
            sents = split_sentences(beat["text"])
            raw_chunks, sent_spans = [], []
            sr_tts = 24000
            local_t = 0.0
            for si, sent in enumerate(sents):
                samples, sr = kokoro.create(sent, voice=voice, speed=speed, lang="en-us")
                sr_tts = sr
                nz = np.where(np.abs(samples) > 0.008)[0]
                if len(nz) > 0:
                    pad = int(0.04 * sr)
                    samples = samples[max(0, nz[0] - pad):min(len(samples), nz[-1] + pad)]
                sdur = len(samples) / sr
                sent_spans.append((local_t, local_t + sdur, sent))
                raw_chunks.append(samples.astype(np.float32))
                local_t += sdur
                if si < len(sents) - 1:
                    gap = 0.12
                    raw_chunks.append(np.zeros(int(gap * sr), dtype=np.float32))
                    local_t += gap
            beat_raw = np.concatenate(raw_chunks)
            raw_wav = os.path.join(WORK_DIR, f"vo_{bi:03d}_raw.wav")
            mst_wav = os.path.join(WORK_DIR, f"vo_{bi:03d}_mst.wav")
            sf.write(raw_wav, beat_raw, sr_tts)
            af = (
                "highpass=f=65,equalizer=f=105:t=q:w=1.0:g=3.2,"
                "equalizer=f=280:t=q:w=1.4:g=-1.5,equalizer=f=3400:t=q:w=1.2:g=2.4,"
                "acompressor=threshold=-20dB:ratio=3.2:attack=8:release=110:makeup=3.0,"
                f"loudnorm=I=-14.5:TP=-1.5:LRA=7,aresample={SR}"
            )
            subprocess.run(["ffmpeg", "-y", "-i", raw_wav, "-af", af, "-ac", "2", mst_wav],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            v_arr, _ = sf.read(mst_wav, dtype="float32")
            if v_arr.ndim == 1:
                v_arr = np.column_stack([v_arr, v_arr])
            speech_dur = len(v_arr) / SR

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
            all_subs.extend(group_words_into_captions(vo_timed, cur_t, "Narrator", max_chars=24, max_words=5))

            pause_n = int(round(pause * SR))
            seg_total = len(v_arr) + pause_n
            narrator_track.append(v_arr)
            narrator_track.append(np.zeros((pause_n, 2), dtype=np.float32))
            bwc_audio_track.append(np.zeros((seg_total, 2), dtype=np.float32))

            dur_total = seg_total / SR
            timeline_beats.append({
                "id": beat["id"], "type": "narration",
                "sfx_cues": beat.get("sfx_cues", []),
                "visuals": beat.get("visuals", []),
                "start": round(cur_t, 4), "speech_end": round(cur_t + speech_dur, 4),
                "end": round(cur_t + dur_total, 4), "duration": round(dur_total, 4),
            })
            cur_t += dur_total
            print(f"[VO] {beat['id']} | {speech_dur:.1f}s -> total={cur_t:.1f}s", flush=True)

        elif btype == "bwc_clip":
            src_file = os.path.join(RAW_DIR, beat["bwc_file"])
            ss = float(beat["bwc_start"])
            clip_dur = float(beat["bwc_duration"])
            bwc_wav = os.path.join(WORK_DIR, f"bwc_{bi:03d}.wav")
            af = f"highpass=f=110,lowpass=f=7600,acompressor=threshold=-24dB:ratio=3.2:attack=10:release=120:makeup=3.8,loudnorm=I=-15:TP=-1.5:LRA=8,aresample={SR}"
            subprocess.run(
                ["ffmpeg", "-y", "-ss", f"{ss:.3f}", "-t", f"{clip_dur:.3f}", "-i", src_file, "-vn", "-af", af, "-ac", "2", bwc_wav],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
            )
            b_arr, _ = sf.read(bwc_wav, dtype="float32")
            if b_arr.ndim == 1:
                b_arr = np.column_stack([b_arr, b_arr])
            fn = min(int(0.10 * SR), len(b_arr) // 4)
            if fn > 10:
                b_arr[:fn] *= np.linspace(0, 1, fn)[:, None]
                b_arr[-fn:] *= np.linspace(1, 0, fn)[:, None]
            actual_dur = len(b_arr) / SR

            w_words = whisper_bwc_words(whisper, bwc_wav, w_prompt)
            clean_w = [(w, ws, we) for (w, ws, we) in w_words if we <= actual_dur + 0.05]
            spk = beat.get("default_speaker", "DEPUTY")
            style = "BWC_Deputy" if spk == "DEPUTY" else "BWC_Live"
            all_subs.extend(group_words_into_captions(clean_w, cur_t, style, max_chars=24, max_words=5))

            pause_n = int(round(pause * SR))
            seg_total = len(b_arr) + pause_n
            narrator_track.append(np.zeros((seg_total, 2), dtype=np.float32))
            bwc_audio_track.append(b_arr)
            bwc_audio_track.append(np.zeros((pause_n, 2), dtype=np.float32))

            dur_total = seg_total / SR
            timeline_beats.append({
                "id": beat["id"], "type": "bwc_clip",
                "sfx_cues": beat.get("sfx_cues", []),
                "bwc_file": beat["bwc_file"], "bwc_start": ss, "bwc_duration": actual_dur,
                "zoom": float(beat.get("zoom", 1.15)),
                "start": round(cur_t, 4), "speech_end": round(cur_t + actual_dur, 4),
                "end": round(cur_t + dur_total, 4), "duration": round(dur_total, 4),
            })
            cur_t += dur_total
            print(f"[BWC] {beat['id']} | {actual_dur:.1f}s ({len(clean_w)} words) -> total={cur_t:.1f}s", flush=True)

    tail_n = int(0.8 * SR)
    narrator_track.append(np.zeros((tail_n, 2), dtype=np.float32))
    bwc_audio_track.append(np.zeros((tail_n, 2), dtype=np.float32))

    narrator = np.concatenate(narrator_track, axis=0)
    bwc_aud = np.concatenate(bwc_audio_track, axis=0)
    n_samples = len(narrator)
    total_dur = n_samples / SR

    srt_path = os.path.join(OUT_DIR, f"{CASE_SLUG}_subtitles.srt")
    ass_path = os.path.join(OUT_DIR, f"{CASE_SLUG}_subtitles.ass")
    with open(srt_path, "w", encoding="utf-8") as fs:
        for i, (s0, s1, _, txt) in enumerate(all_subs, 1):
            fs.write(f"{i}\n{format_srt_time(s0)} --> {format_srt_time(s1)}\n{txt.replace(chr(92)+'N', chr(10))}\n\n")

    ass_header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W_OUT}
PlayResY: {H_OUT}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Narrator,DejaVu Sans,58,&H00FFFFFF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,5,2,2,70,70,390,1
Style: BWC_Deputy,DejaVu Sans,58,&H005EE8FF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,5,2,2,70,70,390,1
Style: BWC_Live,DejaVu Sans,58,&H004CEBFF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,5,2,2,70,70,390,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(ass_path, "w", encoding="utf-8") as fa:
        fa.write(ass_header)
        for s0, s1, style, txt in all_subs:
            fa.write(f"Dialogue: 0,{format_ass_time(s0)},{format_ass_time(s1)},{style},,0,0,0,,{txt}\n")

    # Music bed + sidechain ducking
    m_arr, _ = sf.read(music_wav, dtype="float32")
    if m_arr.ndim == 1:
        m_arr = np.column_stack([m_arr, m_arr])
    rms = np.sqrt(np.mean(m_arr ** 2)) + 1e-6
    m_arr = m_arr * (0.14 / rms)
    reps = int(np.ceil(n_samples / len(m_arr))) + 1
    music = np.tile(m_arr, (reps, 1))[:n_samples].copy()

    bwc_mask = np.zeros(n_samples, dtype=np.float32)
    for b in timeline_beats:
        if b["type"] == "bwc_clip":
            bwc_mask[max(0, int(b["start"] * SR)):min(n_samples, int(b["speech_end"] * SR))] = 1.0
    vo_env = uniform_filter1d(np.mean(np.abs(narrator), axis=1), size=int(0.20 * SR))
    duck = np.where(bwc_mask > 0.5, 0.045, np.where(vo_env > 0.010, 0.22, 0.44)).astype(np.float32)
    duck = uniform_filter1d(duck, size=int(0.35 * SR))
    music *= duck[:, None]
    fo_n = min(int(1.2 * SR), n_samples // 4)
    music[-fo_n:] *= np.linspace(1, 0, fo_n)[:, None]

    sfx_bus = np.zeros((n_samples, 2), dtype=np.float32)
    for b in timeline_beats:
        for cue in b.get("sfx_cues", []):
            p = os.path.join(SFX_DIR, f"{cue['name']}.wav")
            if not os.path.exists(p):
                continue
            arr, _ = sf.read(p, dtype="float32")
            if arr.ndim == 1:
                arr = np.column_stack([arr, arr])
            base_t = b["speech_end"] if cue.get("from_end") else b["start"]
            i0 = max(0, int((base_t + float(cue.get("offset", 0.0))) * SR))
            i1 = min(n_samples, i0 + len(arr))
            if i1 > i0:
                sfx_bus[i0:i1] += arr[:i1 - i0] * float(cue.get("gain", 0.34))

    pre_mix = np.tanh((narrator * 0.96 + bwc_aud * 0.98 + music * 0.90 + sfx_bus) * 0.95) / 0.95
    pre_wav = os.path.join(WORK_DIR, "master_pre.wav")
    final_wav = os.path.join(WORK_DIR, "master_audio.wav")
    sf.write(pre_wav, pre_mix.astype(np.float32), SR)
    subprocess.run(
        ["ffmpeg", "-y", "-i", pre_wav, "-af", "loudnorm=I=-14:TP=-1.2:LRA=8", "-ar", str(SR), "-ac", "2", final_wav],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
    )
    print(f"[SHORT AUDIO OK] {total_dur:.1f}s | subs={len(all_subs)}", flush=True)
    return {"total_duration": total_dur, "beats": timeline_beats}, final_wav, ass_path, srt_path


def render_vertical_photo(src_img, n_frames, out_p, pan_dir=1):
    pil_raw = Image.open(src_img).convert("RGB")
    rgb = np.asarray(pil_raw, dtype=np.uint8)
    h, w = rgb.shape[:2]
    # Blurred full-bleed 1080x1920 background + large sharp centered image
    bg = cv2.resize(rgb, (W_OUT, H_OUT), interpolation=cv2.INTER_AREA)
    bg = cv2.GaussianBlur(bg, (0, 0), 32)
    bg = (bg.astype(np.float32) * 0.35).astype(np.uint8)
    sc = W_OUT / float(w)
    fh = int(round(h * sc))
    if fh > 1120:
        sc = 1120.0 / float(h)
        fh = 1120
    fw = min(W_OUT, int(round(w * sc)))
    fg = cv2.resize(rgb, (fw, fh), interpolation=cv2.INTER_CUBIC)
    y0 = (H_OUT - fh) // 2 - 40
    x0 = (W_OUT - fw) // 2
    bg[max(0, y0):min(H_OUT, y0 + fh), x0:x0 + fw] = fg[:min(fh, H_OUT - max(0, y0))]

    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W_OUT}x{H_OUT}", "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-",
        "-an", "-frames:v", str(n_frames), "-video_track_timescale", "30000",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p",
        out_p,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cx, cy = W_OUT / 2.0, H_OUT / 2.0
    for fi in range(n_frames):
        p = fi / max(1, n_frames - 1)
        zoom = 1.02 + 0.06 * p
        shift_x = pan_dir * (14.0 * (p - 0.5))
        M = np.array([[zoom, 0, cx * (1 - zoom) + shift_x], [0, zoom, cy * (1 - zoom)]], dtype=np.float32)
        fr = cv2.warpAffine(bg, M, (W_OUT, H_OUT), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        proc.stdin.write(fr.tobytes())
    proc.stdin.close()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"Vertical photo failed: {out_p}")
    return out_p


def render_vertical_bwc(src, ss, n_frames, out_p, zoom=1.18):
    # Clean mobile-first 9:16 bodycam layout: dark blurred full vertical backdrop + zoomed sharp centered BWC
    fg_w = int(round(W_OUT * zoom))
    fg_w -= fg_w % 2
    fc = (
        f"[0:v]fps={FPS},split=2[bg][fg];"
        f"[bg]scale={W_OUT}:{H_OUT}:force_original_aspect_ratio=increase,crop={W_OUT}:{H_OUT},gblur=sigma=28,eq=brightness=-0.26:saturation=0.7[b];"
        f"[fg]scale={fg_w}:-2,crop=min(iw\\,{W_OUT}):min(ih\\,1260):(iw-min(iw\\,{W_OUT}))/2:(ih-min(ih\\,1260))/2,eq=contrast=1.06:saturation=1.02[f];"
        "[b][f]overlay=(W-w)/2:(H-h)/2-40,setpts=PTS-STARTPTS[vout]"
    )
    cmd = [
        "ffmpeg", "-y", "-ss", f"{ss:.3f}", "-i", src,
        "-an", "-filter_complex", fc, "-map", "[vout]",
        "-frames:v", str(n_frames), "-video_track_timescale", "30000",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p",
        out_p,
    ]
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise RuntimeError(f"Vertical BWC failed ({src}): {r.stderr.decode()[-250:]}")
    return out_p


def assemble_short(script_cfg, timeline, master_wav, ass_path):
    total_dur = timeline["total_duration"]
    total_frames = int(round(total_dur * FPS))
    beats = timeline["beats"]

    cuts = []
    cur_f = 0

    def add_cut(kind, fname, ss, n_f, zoom=1.18):
        nonlocal cur_f
        if n_f <= 0:
            return
        base_dir = PHOTO_DIR if kind == "photo" else RAW_DIR
        cuts.append((kind, os.path.join(base_dir, fname), ss, n_f, zoom))
        cur_f += n_f

    first_f = int(round(beats[0]["start"] * FPS))
    if first_f > 0:
        iv = script_cfg["intro_visual"]
        add_cut(iv.get("kind", "bwc"), iv["file"], float(iv.get("start", 0.0)), first_f, float(iv.get("zoom", 1.18)))

    for b in beats:
        target_end_f = int(round(b["end"] * FPS))
        rem_f = target_end_f - cur_f
        if rem_f <= 0:
            continue
        if b["type"] == "bwc_clip":
            add_cut("bwc", b["bwc_file"], float(b["bwc_start"]), rem_f, float(b.get("zoom", 1.18)))
        else:
            vis = list(b.get("visuals", []))
            base_f = rem_f // len(vis)
            for vi, v in enumerate(vis):
                nf = (rem_f - base_f * (len(vis) - 1)) if vi == len(vis) - 1 else base_f
                add_cut(v.get("kind", "bwc"), v["file"], float(v.get("start", 0.0)), nf, float(v.get("zoom", 1.18)))

    if cur_f < total_frames:
        ov = script_cfg.get("outro_visual", script_cfg["intro_visual"])
        add_cut(ov.get("kind", "bwc"), ov["file"], float(ov.get("start", 0.0)), total_frames - cur_f, float(ov.get("zoom", 1.18)))

    # Strict anti-repeat check
    used_photos, used_bwc = set(), {}
    for idx, (kind, src, ss, nf, _) in enumerate(cuts):
        if idx == 0 or idx == len(cuts) - 1:
            continue
        fn = os.path.basename(src)
        if kind == "photo":
            if fn in used_photos:
                raise RuntimeError(f"REPEATED PHOTO at cut #{idx}: {fn}")
            used_photos.add(fn)
        else:
            t0, t1 = ss, ss + nf / FPS
            for a, b in used_bwc.get(fn, []):
                if min(t1, b) - max(t0, a) > 1.0:
                    raise RuntimeError(f"REPEATED BWC at cut #{idx}: {fn} [{t0:.1f}-{t1:.1f}] vs [{a:.1f}-{b:.1f}]")
            used_bwc.setdefault(fn, []).append((t0, t1))
    print(f"[SHORT ANTI-REPEAT PASS] {len(cuts)} cuts verified", flush=True)

    seg_paths = []
    for idx, (kind, src, ss, nf, zoom) in enumerate(cuts):
        out_p = os.path.join(SEG_DIR, f"seg_{idx:03d}.mp4")
        if kind == "photo":
            render_vertical_photo(src, nf, out_p, pan_dir=(1 if idx % 2 == 0 else -1))
        else:
            render_vertical_bwc(src, ss, nf, out_p, zoom=zoom)
        seg_paths.append(out_p)

    concat_txt = os.path.join(WORK_DIR, "concat.txt")
    with open(concat_txt, "w", encoding="utf-8") as fc:
        for p in seg_paths:
            fc.write(f"file '{p}'\n")

    nosubs_mp4 = os.path.join(WORK_DIR, "short_nosubs.mp4")
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", nosubs_mp4],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    banner_png = make_banner_png(script_cfg.get("banner_lines", []), os.path.join(WORK_DIR, "banner.png"))
    final_mp4 = os.path.join(OUT_DIR, script_cfg["output_filename"])
    ass_esc = ass_path.replace("\\", "/").replace(":", "\\:")
    fc = f"[0:v][1:v]overlay=0:0,subtitles='{ass_esc}'[vout]"
    subprocess.run([
        "ffmpeg", "-y", "-i", nosubs_mp4, "-i", banner_png, "-i", master_wav,
        "-filter_complex", fc, "-map", "[vout]", "-map", "2:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p",
        "-video_track_timescale", "30000",
        "-c:a", "aac", "-b:a", "192k", "-ar", str(SR),
        "-movflags", "+faststart", "-shortest",
        final_mp4,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    print(f"[SHORT VIDEO OK] {final_mp4} ({os.path.getsize(final_mp4)/1e6:.1f} MB)", flush=True)
    return final_mp4


def run_short_qa(final_mp4):
    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration,size:stream=width,height", "-of", "json", final_mp4
    ]).decode())
    dur_s = float(probe["format"]["duration"])
    cap = cv2.VideoCapture(final_mp4)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    tw, th = 216, 384
    canvas = Image.new("RGB", (5 * (tw + 8) + 8, 2 * (th + 24) + 32), (16, 18, 24))
    draw = ImageDraw.Draw(canvas)
    draw.text((10, 6), f"{CASE_SLUG.upper()} SHORT QA | {dur_s:.1f}s | {int(probe['format']['size'])/1e6:.1f}MB", fill=(255, 225, 95))
    for i, frac in enumerate(np.linspace(0.03, 0.95, 10)):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total_f * frac))
        ok, frame = cap.read()
        r, c = divmod(i, 5)
        x, y = 8 + c * (tw + 8), 30 + r * (th + 24)
        if ok:
            rgb = cv2.cvtColor(cv2.resize(frame, (tw, th)), cv2.COLOR_BGR2RGB)
            canvas.paste(Image.fromarray(rgb), (x, y + 18))
        draw.text((x + 4, y + 2), f"#{i+1:02d} {int(dur_s*frac):02d}s", fill=(220, 235, 255))
    cap.release()
    qa_img = os.path.join(QA_DIR, f"{CASE_SLUG}_qa.jpg")
    canvas.save(qa_img, quality=85)
    report = {"case_slug": CASE_SLUG, "duration_sec": round(dur_s, 2), "size_mb": round(int(probe["format"]["size"]) / 1e6, 2)}
    with open(os.path.join(QA_DIR, f"{CASE_SLUG}_qa.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    return report, qa_img


if __name__ == "__main__":
    script_cfg = json.load(open(SCRIPT_JSON, "r", encoding="utf-8"))
    music_wav = download_short_assets(script_cfg)
    build_all_sfx(SFX_DIR)
    timeline, master_wav, ass_path, srt_path = build_short_audio(script_cfg, music_wav)
    final_mp4 = assemble_short(script_cfg, timeline, master_wav, ass_path)
    qa_report, qa_img = run_short_qa(final_mp4)
    upload_to_drive([
        (final_mp4, "video/mp4"),
        (srt_path, "text/plain"),
        (qa_img, "image/jpeg"),
    ], script_cfg["drive_folder_name"], qa_dir=QA_DIR)
    print(f"SHORT CLOUD RENDER & DRIVE DELIVERY COMPLETE: {CASE_SLUG}", flush=True)
