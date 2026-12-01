import os
import numpy as np
import soundfile as sf
from scipy.signal import butter, filtfilt

SR = 48000

def lowpass(sig, cutoff, order=3):
    b, a = butter(order, cutoff / (SR / 2), btype="low")
    return filtfilt(b, a, sig, axis=0)

def highpass(sig, cutoff, order=2):
    b, a = butter(order, cutoff / (SR / 2), btype="high")
    return filtfilt(b, a, sig, axis=0)

def norm_stereo(sig, peak=0.82):
    m = np.max(np.abs(sig)) + 1e-9
    return (sig / m * peak).astype(np.float32)

def build_all_sfx(sfx_dir):
    os.makedirs(sfx_dir, exist_ok=True)
    rng = np.random.default_rng(2026)

    # 1. epic_braam (Hans Zimmer / Frontline deep brass + sub swell 2.6s)
    t = np.linspace(0, 2.6, int(2.6 * SR), endpoint=False)
    env = np.minimum(1.0, t / 0.14) ** 1.4 * np.exp(-t * 0.95)
    f0 = 46.25  # F#1
    braam = sum((1.0 / (k ** 0.85)) * np.sin(2 * np.pi * f0 * k * t) for k in range(1, 9)) * env
    braam = np.tanh(braam * 1.8) * env
    sub = np.sin(2 * np.pi * f0 * t) * env * 0.9
    sig = lowpass(np.column_stack([braam + sub, braam * 0.96 + sub]), 1800)
    sf.write(os.path.join(sfx_dir, "epic_braam.wav"), norm_stereo(sig, 0.82), SR)

    # 2. boom_impact (cinematic stat reveal hit 1.5s)
    t = np.linspace(0, 1.5, int(1.5 * SR), endpoint=False)
    freq = 105 * np.exp(-t * 3.2) + 32
    phase = 2 * np.pi * np.cumsum(freq) / SR
    env = np.exp(-t * 2.3) * np.minimum(1.0, t / 0.006)
    hit = np.sin(phase) * env + 0.3 * np.sin(phase * 2) * np.exp(-t * 6.5)
    punch = rng.normal(0, 0.35, len(t)) * np.exp(-t * 38)
    sf.write(os.path.join(sfx_dir, "boom_impact.wav"), norm_stereo(lowpass(np.column_stack([hit + punch, hit * 0.97 + punch * 0.85]), 2200), 0.78), SR)

    # 3. bass_drop (1.3s)
    t = np.linspace(0, 1.3, int(1.3 * SR), endpoint=False)
    freq = 90 * np.exp(-t * 2.6) + 34
    phase = 2 * np.pi * np.cumsum(freq) / SR
    env = np.exp(-t * 2.4) * np.minimum(1.0, t / 0.008)
    hit = np.sin(phase) * env
    sf.write(os.path.join(sfx_dir, "bass_drop.wav"), norm_stereo(np.column_stack([hit, hit]), 0.72), SR)

    # 4. bass_subtle (1.0s)
    t = np.linspace(0, 1.0, int(1.0 * SR), endpoint=False)
    env = np.sin(np.pi * np.minimum(t / 0.12, 1.0)) * np.exp(-t * 3.0)
    s = np.sin(2 * np.pi * 55 * t) * env + 0.25 * np.sin(2 * np.pi * 110 * t) * env
    sf.write(os.path.join(sfx_dir, "bass_subtle.wav"), norm_stereo(np.column_stack([s, s]), 0.50), SR)

    # 5. whoosh_fast (0.55s)
    t = np.linspace(0, 0.55, int(0.55 * SR), endpoint=False)
    env = np.sin(np.pi * t / 0.55) ** 2
    wL = lowpass(highpass(rng.normal(0, 1.0, len(t)), 200), 1900) * env
    wR = lowpass(highpass(rng.normal(0, 1.0, len(t)), 240), 1900) * env
    pan = np.linspace(0.25, 0.75, len(t))
    sf.write(os.path.join(sfx_dir, "whoosh_fast.wav"), norm_stereo(np.column_stack([wL * (1 - pan), wR * pan]), 0.45), SR)

    # 6. paper_flip (editorial document slide 0.42s)
    t = np.linspace(0, 0.42, int(0.42 * SR), endpoint=False)
    env = (np.sin(np.pi * t / 0.42) ** 1.6) * (1.0 + 0.35 * np.sin(2 * np.pi * 18 * t))
    n = lowpass(highpass(rng.normal(0, 1.0, len(t)), 900), 5200) * env
    sf.write(os.path.join(sfx_dir, "paper_flip.wav"), norm_stereo(np.column_stack([n, n * 0.9]), 0.42), SR)

    # 7. camera_shutter (crisp forensic evidence snap 0.22s)
    t = np.linspace(0, 0.22, int(0.22 * SR), endpoint=False)
    c1 = np.exp(-t * 70) * highpass(rng.normal(0, 1.0, len(t)), 1400)
    t2 = np.maximum(0, t - 0.055)
    c2 = np.where(t >= 0.055, np.exp(-t2 * 85) * highpass(rng.normal(0, 0.85, len(t)), 1600), 0.0)
    s = c1 + c2
    sf.write(os.path.join(sfx_dir, "camera_shutter.wav"), norm_stereo(np.column_stack([s, s * 0.92]), 0.52), SR)

    # 8. glitch_hit (0.45s)
    t = np.linspace(0, 0.45, int(0.45 * SR), endpoint=False)
    env = np.exp(-t * 9.5)
    tone = (np.sin(2 * np.pi * 880 * t) * (np.sin(2 * np.pi * 38 * t) > 0)) * env
    sub = np.sin(2 * np.pi * 110 * t) * np.exp(-t * 7.0)
    nz = highpass(rng.normal(0, 0.25, len(t)), 2500) * np.exp(-t * 18)
    sf.write(os.path.join(sfx_dir, "glitch_hit.wav"), norm_stereo(np.column_stack([0.35 * tone + 0.7 * sub + nz, 0.35 * tone + 0.7 * sub - nz * 0.8]), 0.52), SR)

    # 9. riser_hit (1.6s)
    t = np.linspace(0, 1.6, int(1.6 * SR), endpoint=False)
    swell = np.where(t < 1.15, (t / 1.15) ** 2.4, np.exp(-(t - 1.15) * 7.0))
    freq = 90 + 260 * np.minimum(t / 1.15, 1.0) ** 2
    tone = np.sin(2 * np.pi * np.cumsum(freq) / SR) * swell * 0.45
    air = lowpass(rng.normal(0, 0.5, len(t)), 2400) * swell * 0.35
    impact = np.where(t >= 1.15, np.sin(2 * np.pi * 58 * (t - 1.15)) * np.exp(-(t - 1.15) * 5.0), 0.0)
    sf.write(os.path.join(sfx_dir, "riser_hit.wav"), norm_stereo(np.column_stack([tone + air + 0.9 * impact, tone * 0.95 - air * 0.8 + 0.9 * impact]), 0.65), SR)

    # 10. data_tick (forensic timeline pulse 0.28s)
    t = np.linspace(0, 0.28, int(0.28 * SR), endpoint=False)
    s = np.sin(2 * np.pi * 1320 * t) * np.exp(-t * 28) + 0.4 * np.sin(2 * np.pi * 660 * t) * np.exp(-t * 18)
    sf.write(os.path.join(sfx_dir, "data_tick.wav"), norm_stereo(np.column_stack([s, s * 0.95]), 0.38), SR)

    # 11. outro_swell (2.5s)
    t = np.linspace(0, 2.5, int(2.5 * SR), endpoint=False)
    env = np.sin(np.pi * t / 2.5) ** 1.4
    s = (0.5 * np.sin(2 * np.pi * 110 * t) + 0.35 * np.sin(2 * np.pi * 164.81 * t) + 0.25 * np.sin(2 * np.pi * 220 * t)) * env
    sf.write(os.path.join(sfx_dir, "outro_swell.wav"), norm_stereo(lowpass(np.column_stack([s, s * 0.97]), 2600), 0.55), SR)
    print(f"[SFX OK] Generated 11 studio SFX WAVs in {sfx_dir}", flush=True)

if __name__ == "__main__":
    build_all_sfx("/tmp/case_render/sfx")
