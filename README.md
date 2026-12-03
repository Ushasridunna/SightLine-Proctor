# SightLine Proctor (EyeSight Proctor) — Competitive Exam Anti-Cheating & Webcam Proctoring System

![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688)
![SQLAlchemy 2.0](https://img.shields.io/badge/SQLAlchemy-2.0-orange)
![WebSockets](https://img.shields.io/badge/Realtime-WebSockets-purple)
[![CI](https://github.com/Ushasridunna/SightLine-Proctor/actions/workflows/ci.yml/badge.svg)](https://github.com/Ushasridunna/SightLine-Proctor/actions/workflows/ci.yml)

**EyeSight Proctor** is an end-to-end online examination and automated AI/computer-vision proctoring platform engineered for high-stakes competitive assessments. It prevents **mass copying**, **screen/photo leaks**, **impersonation**, **secondary device usage**, and **external helper intrusions** using real-time webcam tracking, biometric baseline matching, microphone disturbance analysis, browser lockdown guards, and a live Proctor Command Center.

---

## System Architecture

```mermaid
flowchart LR
    subgraph Client ["Candidate Browser (HTML/CSS/JS)"]
        CAM["Webcam + Mic Stream"] --> ET["Eye & Gaze Line Tracker\n+ COCO-SSD / Pixel Heuristics"]
        CAM --> AUD["Audio Disturbance\nMonitor (RMS)"]
        BG["Browser Guards\n(Fullscreen, Tab/App Switch,\nSplit-Screen, Virtual Cam)"]
        WM["Anti-Leak Forensic\nWatermark + Shuffled Exam"]
    end

    subgraph Backend ["FastAPI Backend (Python 3.12+)"]
        API["REST API\n(Exams, Sessions, Proctor)"]
        VIS["Vision & Biometric Analyzer\n(Pillow + NumPy + Optional OpenCV)"]
        RISK["Integrity & Risk Engine\n(Auto-Lock @ Risk 100)"]
        WS["WebSocket Hub\n(/ws/proctor & /ws/session)"]
        DB[("SQLite / SQLAlchemy 2.0\n+ Snapshot Evidence")]
    end

    ET -- "JPEG Frames + Events" --> API
    AUD -- "AUDIO_DISTURBANCE" --> API
    BG -- "Lockdown Events" --> API
    API --> VIS --> RISK --> DB
    RISK --> WS
    WS -- "Live Alerts / Remote Lock" --> Client
    WS -- "Live Telemetry Stream" --> PC["Proctor Command Center\n(/proctor)"]
    API -- "Forensic Audit JSON" --> PC
```

---

## Anti-Mass-Copying & Proctoring Capabilities

| Threat Vector | Detection & Countermeasure | Event Logged |
| :--- | :--- | :--- |
| **Mass Copying / Answer Sharing** | Per-candidate randomized question sequence + per-question shuffled options (graded canonically on server) | Session Audit Trail |
| **Mobile Camera Photo Leaks** | Diagonal repeating forensic watermark (`Candidate Name • Session ID`) across every question card | Visual Deterrence |
| **Seat Swap / Impersonation** | Biometric face-region RGB/luminance histogram baseline lock (`identity_similarity` cosine check) | `FACE_MISMATCH` |
| **Looking Away / Side Distractions** | Live eye circles, inter-ocular line, gaze vector lines, Gaze Radar reticle + blinking red/amber alert & beep | `GAZE_AWAY`, `EYE_DISTRACTION` |
| **Phones, Books & Materials** | Bright screen/page glare detector outside face box + optional browser COCO-SSD (`cell phone`, `book`, `laptop`) | `PHONE_OR_MATERIAL_DETECTED` |
| **Helper / Second Person** | Multi-face horizontal cluster detector + background intrusion movement detector outside safe body box | `MULTIPLE_FACES`, `PERSON_INTRUSION` |
| **Voice / Whispering Help** | Web Audio `AnalyserNode` RMS noise monitor with live **Room Audio** meter bar | `AUDIO_DISTURBANCE` |
| **App / Tab Switching** | `visibilitychange`, `window.blur`, fullscreen enforcement, copy/paste & DevTools shortcut blocking | `TAB_SWITCH`, `APP_SWITCH`, `FULLSCREEN_EXIT` |
| **Spoofed Webcam / Multi-Screen** | Virtual camera label detection (`OBS`, `ManyCam`, etc.) + `screen.isExtended` / split-screen resize guard | `VIRTUAL_CAMERA_DETECTED`, `SPLIT_SCREEN_OR_MULTI_MONITOR` |
| **Repeat Offenders** | Dynamic risk score (0–100) with **auto-lock termination** at 0% integrity (`risk_score == 100`) | `AUTO_TERMINATED_CRITICAL_RISK` |

---

## Project Structure

```text
app/
  config.py               # Thresholds, data directory, and proctor passcode settings
  database.py             # SQLAlchemy 2.0 setup & seeded competitive assessments
  main.py                 # FastAPI app, static mounts, lifespan, HTML routes
  models.py               # Exam, Question, ExamSession (shuffle maps), Answer, ProctoringEvent, FrameSnapshot
  schemas.py              # Pydantic v2 request/response schemas
  security.py             # HMAC-SHA256 signed tokens for students & proctors
  routers/
    exams.py              # Exam catalog & proctor exam authoring
    sessions.py           # Shuffled session start, answer auto-save, submission
    proctoring.py         # Frame vision analysis, event logging, auto-lock, WebSockets
    proctor.py            # Command Center APIs + Forensic JSON Report export
  services/
    grading.py            # Canonical answer grading across per-candidate option permutations
    integrity.py          # Weighted violation policy & risk scoring
    vision.py             # Face/eye localization, gaze vector, glare, intrusion, biometric similarity
    ws_manager.py         # Bidirectional WebSocket broadcast manager
frontend/
  index.html              # Candidate check-in & live eye-tracking camera test
  exam.html               # Watermarked exam workspace with gaze radar, audio meter & blinking alerts
  proctor.html            # Proctor Command Center with violation analytics & forensic export
  css/styles.css
  js/{api,eye_tracker,index,exam,proctor}.js
tests/
  test_proctoring_api.py  # End-to-end ASGI + WebSocket integration suite
```

---

## Quickstart (Run Locally)

> **Note:** GitHub hosts source code only. To open the web portals below, start the FastAPI server locally first.

### 1. Clone & Install
```bash
git clone https://github.com/Ushasridunna/SightLine-Proctor.git
cd SightLine-Proctor
pip install -r requirements.txt
```

### 2. Start the Local Server
```bash
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### 3. Open Local Portals (once server is running)
- **Candidate Exam Portal:** `http://127.0.0.1:8000/`
- **Proctor Command Center:** `http://127.0.0.1:8000/proctor` (default passcode: `proctor123`, configurable via `PROCTOR_PASSCODE`)
- **OpenAPI / Swagger Docs:** `http://127.0.0.1:8000/docs`

### 4. Run the Automated Test Suite
```bash
python -m unittest discover -s tests -v
```

---

## Cloud Deployment (Public Live Link)

This repository includes ready-to-use deployment files so you can publish a permanent live HTTPS URL (required by browsers for webcam `getUserMedia()` on non-localhost domains):

- **Render (Free Blueprint):** Connect `Ushasridunna/SightLine-Proctor` in [Render](https://render.com/) -> **New Blueprint** (uses [`render.yaml`](render.yaml) automatically).
- **Docker:**
  ```bash
  docker build -t sightline-proctor .
  docker run -p 8000:8000 -e PROCTOR_PASSCODE=proctor123 sightline-proctor
  ```
