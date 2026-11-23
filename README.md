<div align="center">

# NEXA-GESTURE

**Secure Multimodal AI Desktop Assistant — Face Authentication, Continuous Identity & Gaze Lock, Hand Gesture Control, and Hybrid Online/Offline Voice AI**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52?style=for-the-badge&logo=qt&logoColor=white)](https://riverbankcomputing.com/software/pyqt/)
[![OpenCV](https://img.shields.io/badge/Vision-OpenCV%20%26%20MediaPipe-5C3EE8?style=for-the-badge&logo=opencv&logoColor=white)](https://opencv.org/)
[![ONNX](https://img.shields.io/badge/Inference-ArcFace%20ONNX-005CED?style=for-the-badge&logo=onnx&logoColor=white)](https://onnxruntime.ai/)
[![Gemini](https://img.shields.io/badge/AI-Gemini%20Live%20%7C%20Whisper%20%7C%20Vosk-FF6F00?style=for-the-badge&logo=google&logoColor=white)](https://ai.google.dev/)
[![Tests](https://img.shields.io/badge/Tests-633%20Passing-2EA44F?style=for-the-badge&logo=pytest&logoColor=white)](#testing--benchmarks)
[![Platform](https://img.shields.io/badge/OS-Windows%2010%2F11-0078D6?style=for-the-badge&logo=windows&logoColor=white)](#installation--setup)

[Features](#key-features) • [Screenshots](#application-gallery) • [Architecture](#system-architecture) • [Gestures](#gesture-reference) • [Installation](#installation--setup) • [Benchmarks](#testing--benchmarks)

<br>

<img src="assets/screenshots/gesture_hub_dashboard_light.png" alt="NEXA-GESTURE Overview" width="88%">

</div>

---

## Overview

**NEXA-GESTURE** unifies biometric sign-in, touchless 1- and 2-hand desktop control, and a conversational AI voice assistant into a single desktop application running on standard Windows laptop hardware (720p webcam + microphone, no GPU required)[cite: 2].

Unlike conventional tools that check identity only at login or separate voice assistants from OS security, NEXA-GESTURE enforces a **shared session and security layer** across both the GUI and voice/chat interfaces[cite: 2]. After ArcFace face sign-in and blink liveness verification, a background **Identity & Gaze Lock** continuously validates user presence (~0.67 s interval) while hand gestures are active[cite: 2].

---

## Key Features

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>1. Continuous Biometric Security</h3>
      <ul>
        <li><b>ArcFace Face Login:</b> 512-d normalized embeddings via ONNX Runtime (<code>cosine similarity >= 0.50</code>)[cite: 2].</li>
        <li><b>Adaptive Blink Liveness:</b> Frame-level eyelid tracking calibrated to each user's resting baseline to block photos and screens[cite: 2].</li>
        <li><b>~0.67s Identity & Gaze Lock:</b> Continuously verifies identity, head yaw/pitch, and eye gaze in the background, releasing mouse/keys immediately if a stranger appears or the user looks away[cite: 2].</li>
        <li><b>6 Sensitivity Levels (0–5):</b> Configurable from <i>Off</i> (stranger-only) to <i>Very Strict</i> (instant pause)[cite: 2].</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <h3>2. Customizable 1- & 2-Hand Gestures</h3>
      <ul>
        <li><b>1-Hand Control:</b> Smooth cursor movement (EMA smoothing + dead zone), left/right pinch clicks, 3-finger drag & drop, thumb scroll, and palm-swipe tab switching[cite: 2].</li>
        <li><b>2-Hand Control:</b> Pinch-to-zoom, system volume, screen brightness, window switching (<code>Alt+Tab</code>), media play/pause, and window minimize/maximize[cite: 2].</li>
        <li><b>Per-User Profiles:</b> Remap 7 compatible gestures and switch cursor speed between <b>Normal</b>, <b>Fast</b>, and <b>Turbo</b>[cite: 2].</li>
      </ul>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>3. Hybrid Online & Offline Voice AI</h3>
      <ul>
        <li><b>Online (Gemini Live API):</b> Low-latency 16 kHz / 24 kHz conversational audio with <b>46 built-in tools</b> (apps, files, web search, timers, notes, system settings, PDF/Word reader) and drop-in plugins[cite: 2].</li>
        <li><b>Offline Fallback (Whisper / Vosk):</b> Automatic local fallback with voice-activity sentence segmentation and rule-based skills when offline[cite: 2].</li>
        <li><b>Safe Voice Control:</b> Control gestures by voice under strict session rules—voice can never skip face login or disable the identity lock[cite: 2].</li>
        <li><b>Confirm & Undo Gates:</b> Destructive actions require an explicit UI button click; reversible actions support instant undo[cite: 2].</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <h3>4. Modern PyQt6 UI & Hardened Admin</h3>
      <ul>
        <li><b>Synchronized Light & Dark Themes:</b> Frameless rounded cards across the <b>Gesture Hub</b>, <b>Admin Dashboard</b>, and <b>Assistant Window</b>[cite: 2].</li>
        <li><b>Multi-Factor Admin Auth:</b> Salted <code>scrypt</code> password hashes, 5-attempt lockout (5 min), 60-second e-mailed 6-digit OTPs, forced first-login password reset, and 10-minute idle auto-sign-out[cite: 2].</li>
        <li><b>Resilient Engineering:</b> 30 FPS Media Foundation camera capture with automatic stall recovery, SQLite WAL auto-recovery, global crash guard, and a one-file Windows installer[cite: 2].</li>
      </ul>
    </td>
  </tr>
</table>

---

## Application Gallery

> **Note:** Create an `assets/screenshots/` folder in your repository and place your UI captures using the filenames below.

### Gesture Hub (Face Sign-In, Dashboard & Customization)

| Face Sign-In (Light & Dark) | Live Dashboard & Controls | Customize Gestures Dialog |
| :---: | :---: | :---:
