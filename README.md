

# NEXA-GESTURE

### A Secure Multimodal AI Desktop Assistant — Face Authentication, Continuous Identity & Gaze Lock, Hand Gesture Control, and Hybrid Online/Offline Voice AI

**Created by [Karanveer Singh](https://github.com/Karanveer05)**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](#credit--license)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52?style=flat-square&logo=qt&logoColor=white)
![Vision](https://img.shields.io/badge/Vision-OpenCV%20%26%20MediaPipe-5C3EE8?style=flat-square&logo=opencv&logoColor=white)
![ONNX](https://img.shields.io/badge/Model-ArcFace%20ONNX-005CED?style=flat-square)
![Voice AI](https://img.shields.io/badge/Voice%20AI-Gemini%20Live%20%7C%20Whisper%20%7C%20Vosk-FF6F00?style=flat-square)
![Tests](https://img.shields.io/badge/Tests-633%20Passing-2EA44F?style=flat-square)
![Platform](https://img.shields.io/badge/OS-Windows%2010%2F11-0078D6?style=flat-square&logo=windows&logoColor=white)
##Table of contents
[About](#-about) 
-• [Features](#-features) 
-• [Screenshots](#-screenshots) 
-• [Quick Start](#-quick-start) 
• [Portable Installer](#-portable-installer-windows) 
• [Architecture](#️-system-architecture) 
• [Gestures](#️-gesture-reference) 
• [Tests](#-running-the-tests) 
• [Privacy](#-your-data--privacy) 
• [License](#-credit--license)

<br>

<img src="JARVIS-GESTURE/assets/screenshorts/Live Dashboard Controls.png" alt="NEXA-GESTURE Customize Gestures Dialog" width="760">

</div>

---

## 💡 About

**NEXA-GESTURE** is a secure multimodal desktop assistant for Windows that combines face sign-in with blink liveness, continuous identity and gaze monitoring, customizable one-hand and two-hand gestures, and a hybrid online/offline voice assistant with 46 built-in tools and plugins.

I built **NEXA-GESTURE** as my own project on top of my earlier *FaceGest Controller* and a voice assistant base, unifying face recognition, gesture automation, voice/chat control, and hardened administration under a single session and security layer on standard Windows laptop hardware (720p webcam + microphone, no GPU required).

---

## 🛠️ What NEXA-GESTURE Adds

| Addition | What it does |
| :--- | :--- |
| 🔒 **Face sign-in, liveness & identity lock** | Matches 512-d ArcFace embeddings (`cosine similarity >= 0.50`) with blink liveness relative to resting eyelids, then runs a background identity and gaze check every **~0.67 s** with 6 sensitivity levels (`0` Off to `5` Very Strict) that pause gestures on gaze-away or a stranger and release mouse/modifier keys. |
| 🖐️ **1- & 2-hand customizable gestures** | Supports cursor movement (EMA smoothing + dead zone), left/right pinch clicks, 3-finger drag & drop, thumb scroll, palm-swipe tab switching, pinch-to-zoom, system volume, screen brightness, window switching (`Alt+Tab`), media play/pause, and window minimize/maximize, with 7 remappable gestures and **Normal**, **Fast**, and **Turbo** cursor speeds saved per user. |
| 🎙️ **Hybrid online/offline voice & 46 tools** | Streams audio via the Gemini Live API with **46 built-in tools** (apps, files, web search, timers, notes, system settings, PDF/Word reader) and drop-in plugins, and falls back automatically to rule-based offline mode using Whisper or Vosk when offline or rate-limited. |
| 🛡️ **Shared session & safety gates** | Uses one session layer across the Gesture Hub and voice plugin so voice cannot start gestures without a face scan, disable the identity lock, or sign in an admin, while risky actions require an explicit UI button confirmation and reversible actions support undo. |
| 🖥️ **PyQt6 UI & hardened admin** | Replaces Tkinter windows with a PyQt6 **Gesture Hub**, **Admin Dashboard** (5 tabs, salted `scrypt` hashes, 5-attempt lockout, 60s e-mailed OTPs, forced first-login password reset, and 10-minute idle/hide auto sign-out), and **Assistant Window** with floating robot in synchronized light and dark themes. |
| ⚙️ **Resilient engineering & installer** | Uses 30 FPS Media Foundation camera capture with stall recovery, SQLite WAL mode with auto-recovery, a crash guard, **633 passing automated tests**, and a one-file Windows installer (`build_installer.py`) that excludes personal data. |

---

## ✨ Features

| | Feature | Description |
| :---: | :--- | :--- |
| 👤 | **Face sign-in & blink liveness** | ArcFace 512-d embeddings (`>= 0.50` similarity) plus frame-by-frame blink liveness judged relative to resting eyelids |
| 👁️ | **Continuous identity & gaze lock** | Re-checks identity, head pose, and gaze every **~0.67 s** across 6 sensitivity levels (*Off* to *Very Strict*) |
| 🖐️ | **1- & 2-hand gesture control** | Cursor, left/right pinch click, drag & drop, scroll, tab swipe, zoom, volume, brightness, `Alt+Tab`, play/pause, and min/max |
| 🎛️ | **Custom mapping & cursor speed** | Remap 7 compatible gestures per user and choose *Normal*, *Fast*, or *Turbo* cursor speed |
| 🎙️ | **Real-time online voice** | Low-latency streaming conversation over the Gemini Live API with 46 built-in tools and drop-in plugins |
| 📴 | **Offline speech & skills** | Local sentence segmentation with Whisper or Vosk speech recognition and offline rules for essential tasks |
| 🛡️ | **Unified session & safety rules** | Enforces identical security rules across UI and voice, with button-only confirmation for risky actions and undo support |
| 🖥️ | **PyQt6 Hub, Admin & Chat UI** | Synchronized light and dark themes across the Gesture Hub, Admin Dashboard, and assistant window with floating robot |
| 🗄️ | **SQLite & hardened admin** | Salted `scrypt` password hashing, lockout, 60s e-mailed OTPs, auto sign-out, and local SQLite logs (`users.db`) |
| 🧪 | **Automated tests & installer** | **633 passing tests** across 16 test files plus a portable one-file Windows installer |

---

## 📸 Screenshots

<table>
  <tr>
    <td align="center" width="50%"><img src="JARVIS-GESTURE/assets/screenshorts/Admin Dashboard.png" alt="Admin"><br><b>Admin Dashboard</b><br><sub>Admin controls all the user and also see the user activities add or delete user</sub></td>
    <td align="center" width="50%"><img src="JARVIS-GESTURE/assets/screenshorts/Admin Sign in.png" alt="Admin sign in "><br><b>Admin sign in </b><br><sub>Login page for admin via OTP  </sub></td>
  </tr>
  <tr>
    <td align="center"><img src="JARVIS-GESTURE/assets/screenshorts/Live Dashboard Controls.png" alt="User Dashboard" height="160"><br><b>User controls</b></td>
    <td align="center"><img src="JARVIS-GESTURE/assets/screenshorts/Face Sign-In Light.png" alt="User sign in " height="160"><br><b>User sign in </b><br><sub>only face Sign in possible in order to maintain security of passcode stolen</sub></td>
  </tr>
</table>

## ⚡ Quick Start

```bash
git clone https://github.com/Karanveer05/NEXA-GESTURE.git
cd NEXA-GESTURE
python -m venv venv
venv\Scripts ctivate
pip install -r requirements.txt
python main.py
```

1. Place `arcface.onnx`, `hand_landmarker.task`, and `face_landmarker.task` inside `models/` (and optional Whisper/Vosk offline speech models).
2. Configure `GEMINI_API_KEY` and optional SMTP settings via environment variables or a local `smtp_config.json` (never committed to Git).
3. Launch `python main.py`, sign in via the Gesture Hub with your face and a blink, and control your desktop with gestures or voice/chat.

---

## 📦 Portable Installer (Windows)

Build the single-file installer on Windows:

```bash
python portable/build_installer.py
```

The installer sets up the application for another Windows user without packing personal data such as API keys, chats, notes, lessons, routines, login vaults, or Git history.

---

## 🏗️ System Architecture

```text
+-----------------------------------------------------------------------+
|                      Presentation Layer (PyQt6)                       |
|   Gesture Hub (ui_gesture) | Admin Dashboard (ui_admin) | Chat UI     |
+-----------------------------------------------------------------------+
                                   |
                                   v
+-----------------------------------------------------------------------+
|                    Control Layer (Pure Python)                        |
|   GestureSession | AdminService | Plugin & Action Loaders | Confirm   |
+-----------------------------------------------------------------------+
                                   |
                                   v
+-----------------------------------------------------------------------+
|                            Engine Layer                               |
|  ArcFace + Blink | Identity & Gaze Lock | MediaPipe Hands | Voice AI  |
+-----------------------------------------------------------------------+
                                   |
                                   v
+-----------------------------------------------------------------------+
|                             Data Layer                                |
|   SQLite (users.db) | embeddings.npz | memory/*.json | ONNX / Tasks   |
+-----------------------------------------------------------------------+
```

---

## 🖐️ Gesture Reference

| Gesture | Default Action | Remappable |
| :--- | :--- | :---: |
| **Index Finger Up** | Move Mouse Cursor | No |
| **Thumb + Index Pinch** | Left Click | No |
| **Thumb + Middle Pinch** | Right Click | No |
| **Thumb + Index + Middle Hold (0.2s)** | Drag & Drop | No |
| **Thumb Up / Down** | Scroll | No |
| **Two-Hand Pinch Spread / Close** | Zoom In / Out | No |
| **One Open Palm Swipe** | Switch Browser Tab (`Ctrl+Tab`) | Yes |
| **Both Fists** | Play / Pause Media (`Space`) | Yes |
| **Both Open Palms Swipe** | Switch Window (`Alt+Tab`) | Yes |
| **Right Thumb + Pinky (Twice)** | Minimize Window | Yes |
| **Left Thumb + Pinky** | Maximize / Restore Window | Yes |
| **Left Index Finger Up / Down** | System Volume | Yes |
| **Right Index Finger Up / Down** | Screen Brightness | Yes |

---

## 🧪 Running the Tests

Run the automated test suite from the project root:

```bash
pytest tests/gesture/
```

| Metric | Measured Result |
| :--- | :--- |
| **Camera Capture Rate** | 30 FPS (Media Foundation) |
| **Identity & Gaze Lock Interval** | ~0.67 s (background thread) |
| **Gesture Hub Open Time** | 55 ms (mean) |
| **Admin Dashboard Open Time** | 71 ms (mean) |
| **Dashboard Tab Switch** | 7 ms (mean) |
| **Automated Test Suite** | 633 / 633 Passing |

---

## 🔒 Your Data & Privacy

* **Local Biometrics:** Enrolled face data is stored locally as 512-d embeddings in `face_db/embeddings.npz` rather than raw camera frames.
* **Local Database & Logs:** User records, login history, gesture sessions, and user preferences are stored locally in SQLite (`users.db`) with WAL mode and automatic recovery.
* **Voice & Network Boundaries:** Offline mode keeps speech and rule processing local; online mode streams audio to the Gemini Live API and uses SMTP only when sending admin OTPs. Never commit secrets, API keys, or `smtp_config.json` to Git.

---

## 📜 Credit & License

**Copyright © 2026 Karanveer Singh**

### Project Source Code — MIT License

```text
MIT License

Copyright (c) 2026 Karanveer Singh

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Third-Party Libraries, Models & Compliance Notes

| Component / Dependency | License / Terms | Notes |
| :--- | :--- | :--- |
| **Python Standard Library** | PSF License | `sqlite3`, `hashlib`, `hmac`, `secrets`, `smtplib`, etc. |
| **PyQt6** | GPL v3 / Riverbank Commercial | Verify GPL v3 obligations if distributing binaries/installers |
| **OpenCV (`opencv-python`)** | Apache 2.0 (check extras/contrib) | Computer vision & preview rendering |
| **MediaPipe** | Apache 2.0 | Hand and face landmark tasks |
| **ONNX Runtime (`onnxruntime`)** | MIT License | CPU inference runtime |
| **NumPy, PyAutoGUI, psutil, cryptography** | BSD / MIT / Apache-2.0 | Check each package's exact distribution metadata |
| **faster-whisper / Whisper & Vosk** | MIT / Apache 2.0 (verify model weights) | Offline speech recognition models and runtimes |
| **Google GenAI SDK & Gemini API** | Apache 2.0 (SDK) / Google API Terms | Subject to Google Gemini API terms and quotas |
| **Base / Reference Assistant Components** | Respective upstream license terms | Preserve original attribution notices where applicable |

> **Disclaimer:** Pre-trained model weights, third-party packages, and external APIs remain governed by their own licenses and terms. Review all dependency licenses before commercial distribution.

---

## 👤 Author

**Karanveer Singh** — Creator of **NEXA-GESTURE**

[![GitHub](https://img.shields.io/badge/GitHub-Karanveer05-181717?logo=github)](https://github.com/Karanveer05)

⭐ **If you find this project useful, please star the repository!**
