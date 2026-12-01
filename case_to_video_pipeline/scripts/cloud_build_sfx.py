import os, subprocess, urllib.request
import numpy as np
import soundfile as sf
from scipy.signal import butter, filtfilt

SR = 48000

REAL_SFX_URLS = {
    "camera_shutter": (
        "https://upload.wikimedia.org/wikipedia/commons/8/88/Canon_T50_shutter_noise.ogg",
        # Trim to crisp 0.9s single camera capture sound
        ["-t", "0.95", "-af", "highpass=f=180,afade=t=out:st=0.70:d=0.25,loudnorm=I=-16:TP=-1.5"]
    ),
    "police_siren": (
        "https://upload.wikimedia.org/wikipedia/commons/a/ae/American_police_siren_i.ogg",
        # Realistic distant night siren swell (5.5s, low-passed so it sits naturally behind narration)
        ["-t", "5.5", "-af", "lowpass=f=2200,highpass=f=240,afade=t=in:st=0:d=1.2,afade=t=out:st=3.8:d=1.7,loudnorm=I=-18:TP=-2.0"]
    ),
    "door_knock": (
        "https://upload.wikimedia.org/wikipedia/commons/2/28/Knock_on_door.wav",
        # Heavy echoing door knocks (2.8s)
        ["-t", "2.8", "-af", "equalizer=f=140:t=q:w=1.2:g=4.5,aecho=0.8:0.7:45:0.25,afade=t=out:st=2.3:d=0.5,loudnorm=I=-15:TP=-1.5"]
    ),
    "heartbeat": (
        "https://upload.wikimedia.org/wikipedia/commons/3/34/Laura%27s_heartbeat_after_exercise.wav",
        # Deep cinematic muffled pulse (9.5s)
        ["-ss", "1.0", "-t", "9.5", "-af", "lowpass=f=240,equalizer=f=65:t=q:w=1.0:g=5.0,afade=t=in:st=0:d=1.0,afade=t=out:st=8.0:d=1.5,loudnorm=I=-16:TP=-1.5"]
    ),
}

def lowpass(sig, cutoff, order=3):
    b, a = butter(order, cutoff / (SR / 2), btype="low")
    return filtfilt(b, a, sig, axis=0)

def highpass(sig, cutoff, order=2):
    b, a = butter(order, cutoff / (SR / 2), btype="high")
    return filtfilt(b, a, sig, axis=0)

def norm_stereo(sig, peak=0.82):
    m = np.max(np.abs(sig)) + 1e-9
    return (sig / m * peak).astype(np.float32)

def download_real_sfx(sfx_dir):
    hdr = {"User-Agent": "BodycamDocAutomation/1.0 (https://github.com/Abishek17703)"}
    for name, (url, ff_args) in REAL_SFX_URLS.items():
        raw_p = os.path.join(sfx_dir, f"{name}_raw")
        wav_p = os.path.join(sfx_dir, f"{name}.wav")
        try:
            req = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req, timeout=45) as r, open(raw_p, "wb") as f:
                f.write(r.read())
            cmd = ["ffmpeg", "-y", "-i", raw_p, *ff_args, "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", wav_p]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            if os.path.exists(wav_p) and os.path.getsize(wav_p) > 8000:
                print(f"[REAL SFX OK] {name}.wav (downloaded from Wikimedia)", flush=True)
        except Exception as e:
            print(f"[REAL SFX FALLBACK] {name}: {e}", flush=True)
        finally:
            if os.path.exists(raw_p):
                os.remove(raw_p)

