# Case → Final Video Cloud Automation

Zero-local-bandwidth, end-to-end YouTube true-crime bodycam documentary pipeline running on **GitHub Actions (`ubuntu-latest`)** directly from **Google Drive → Cloud Render → Google Drive**.

## Architecture
1. **Stage A — Cloud Ingest & Audit (`.github/workflows/case_ingest_audit.yml`)**
   - Downloads raw Axon Body 3 / Fleet 3 files directly from Google Drive onto the cloud runner.
   - Transcribes every clip with `faster-whisper` (`tiny.en`, `int8`, VAD) and generates timestamped 16-frame contact sheets for visual QA & zero-gore verification.
2. **Stage B — Footage-Aware Script (`cases/<case_slug>/script_10min.json`)**
   - Combines SSOT verified facts (`SSOT_case_dossier.md`), non-linear investigative narration beats, curated raw live bodycam dialogue moments (`type: "bwc_clip"`), and bespoke animated motion graphics.
3. **Stage C — Cloud Render & Drive Delivery (`.github/workflows/case_render_final.yml`)**
   - Synthesizes **Kokoro-82M `am_michael` (`speed=0.98`)** broadcast-mastered voiceover + solid-black ASS/SRT subtitles (`BorderStyle=3`, speaker-coded live BWC captions).
   - Renders 11 bespoke 1080p30 animated motion graphics (`bf=0`, smooth subpixel `cv2.warpAffine` zoom on sweeping-highlighter editorial cards).
   - Mixes CC-BY orchestral documentary tracks + 11 synthesized studio SFX + live raw bodycam audio with envelope-following sidechain ducking (`-14 LUFS`).
   - Assembles frame-exact, zero-jitter (`bf=0`, `g=30`, `-video_track_timescale 30000`) 1080p30 master MP4, runs PTS/loudness/16-frame QA, generates a 1280x720 thumbnail, and uploads all deliverables to Google Drive (`BODYCAM AUTOMATION / AI Sample Videos / <Case Folder>`).
