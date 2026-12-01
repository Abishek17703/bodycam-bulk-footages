import math, os, subprocess
import cv2, numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1920, 1080, 30

SANS_B = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
]
SANS_R = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
]
SERIF_B = [
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    r"C:\Windows\Fonts\georgiab.ttf",
]
SERIF_R = [
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    r"C:\Windows\Fonts\georgia.ttf",
]
MONO_B = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
    r"C:\Windows\Fonts\consolab.ttf",
]

def font(paths, size):
    for p in paths:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()

def ease_out(t):
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3

def ease_in_out(t):
    t = max(0.0, min(1.0, t))
    return 0.5 - 0.5 * math.cos(math.pi * t)

def make_studio_bg(accent=(225, 58, 58)):
    y, x = np.ogrid[:H, :W]
    dist = np.sqrt(((x - W * 0.5) / (W * 0.65)) ** 2 + ((y - H * 0.45) / (H * 0.7)) ** 2)
    vig = np.clip(1.0 - dist * 0.72, 0.18, 1.0)
    bg = np.zeros((H, W, 3), dtype=np.float32)
    bg[:, :, 0] = 10 + 13 * vig + accent[0] * 0.055 * (vig ** 2)
    bg[:, :, 1] = 13 + 15 * vig + accent[1] * 0.045 * (vig ** 2)
    bg[:, :, 2] = 20 + 19 * vig + accent[2] * 0.055 * (vig ** 2)
    img = Image.fromarray(np.clip(bg, 0, 255).astype(np.uint8)).convert("RGBA")
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov, "RGBA")
    for gx in range(0, W, 80):
        d.line([(gx, 0), (gx, H)], fill=(255, 255, 255, 11), width=1)
    for gy in range(0, H, 80):
        d.line([(0, gy), (W, gy)], fill=(255, 255, 255, 11), width=1)
    return Image.alpha_composite(img, ov).convert("RGB")

def render_frames_to_mp4(out_path, n_frames, frame_fn):
    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-",
        "-an", "-frames:v", str(n_frames), "-video_track_timescale", "30000",
        "-c:v", "libx264", "-preset", "veryfast", "-bf", "0", "-g", "30", "-crf", "18", "-pix_fmt", "yuv420p",
        out_path,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fade_n = 7
    for fi in range(n_frames):
        p = fi / max(1, n_frames - 1)
        im = frame_fn(fi, p)
        arr = np.asarray(im, dtype=np.uint8)
        if fi < fade_n:
            arr = (arr.astype(np.float32) * ((fi + 1) / fade_n)).astype(np.uint8)
        elif fi >= n_frames - fade_n:
            arr = (arr.astype(np.float32) * ((n_frames - fi) / fade_n)).astype(np.uint8)
        proc.stdin.write(arr.tobytes())
    proc.stdin.close()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"Failed rendering {out_path}")
    print(f"[MG OK] {os.path.basename(out_path)} ({n_frames/FPS:.1f}s)", flush=True)