def build_all_sfx(sfx_dir):
    os.makedirs(sfx_dir, exist_ok=True)
    download_real_sfx(sfx_dir)
    rng = np.random.default_rng(2026)

    # 1. epic_braam (deep cinema low brass + sub swell 2.6s)
    t = np.linspace(0, 2.6, int(2.6 * SR), endpoint=False)
    env = np.minimum(1.0, t / 0.14) ** 1.4 * np.exp(-t * 0.95)
    f0 = 46.25
    braam = sum((1.0 / (k ** 0.85)) * np.sin(2 * np.pi * f0 * k * t) for k in range(1, 9)) * env
    braam = np.tanh(braam * 1.8) * env
    sub = np.sin(2 * np.pi * f0 * t) * env * 0.9
    sf.write(os.path.join(sfx_dir, "epic_braam.wav"), norm_stereo(lowpass(np.column_stack([braam + sub, braam * 0.96 + sub]), 1800), 0.82), SR)

    # 2. boom_impact (1.6s dramatic low-end hit)
    t = np.linspace(0, 1.6, int(1.6 * SR), endpoint=False)
    freq = 110 * np.exp(-t * 3.0) + 30
    phase = 2 * np.pi * np.cumsum(freq) / SR
    env = np.exp(-t * 2.1) * np.minimum(1.0, t / 0.005)
    hit = np.sin(phase) * env + 0.32 * np.sin(phase * 2) * np.exp(-t * 6.0)
    punch = rng.normal(0, 0.38, len(t)) * np.exp(-t * 36)
    sf.write(os.path.join(sfx_dir, "boom_impact.wav"), norm_stereo(lowpass(np.column_stack([hit + punch, hit * 0.97 + punch * 0.85]), 2200), 0.82), SR)

    # 3. bass_drop (1.3s)
    t = np.linspace(0, 1.3, int(1.3 * SR), endpoint=False)
    freq = 90 * np.exp(-t * 2.6) + 34
    phase = 2 * np.pi * np.cumsum(freq) / SR
    env = np.exp(-t * 2.4) * np.minimum(1.0, t / 0.008)
    hit = np.sin(phase) * env
    sf.write(os.path.join(sfx_dir, "bass_drop.wav"), norm_stereo(np.column_stack([hit, hit]), 0.75), SR)

    # 4. bass_subtle (1.1s)
    t = np.linspace(0, 1.1, int(1.1 * SR), endpoint=False)
    env = np.sin(np.pi * np.minimum(t / 0.14, 1.0)) * np.exp(-t * 2.8)
    s = np.sin(2 * np.pi * 52 * t) * env + 0.25 * np.sin(2 * np.pi * 104 * t) * env
    sf.write(os.path.join(sfx_dir, "bass_subtle.wav"), norm_stereo(np.column_stack([s, s]), 0.52), SR)

    # 5. radio_squelch (authentic police dispatch chirp + FM squelch tail 0.48s)
    t = np.linspace(0, 0.48, int(0.48 * SR), endpoint=False)
    # Two-tone Motorola talk-permit chirp (910Hz -> 1365Hz) + brief bandpass FM static
    beep = np.where((t >= 0.02) & (t < 0.075), np.sin(2 * np.pi * 910 * t), 0.0)
    beep += np.where((t >= 0.085) & (t < 0.14), np.sin(2 * np.pi * 1365 * t), 0.0)
    static_env = np.where((t >= 0.15) & (t < 0.44), np.exp(-(t - 0.15) * 9.5), 0.0)
    static = lowpass(highpass(rng.normal(0, 1.0, len(t)), 700), 3400) * static_env * 0.65
    radio = 0.55 * beep + static
    sf.write(os.path.join(sfx_dir, "radio_squelch.wav"), norm_stereo(np.column_stack([radio, radio * 0.94]), 0.58), SR)

    # 6. gavel (sharp double wooden courtroom gavel strike + hall reverb tail 1.1s)
    t = np.linspace(0, 1.1, int(1.1 * SR), endpoint=False)
    def one_strike(t0):
        dt = np.maximum(0.0, t - t0)
        m = (t >= t0).astype(np.float32)
        crack = highpass(rng.normal(0, 1.0, len(t)), 600) * np.exp(-dt * 42)
        wood = (np.sin(2 * np.pi * 320 * dt) * 0.7 + np.sin(2 * np.pi * 680 * dt) * 0.45 + np.sin(2 * np.pi * 1180 * dt) * 0.25) * np.exp(-dt * 18)
        hall = lowpass(rng.normal(0, 0.35, len(t)), 1400) * np.exp(-dt * 5.5) * np.minimum(1.0, dt / 0.015)
        return (crack * 0.9 + wood + hall * 0.35) * m
    g = one_strike(0.02) + 0.85 * one_strike(0.32)
    sf.write(os.path.join(sfx_dir, "gavel.wav"), norm_stereo(np.column_stack([g, g * 0.95]), 0.78), SR)

    # 7. cell_door (heavy resonant steel prison door slam + deadbolt lock 1.6s)
    t = np.linspace(0, 1.6, int(1.6 * SR), endpoint=False)
    thud = np.sin(2 * np.pi * (82 * np.exp(-t * 5.0) + 38) * t) * np.exp(-t * 5.2)
    clang = (np.sin(2 * np.pi * 412 * t) * 0.5 + np.sin(2 * np.pi * 735 * t) * 0.4 + np.sin(2 * np.pi * 1290 * t) * 0.3) * np.exp(-t * 7.5)
    rattle = highpass(rng.normal(0, 0.8, len(t)), 900) * np.exp(-t * 14.0)
    dt_bolt = np.maximum(0.0, t - 0.36)
    bolt = np.where(t >= 0.36, highpass(rng.normal(0, 0.9, len(t)), 1200) * np.exp(-dt_bolt * 38) + 0.5 * np.sin(2 * np.pi * 620 * dt_bolt) * np.exp(-dt_bolt * 22), 0.0)
    c = thud * 1.1 + clang * 0.55 + rattle * 0.5 + bolt * 0.65
    sf.write(os.path.join(sfx_dir, "cell_door.wav"), norm_stereo(np.column_stack([c, c * 0.92]), 0.80), SR)

    # 8. paper_flip (0.45s)
    t = np.linspace(0, 0.45, int(0.45 * SR), endpoint=False)
    env = (np.sin(np.pi * t / 0.45) ** 1.6) * (1.0 + 0.35 * np.sin(2 * np.pi * 18 * t))
    n = lowpass(highpass(rng.normal(0, 1.0, len(t)), 900), 5200) * env
    sf.write(os.path.join(sfx_dir, "paper_flip.wav"), norm_stereo(np.column_stack([n, n * 0.9]), 0.42), SR)

    # 9. riser_hit (1.8s tension riser into muted drop)
    t = np.linspace(0, 1.8, int(1.8 * SR), endpoint=False)
    swell = np.where(t < 1.35, (t / 1.35) ** 2.4, np.exp(-(t - 1.35) * 6.5))
    freq = 85 + 275 * np.minimum(t / 1.35, 1.0) ** 2
    tone = np.sin(2 * np.pi * np.cumsum(freq) / SR) * swell * 0.45
    air = lowpass(rng.normal(0, 0.5, len(t)), 2400) * swell * 0.35
    impact = np.where(t >= 1.35, np.sin(2 * np.pi * 54 * (t - 1.35)) * np.exp(-(t - 1.35) * 4.5), 0.0)
    sf.write(os.path.join(sfx_dir, "riser_hit.wav"), norm_stereo(np.column_stack([tone + air + 0.95 * impact, tone * 0.95 - air * 0.8 + 0.95 * impact]), 0.68), SR)

    # 10. outro_swell (2.6s)
    t = np.linspace(0, 2.6, int(2.6 * SR), endpoint=False)
    env = np.sin(np.pi * t / 2.6) ** 1.4
    s = (0.5 * np.sin(2 * np.pi * 110 * t) + 0.35 * np.sin(2 * np.pi * 164.81 * t) + 0.25 * np.sin(2 * np.pi * 220 * t)) * env
    sf.write(os.path.join(sfx_dir, "outro_swell.wav"), norm_stereo(lowpass(np.column_stack([s, s * 0.97]), 2600), 0.55), SR)

    # Fallbacks ONLY if any real Wikimedia download failed
    if not os.path.exists(os.path.join(sfx_dir, "camera_shutter.wav")):
        t = np.linspace(0, 0.25, int(0.25 * SR), endpoint=False)
        c1 = np.exp(-t * 70) * highpass(rng.normal(0, 1.0, len(t)), 1400)
        t2 = np.maximum(0, t - 0.055)
        c2 = np.where(t >= 0.055, np.exp(-t2 * 85) * highpass(rng.normal(0, 0.85, len(t)), 1600), 0.0)
        sf.write(os.path.join(sfx_dir, "camera_shutter.wav"), norm_stereo(np.column_stack([c1 + c2, (c1 + c2) * 0.92]), 0.58), SR)
    if not os.path.exists(os.path.join(sfx_dir, "door_knock.wav")):
        t = np.linspace(0, 1.5, int(1.5 * SR), endpoint=False)
        dk = sum(np.where(t >= k0, np.sin(2 * np.pi * 145 * np.maximum(0, t - k0)) * np.exp(-np.maximum(0, t - k0) * 24), 0.0) for k0 in (0.05, 0.38, 0.72))
        sf.write(os.path.join(sfx_dir, "door_knock.wav"), norm_stereo(np.column_stack([dk, dk * 0.95]), 0.75), SR)
    if not os.path.exists(os.path.join(sfx_dir, "heartbeat.wav")):
        t = np.linspace(0, 6.0, int(6.0 * SR), endpoint=False)
        hb = np.zeros_like(t)
        for b0 in np.arange(0.1, 5.4, 0.85):
            for off, g in ((0.0, 1.0), (0.20, 0.65)):
                dt = np.maximum(0, t - (b0 + off))
                hb += np.where(t >= b0 + off, g * np.sin(2 * np.pi * 58 * dt) * np.exp(-dt * 18), 0.0)
        sf.write(os.path.join(sfx_dir, "heartbeat.wav"), norm_stereo(np.column_stack([hb, hb]), 0.65), SR)

    print(f"[SFX OK] Ready in {sfx_dir}: {sorted(os.listdir(sfx_dir))}", flush=True)

if __name__ == "__main__":
    build_all_sfx("/tmp/case_render/sfx")