def smooth_zoom_frame(pil_img, zoom):
    arr = np.asarray(pil_img, dtype=np.uint8)
    cx, cy = W / 2.0, H / 2.0
    M = np.array([[zoom, 0, cx * (1 - zoom)], [0, zoom, cy * (1 - zoom)]], dtype=np.float32)
    warped = cv2.warpAffine(arr, M, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(warped)

def build_all_graphics(out_dir):
    os.makedirs(out_dir, exist_ok=True)

    # 1. Location Ocala
    bg1 = make_studio_bg((60, 140, 235))
    cx, cy = 1350, 520
    def f1(fi, p):
        im = bg1.copy()
        d = ImageDraw.Draw(im, "RGBA")
        for r_idx, rad in enumerate([95, 175, 265, 360]):
            rr = int(rad * ease_out((p - r_idx * 0.08) / 0.35))
            if rr > 5:
                d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=(90, 175, 255, max(20, 130 - r_idx * 25)), width=2)
        d.line([(cx - 390, cy), (cx + 390, cy)], fill=(90, 175, 255, 55), width=1)
        d.line([(cx, cy - 390), (cx, cy + 390)], fill=(90, 175, 255, 55), width=1)
        pulse = (fi % 30) / 30.0
        pr = int(18 + pulse * 85)
        d.ellipse([cx - pr, cy - pr, cx + pr, cy + pr], outline=(240, 65, 65, int(220 * (1 - pulse))), width=4)
        d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=(240, 65, 65, 255))
        d.text((cx + 28, cy - 22), "QUAIL RUN APARTMENTS", font=font(SANS_B, 25), fill=(255, 230, 230, 240))
        d.text((cx + 28, cy + 12), "1600 BLOCK SW 107TH LN", font=font(MONO_B, 20), fill=(160, 200, 245, 220))
        a1 = int(255 * ease_out(p / 0.25))
        d.rectangle([140, 220, 150, 220 + int(420 * ease_out(p / 0.4))], fill=(235, 62, 62, 255))
        d.text((185, 225), "MARION COUNTY, FLORIDA  //  CASE FILE", font=font(MONO_B, 26), fill=(235, 85, 85, a1))
        d.text((185, 285), "OCALA, FLORIDA", font=font(SANS_B, 68), fill=(248, 250, 255, a1))
        a2 = int(255 * ease_out((p - 0.18) / 0.28))
        d.text((185, 385), "June 2, 2023  •  9:00 PM EDT", font=font(SANS_B, 38), fill=(245, 200, 90, a2))
        d.text((185, 455), "Marion County Sheriff's Office", font=font(SANS_R, 32), fill=(210, 220, 235, a2))
        d.text((185, 505), "Axon Fleet 3 & Axon Body 3 Public Release", font=font(SANS_R, 30), fill=(165, 180, 205, a2))
        d.text((185, 590), "LAT 29.0642 N   LON 82.1931 W", font=font(MONO_B, 24), fill=(115, 165, 225, a2))
        return im
    render_frames_to_mp4(os.path.join(out_dir, "mg_location_ocala.mp4"), int(4.5 * FPS), f1)

    # 2. Escalation Timeline
    bg2 = make_studio_bg((235, 140, 50))
    nodes = [
        ("JAN 2021", "Disputes Begin", "Complaints over kids\non grassy common lot", (110, 165, 235)),
        ("2021-2022", "6-8 911 Calls", "Deputies respond\nrepeatedly to complex", (240, 165, 65)),
        ("~2022", ".380 Bought", "Lorincz legally buys\n.380 caliber handgun", (240, 110, 55)),
        ("JUNE 2, 2023", "Fatal Shot", "Round fired through\ndeadbolted front door", (235, 55, 55)),
    ]
    xs = [250, 700, 1150, 1600]
    def f2(fi, p):
        im = bg2.copy()
        d = ImageDraw.Draw(im, "RGBA")
        d.text((140, 110), "MARION COUNTY SHERIFF'S OFFICE DISPATCH HISTORY", font=font(MONO_B, 26), fill=(245, 165, 75, 255))
        d.text((140, 155), "2.5 Years of Escalating Neighborhood Friction", font=font(SANS_B, 52), fill=(248, 250, 255, 255))
        y_line = 540
        end_x = int(xs[0] + (xs[-1] - xs[0]) * ease_out(p / 0.72))
        d.line([(xs[0], y_line), (xs[-1], y_line)], fill=(255, 255, 255, 40), width=6)
        d.line([(xs[0], y_line), (end_x, y_line)], fill=(235, 85, 65, 235), width=6)
        for idx, (yr, title, desc, col) in enumerate(nodes):
            np_p = ease_out((p - idx * 0.17) / 0.25)
            if np_p <= 0.02:
                continue
            a = int(255 * np_p)
            x = xs[idx]
            r = int(19 * np_p)
            d.ellipse([x - r - 6, y_line - r - 6, x + r + 6, y_line + r + 6], fill=(col[0], col[1], col[2], a // 3))
            d.ellipse([x - r, y_line - r, x + r, y_line + r], fill=(col[0], col[1], col[2], a))
            top_y = y_line - 215 if idx % 2 == 0 else y_line + 55
            d.rounded_rectangle([x - 180, top_y, x + 180, top_y + 160], radius=12, fill=(22, 26, 36, int(230 * np_p)), outline=(col[0], col[1], col[2], a), width=2)
            d.text((x - 158, top_y + 16), yr, font=font(MONO_B, 22), fill=(col[0], col[1], col[2], a))
            d.text((x - 158, top_y + 48), title, font=font(SANS_B, 30), fill=(248, 250, 255, a))
            d.multiline_text((x - 158, top_y + 92), desc, font=font(SANS_R, 24), fill=(195, 205, 220, a), spacing=4)
        return im
    render_frames_to_mp4(os.path.join(out_dir, "mg_escalation_timeline.mp4"), int(5.0 * FPS), f2)

    # 3. Forensic Door Reconstruction
    bg3 = make_studio_bg((230, 58, 58))
    def f3(fi, p):
        im = bg3.copy()
        d = ImageDraw.Draw(im, "RGBA")
        d.text((140, 100), "PHYSICAL EVIDENCE  //  FORENSIC RECONSTRUCTION", font=font(MONO_B, 26), fill=(240, 80, 80, 255))
        d.text((140, 145), "Single Round Fired Through Closed, Deadbolted Metal Door", font=font(SANS_B, 48), fill=(248, 250, 255, 255))
        door_x = 960
        d.rounded_rectangle([160, 285, 915, 835], radius=12, fill=(24, 34, 52, 205), outline=(80, 140, 215, 160), width=2)
        d.rounded_rectangle([1005, 285, 1760, 835], radius=12, fill=(38, 24, 28, 205), outline=(220, 80, 80, 160), width=2)
        d.text((205, 315), "INSIDE APARTMENT", font=font(SANS_B, 32), fill=(130, 185, 250, 255))
        d.text((205, 365), "Susan Lorincz (Age 58)", font=font(SANS_B, 28), fill=(225, 232, 245, 240))
        d.multiline_text((205, 415), "• Armed with .380 caliber handgun\n• 911 already called — deputies en route\n• Windowless steel door locked inside", font=font(SANS_R, 26), fill=(190, 205, 225, 230), spacing=14)
        d.text((1050, 315), "OUTSIDE FRONT PORCH", font=font(SANS_B, 32), fill=(245, 120, 120, 255))
        d.text((1050, 365), "Ajike 'AJ' Owens (Age 35)", font=font(SANS_B, 28), fill=(240, 225, 225, 240))
        d.multiline_text((1050, 415), "• Unarmed mother of four children\n• Knocked on closed metal front door\n• 9-year-old son standing nearby", font=font(SANS_R, 26), fill=(225, 195, 195, 230), spacing=14)
        d.rectangle([door_x - 24, 268, door_x + 24, 852], fill=(140, 150, 168, 255), outline=(230, 238, 250, 255), width=3)
        d.rounded_rectangle([door_x - 108, 865, door_x + 108, 918], radius=8, fill=(235, 62, 62, 255))
        d.text((door_x - 86, 878), "DEADBOLTED", font=font(MONO_B, 26), fill=(255, 255, 255, 255))
        tp = ease_out((p - 0.28) / 0.35)
        if tp > 0.01:
            x0, x1 = 380, int(380 + (1500 - 380) * tp)
            y_shot = 665
            d.line([(x0, y_shot), (x1, y_shot)], fill=(255, 75, 65, 255), width=8)
            d.ellipse([x1 - 12, y_shot - 12, x1 + 12, y_shot + 12], fill=(255, 220, 90, 255))
            if tp > 0.55:
                d.ellipse([door_x - 32, y_shot - 32, door_x + 32, y_shot + 32], outline=(255, 225, 95, 235), width=4)
            d.text((390, 615), "SINGLE .380 CALIBER ROUND FIRED THROUGH CLOSED DOOR", font=font(MONO_B, 24), fill=(255, 220, 100, int(255 * tp)))
        ba = int(255 * ease_out((p - 0.55) / 0.25))
        if ba > 5:
            d.rounded_rectangle([205, 745, 875, 805], radius=8, fill=(38, 145, 95, ba))
            d.text((235, 760), "FINDING: ZERO PHYSICAL EVIDENCE OF FORCED ENTRY", font=font(SANS_B, 22), fill=(255, 255, 255, ba))
        return im
    render_frames_to_mp4(os.path.join(out_dir, "mg_door_forensics.mp4"), int(5.0 * FPS), f3)

    # Editorial Card Helper
    def build_editorial(out_name, source_tag, date_str, headline, body_lines, hl_idx, dur=4.5):
        def draw_f(fi, p):
            im = Image.new("RGB", (W, H), (16, 19, 25))
            d = ImageDraw.Draw(im, "RGBA")
            cx0, cy0, cx1, cy1 = 185, 115, 1735, 965
            d.rounded_rectangle([cx0 + 14, cy0 + 18, cx1 + 14, cy1 + 18], radius=10, fill=(0, 0, 0, 150))
            d.rounded_rectangle([cx0, cy0, cx1, cy1], radius=10, fill=(246, 243, 234, 255))
            d.rectangle([cx0, cy0, cx1, cy0 + 12], fill=(195, 38, 38, 255))
            d.text((cx0 + 68, cy0 + 46), source_tag, font=font(MONO_B, 24), fill=(180, 35, 35, 255))
            d.text((cx1 - 310, cy0 + 46), date_str, font=font(SANS_R, 24), fill=(95, 95, 102, 255))
            d.line([(cx0 + 68, cy0 + 92), (cx1 - 68, cy0 + 92)], fill=(35, 35, 40, 90), width=2)
            y = cy0 + 128
            for hl in headline:
                d.text((cx0 + 68, y), hl, font=font(SERIF_B, 52), fill=(20, 22, 26, 255))
                y += 66
            y += 32
            sweep = ease_in_out((p - 0.16) / 0.52)
            f_bd = font(SERIF_R, 34)
            for idx, line in enumerate(body_lines):
                if idx in hl_idx:
                    order = hl_idx.index(idx)
                    lp = ease_out((sweep * len(hl_idx)) - order)
                    if lp > 0.01:
                        bbox = d.textbbox((cx0 + 68, y), line, font=f_bd)
                        tw = bbox[2] - bbox[0]
                        d.rectangle([cx0 + 60, y - 4, cx0 + 68 + int((tw + 18) * lp), y + 46], fill=(255, 228, 72, 215))
                d.text((cx0 + 68, y), line, font=f_bd, fill=(32, 34, 38, 255))
                y += 60
            return smooth_zoom_frame(im, 1.0 + 0.045 * ease_in_out(p))
        render_frames_to_mp4(os.path.join(out_dir, out_name), int(dur * FPS), draw_f)

    # 4. Editorial 911 Card
    build_editorial(
        "mg_editorial_911_calls.mp4",
        "MARION COUNTY 911 DISPATCH & AFFIDAVIT RECORD", "JUNE 2, 2023",
        ["Minutes Before the Fatal Gunshot,", "Dispatcher Advised Staying Locked Inside"],
        [
            "Susan Lorincz placed an initial 911 call complaining about",
            "neighborhood children near her apartment patio.",
            "The dispatcher instructed her to remain inside and keep her",
            "doors locked while Marion County deputies responded.",
            "Moments later, she fired a .380 round through the closed door."
        ], [2, 3, 4], dur=4.5
    )

    # 5. Stand Your Ground Legal Breakdown
    bg5 = make_studio_bg((80, 130, 220))
    def f5(fi, p):
        im = bg5.copy()
        d = ImageDraw.Draw(im, "RGBA")
        d.text((140, 100), "FLORIDA STATUTE § 776.012  //  LEGAL STANDARD", font=font(MONO_B, 26), fill=(115, 175, 250, 255))
        d.text((140, 145), "Why 'Stand Your Ground' Delayed Arrest for 4 Days", font=font(SANS_B, 50), fill=(248, 250, 255, 255))
        a1 = int(255 * ease_out((p - 0.08) / 0.25))
        d.rounded_rectangle([140, 270, 910, 845], radius=14, fill=(25, 32, 46, int(235 * a1 / 255)), outline=(110, 165, 240, a1), width=2)
        d.text((185, 310), "DEFENSE CLAIM", font=font(SANS_B, 34), fill=(130, 190, 255, a1))
        d.multiline_text((185, 385), "• Invoked Florida's 'Stand Your\n  Ground' self-defense immunity\n\n• Alleged victim tried to break\n  down her apartment door\n\n• Claimed imminent fear for\n  her own life inside home", font=font(SANS_R, 28), fill=(220, 228, 240, a1), spacing=10)
        a2 = int(255 * ease_out((p - 0.32) / 0.25))
        d.rounded_rectangle([1010, 270, 1780, 845], radius=14, fill=(44, 22, 26, int(235 * a2 / 255)), outline=(235, 72, 72, a2), width=2)
        d.text((1055, 310), "INVESTIGATIVE EVIDENCE", font=font(SANS_B, 34), fill=(245, 95, 95, a2))
        d.multiline_text((1055, 385), "• Metal front door was closed\n  and deadbolted from inside\n\n• Victim was completely unarmed\n  outside on the front porch\n\n• Deputies were already en route\n  from Lorincz's first 911 call", font=font(SANS_R, 28), fill=(240, 222, 222, a2), spacing=10)
        return im
    render_frames_to_mp4(os.path.join(out_dir, "mg_stand_your_ground.mp4"), int(5.0 * FPS), f5)

    # 6. Editorial Sheriff Arrest Card
    build_editorial(
        "mg_editorial_sheriff_arrest.mp4",
        "MARION COUNTY SHERIFF'S OFFICE  //  OFFICIAL BRIEFING", "JUNE 6, 2023",
        ["Four Days After Fatal Shooting,", "Sheriff Announces Arrest of Susan Lorincz"],
        [
            "Following four days of witness interviews, forensic review,",
            "and legal evaluation of Florida's Stand Your Ground statute,",
            "Sheriff Billy Woods announced the shooting was not lawful",
            "self-defense — stating publicly: 'It was simply a killing.'",
            "Charges: Manslaughter with a Firearm, Culpable Negligence."
        ], [2, 3, 4], dur=4.5
    )

    # 7. Trial Verdict
    bg7 = make_studio_bg((225, 52, 52))
    def f7(fi, p):
        im = bg7.copy()
        d = ImageDraw.Draw(im, "RGBA")
        a1 = int(255 * ease_out(p / 0.22))
        d.text((160, 150), "MARION COUNTY CIRCUIT COURT  •  AUGUST 16, 2024", font=font(MONO_B, 28), fill=(245, 195, 85, a1))
        d.text((160, 210), "State of Florida v. Susan Louise Lorincz", font=font(SANS_B, 54), fill=(248, 250, 255, a1))
        d.line([(160, 305), (1760, 305)], fill=(255, 255, 255, 70), width=2)
        a2 = int(255 * ease_out((p - 0.18) / 0.22))
        d.text((160, 360), "JURY DELIBERATION TIME:  ~2.5 HOURS", font=font(MONO_B, 32), fill=(175, 205, 240, a2))
        vp = ease_out((p - 0.35) / 0.22)
        if vp > 0.02:
            va = int(255 * vp)
            d.rounded_rectangle([160, 470, 1760, 740], radius=16, fill=(185, 28, 28, int(235 * vp)), outline=(255, 215, 215, va), width=4)
            d.text((230, 515), "VERDICT: GUILTY", font=font(SANS_B, 92), fill=(255, 255, 255, va))
            d.text((235, 645), "MANSLAUGHTER WITH A FIREARM  (SELF-DEFENSE REJECTED)", font=font(SANS_B, 32), fill=(255, 225, 130, va))
        return im
    render_frames_to_mp4(os.path.join(out_dir, "mg_trial_verdict.mp4"), int(4.5 * FPS), f7)

    # 8. Sentencing 25 Years
    bg8 = make_studio_bg((235, 75, 55))
    def f8(fi, p):
        im = bg8.copy()
        d = ImageDraw.Draw(im, "RGBA")
        d.text((150, 115), "SENTENCING HEARING  •  NOVEMBER 25, 2024", font=font(MONO_B, 26), fill=(245, 185, 85, 255))
        d.text((150, 165), "Circuit Judge Robert Hodges Imposes Prison Term", font=font(SANS_B, 48), fill=(248, 250, 255, 255))
        cnt_p = ease_out((p - 0.08) / 0.42)
        years = int(round(25 * cnt_p))
        d.text((150, 285), f"{years} YEARS", font=font(SANS_B, 155), fill=(245, 78, 68, 255))
        d.text((155, 480), "FLORIDA STATE PRISON  (STATUTORY MAXIMUM: 30 YEARS)", font=font(MONO_B, 28), fill=(220, 228, 240, 240))
        bx0, bx1, by0, by1 = 155, 1755, 550, 588
        d.rounded_rectangle([bx0, by0, bx1, by1], radius=8, fill=(255, 255, 255, 35))
        fill_w = int((bx1 - bx0) * (25.0 / 30.0) * cnt_p)
        if fill_w > 12:
            d.rounded_rectangle([bx0, by0, bx0 + fill_w, by1], radius=8, fill=(235, 68, 58, 255))
        qa = int(255 * ease_out((p - 0.45) / 0.28))
        if qa > 5:
            d.rounded_rectangle([155, 650, 1755, 875], radius=12, fill=(22, 26, 36, int(235 * qa / 255)), outline=(245, 185, 85, qa), width=2)
            d.multiline_text((205, 690), '"The shooting was completely unnecessary —\n based more in anger than in fear."', font=font(SERIF_R, 36), fill=(250, 246, 235, qa), spacing=14)
            d.text((205, 810), "— CIRCUIT JUDGE ROBERT HODGES, MARION COUNTY, FLORIDA", font=font(MONO_B, 24), fill=(245, 190, 90, qa))
        return im
    render_frames_to_mp4(os.path.join(out_dir, "mg_sentencing_25yr.mp4"), int(5.0 * FPS), f8)

    # 9. Subject & Context Profile Card (Ajike "AJ" Owens vs Susan Lorincz)
    bg9 = make_studio_bg((70, 155, 225))
    def f9(fi, p):
        im = bg9.copy()
        d = ImageDraw.Draw(im, "RGBA")
        d.text((140, 100), "CASE PROFILE  //  QUAIL RUN APARTMENTS, OCALA FL", font=font(MONO_B, 26), fill=(120, 185, 250, 255))
        d.text((140, 145), "Two Neighbors Separated by a Single Grassy Lot", font=font(SANS_B, 52), fill=(248, 250, 255, 255))
        a1 = int(255 * ease_out((p - 0.08) / 0.25))
        d.rounded_rectangle([140, 275, 910, 825], radius=14, fill=(24, 34, 48, int(235 * a1 / 255)), outline=(110, 185, 245, a1), width=2)
        d.text((185, 315), "AJIKE 'AJ' OWENS", font=font(SANS_B, 38), fill=(135, 200, 255, a1))
        d.text((185, 368), "VICTIM  •  AGE 35", font=font(MONO_B, 24), fill=(245, 200, 90, a1))
        d.multiline_text((185, 425), "• Mother of four young children\n\n• Lived across the street in the\n  Quail Run residential complex\n\n• Walked over unarmed to confront\n  her neighbor after her son was\n  struck by a thrown roller skate", font=font(SANS_R, 28), fill=(220, 230, 242, a1), spacing=8)
        a2 = int(255 * ease_out((p - 0.30) / 0.25))
        d.rounded_rectangle([1010, 275, 1780, 825], radius=14, fill=(42, 24, 28, int(235 * a2 / 255)), outline=(235, 85, 85, a2), width=2)
        d.text((1055, 315), "SUSAN LOUISE LORINCZ", font=font(SANS_B, 38), fill=(245, 110, 110, a2))
        d.text((1055, 368), "DEFENDANT  •  AGE 58", font=font(MONO_B, 24), fill=(245, 200, 90, a2))
        d.multiline_text((1055, 425), "• Lived in ground-floor apartment\n  bordering the grassy common field\n\n• Documented 6 to 8 prior police\n  calls over neighborhood children\n\n• Legally purchased a .380 handgun\n  roughly one year before shooting", font=font(SANS_R, 28), fill=(238, 222, 222, a2), spacing=8)
        return im
    render_frames_to_mp4(os.path.join(out_dir, "mg_case_profiles.mp4"), int(5.0 * FPS), f9)

    # 10. Editorial National Scrutiny / 4-Day Delay Card
    build_editorial(
        "mg_editorial_four_day_delay.mp4",
        "MARION COUNTY PUBLIC SCRUTINY  //  JUNE 2–6, 2023", "JUNE 2023",
        ["No Immediate Arrest on the Night of the Shooting", "Sparks Protests and National Legal Debate"],
        [
            "When Marion County deputies did not book Susan Lorincz on the",
            "night of June 2, community vigils and protests grew rapidly.",
            "Sheriff Billy Woods explained that Florida's Stand Your Ground",
            "statute required detectives to disprove self-defense before",
            "making a lawful arrest — triggering a four-day investigation."
        ], [2, 3, 4], dur=4.5
    )

    # 11. Formal Charges Breakdown Card
    bg11 = make_studio_bg((235, 110, 55))
    charges = [
        ("COUNT 1", "Manslaughter with a Firearm", "First-Degree Felony  •  Up to 30 Years"),
        ("COUNT 2", "Culpable Negligence", "Reckless Disregard for Human Life"),
        ("COUNT 3", "Battery", "Throwing Roller Skate at 9-Year-Old Child"),
        ("COUNTS 4–5", "Two Counts of Assault", "Swinging Umbrella at Returning Children"),
    ]
    def f11(fi, p):
        im = bg11.copy()
        d = ImageDraw.Draw(im, "RGBA")
        d.text((150, 105), "FIFTH JUDICIAL CIRCUIT  //  JUNE 6, 2023 ARREST DOCKET", font=font(MONO_B, 26), fill=(245, 175, 80, 255))
        d.text((150, 150), "Charges Filed Against Susan Louise Lorincz", font=font(SANS_B, 52), fill=(248, 250, 255, 255))
        y = 285
        for idx, (cnt, name, sub) in enumerate(charges):
            cp = ease_out((p - idx * 0.14) / 0.28)
            if cp <= 0.02:
                y += 155
                continue
            a = int(255 * cp)
            shift = int((1.0 - cp) * 60)
            col = (235, 65, 60) if idx == 0 else (240, 155, 65)
            d.rounded_rectangle([150 + shift, y, 1760 + shift, y + 125], radius=12, fill=(22, 26, 36, int(235 * cp)), outline=(col[0], col[1], col[2], a), width=2)
            d.rounded_rectangle([180 + shift, y + 32, 395 + shift, y + 92], radius=8, fill=(col[0], col[1], col[2], a))
            d.text((205 + shift, y + 46), cnt, font=font(MONO_B, 26), fill=(255, 255, 255, a))
            d.text((435 + shift, y + 24), name, font=font(SANS_B, 36), fill=(248, 250, 255, a))
            d.text((435 + shift, y + 72), sub, font=font(SANS_R, 26), fill=(195, 208, 225, a))
            y += 155
        return im
    render_frames_to_mp4(os.path.join(out_dir, "mg_charges_breakdown.mp4"), int(5.0 * FPS), f11)

if __name__ == "__main__":
    build_all_graphics("/tmp/case_render/motion_graphics")
