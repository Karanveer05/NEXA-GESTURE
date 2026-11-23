# NEXA-GESTURE – integration report

How the **Secure Gesture Control System** was combined with **NEXA-LV**, what was built, how it was verified, and what is still open.

## 1. Goal
Combine the two projects into one product and give the gesture side the look and feel of NEXA-LV (floating robot, glassy chat window, pill buttons, light/dark themes).

## 2. Decisions
| Question | Decision | Reason |
|---|---|---|
| Which project is the host? | **NEXA-LV** | It already has the UI, voice, plugin system and 46 tools; the gesture app is a self-contained feature. |
| Where is the code? | New folder `NEXA-GESTURE`; both originals untouched | No risk to either project; easy to compare. |
| UI toolkit | **PyQt6** (Nexa's) instead of Tkinter | Same toolkit = same palette (`ui_chat.P`), theme switch, helpers and look. |
| First version | Gesture plugin + Gesture Hub (sign-in, dashboard) | Delivers the visible result first; admin screens come next. |

## 3. Architecture
```
NEXA-GESTURE/
├── main.py, ui.py, ui_chat.py …     NEXA-LV (only 2 files touched: ui.py, ui_chat.py)
├── ui_gesture.py                    NEW  Gesture Hub window (Qt, Nexa style)
├── plugins/gesture_control.py       NEW  voice / chat control, auto-discovered by Nexa's plugin loader
└── gesture_suite/                   NEW  our code as a package (no Qt inside)
    ├── session.py                   who is signed in, start/stop, saved settings – ONE set of rules for Hub and voice
    ├── gesture_engine / _actions / _classifier / _config
    ├── face_auth / face_lock / face_gaze      face login + blink liveness + continuous identity/gaze lock
    └── database / otp / app_config            accounts, lockout, scrypt hashes, logging
```
**Why a `session` layer:** the window and the voice plugin both call it, so security rules cannot drift apart. Voice can never start gestures without a face sign-in, and cannot switch the identity lock off.

## 4. Changes to NEXA-LV (kept deliberately small)
| File | Change |
|---|---|
| `ui_chat.py` | 🖐 button in the left rail; *Gesture control* in the robot's right-click menu; `open_gesture_hub()` / `hide_gesture_hub()` (thread-safe, via a Qt signal); hub rebuilt when the theme changes; `quit()` stops gestures first (releases keys, mouse, camera). |
| `ui.py` | Two pass-through methods so plugins can open/hide the hub. |
| `requirements.txt` | `numpy<2` (mediapipe needs it), plus mediapipe, onnxruntime, platformdirs, screen-brightness-control. |
| `readme.md`, `.gitignore` | New section with credit to FatihMakes; ignore databases/secrets. |

Not copied on purpose: `config/api_keys.json` (your Gemini key), saved chats/memory, git history, installer exe.

## 5. UI work (what the Hub looks like)
- **Sign-in page:** big face-scan button, blink instruction, "voice can't skip this" notice.
- **Dashboard:** profile card with Start/Stop, **Identity lock** switch, **Eye sensitivity** slider 0–5 with a plain-language explanation of the selected level, *Customize* sheet (7 gestures → compatible actions), and a **scrollable gesture reference** that shows what each gesture does *for this user right now* (changed ones are tagged "custom"). This also resolves the earlier "reference list is cut off" issue.
- Same palette, fonts, shadows and radius as the chat window; light and dark verified by rendering screenshots.

## 6. Verification
| Check | Result |
|---|---|
| Gesture + face + security tests moved into the package | 112 / 112 pass |
| New: `session` rules (sign-in, lockout of voice, persistence, live settings) | 37 pass |
| New: plugin – incl. **Nexa's real plugin loader accepts it**, voice cannot bypass sign-in, identity lock cannot be disabled by voice | 12 pass |
| New: Hub – pages, scan success/failure, start/stop, slider/switch persistence, customize save/cancel, camera error, voice-started state, hook into the real `ChatController`, theme rebuild | 17 pass (and 4 fail when the code is deliberately broken) |
| **Total gesture tests** | **178 pass** |
| NEXA-LV's own scripts after my edits (with a temporary dummy config) | ui_chat 156/156, tools 146/146, offline 124/124, self-improve 61/61 |
| `python main.py` headless | starts and keeps running, no errors |
| Rendered screenshots (light/dark, sign-in, dashboard, customize sheet, rail button) | reviewed visually |

## 7. Not done / limitations
- The e-mail OTP can only be tested with real SMTP settings; the tests use a recorder instead. Enrolling a face from the admin window opens the camera exactly like the original tool (not exercised end-to-end here).
- The real **face scan through the Hub** and the **voice path through Gemini** were not run end-to-end (need a person at the camera, an API key and a microphone). They were verified with fakes/unit tests; the engine, face lock and gaze analysis were run on the webcam earlier in the original project.
- You must **enter your Gemini key again** on first start (the key file was not copied).
- The webcam can serve only one program: while gestures run, NEXA's own camera/vision tool cannot open it (and vice-versa).
- Gestures are **Windows-only**; NEXA-LV itself is cross-platform.
- NEXA-LV is **CC BY-NC 4.0**: keep the attribution to FatihMakes; no commercial use.

## 8. Suggested next phases
1. ~~Admin area in the same style~~ — done, see section 10.
2. A small "gesture running" chip on the robot, and showing gesture state in the chat status pill.
3. Voice shortcuts for custom mappings ("set both fists to mute") with Nexa's confirmation gate.
4. Installer: add `gesture_suite/`, model files and the new requirements to `portable/build_installer.py`'s allow-list.

## 9. Post-release fix – blink liveness too strict
Same fix as in the original project (see `UPGRADE_REPORT.md` there): the blink check is now relative to the user's own resting eyelid level and runs on every frame. Verified with a real webcam face login (accepted in 8.7 s) and 186 gesture tests. `gesture_tuning.json` → `{"LIVENESS_REQUIRED": false}` disables the blink check if ever needed.

## 10. Admin dashboard (added)
**Where:** 🛡 button in the chat window's rail, *Admin dashboard* in the robot's right-click menu, or *"open the admin dashboard"* by voice (the voice action only opens the window).

| Part | File | Notes |
|---|---|---|
| Rules (no Qt) | `gesture_suite/admin_service.py`, `validation.py` | Strict ladder: password → OTP → forced change. Every data action refuses unless fully signed in. |
| Window | `ui_admin.py` | Sign-in, OTP (60 s countdown, resend cooldown), forced password change, forgot password, five tabs. Slow calls run on worker threads. Themed confirm/notice sheets instead of grey message boxes. |
| Shared UI parts | `ui_kit.py` | Window shell, cards, tables, switch, sheets. The Gesture Hub was moved onto it. |

**Security behaviour:** lockout after 5 wrong passwords (5 min); OTP 60 s / 5 guesses / 15 s resend cooldown; the OTP is never shown on screen for a real admin when e-mail fails (only in developer mode or on a fresh install with the placeholder address); "Forgot password" answers identically for existing and unknown IDs; passwords must be ≥ 8 characters with letters and digits; the window **signs the admin out whenever it is hidden and after 10 minutes idle**; tables are emptied on sign-out.

**Found while testing:** after Activate/Deactivate the table reloaded and lost your selection — fixed (selection is kept).

**Verified:** 34 service tests + 25 window tests (typed into fields and clicked buttons: wrong password/OTP, full sign-in, first-run forced change, forgot password, add/search/deactivate/delete with confirmation, reset passcode, history, usage, settings, idle lock, sign-out on hide, hook into Nexa and theme rebuild); real-screen captures of every tab in light and dark. **248 gesture tests pass** in total; NEXA-LV's own UI test script still passes.

## 11. Music: "play Blood song by Amrit Ravi" (added)
**Why it failed:** (1) Nexa was in offline mode (no Gemini key in the new copy) and its offline skills had no "play a song" ability, so it answered "that needs the internet"; (2) the existing Spotify tool only *opens* a track's page - with the Microsoft-Store Spotify it never starts playing; (3) `yt-dlp`, which Nexa's own video player needs, is not installed on this PC.

**What was added**
| Part | File | Notes |
|---|---|---|
| `play_music` tool | `actions/music.py` | YouTube search read with the standard library (no key, no extra package); fuzzy ranking; opens the video; **verifies sound via the Windows audio meter** and, if the browser blocked autoplay, presses YouTube's play key and then clicks the player. Honest wording: "Playing" only when sound was heard. |
| Offline skill | `core/offline_skills.py` | "play <song> [by <artist>]" works with only the internet; vague requests keep the old behaviour. |
| Tool routing | `actions/spotify.py` description | Spotify tool is now for pause/next/what's playing and "on Spotify" requests; plain "play <song>" goes to `play_music`. |
| Nexa test updated | `tests/test_offline.py` | Its old assertion expected offline mode to refuse songs; it now checks both cases (internet up -> music tool, no internet -> refusal). The test stub also intercepts the music tool so tests never open a browser. |

**Found while testing:** the first live run opened the video but it stayed paused (Brave blocked autoplay) - the audio meter showed a silent Brave session. After the fix the tool pressed play and the meter read a real signal (0.137). Two of my own test runs also briefly called the real tool before the stub was added - fixed.

**Verified:** 63 music tests (parsing, ranking against the real YouTube results, browser/Spotify fallbacks, the key/click ladder, safety: no key presses unless the YouTube window was focused) - 313 gesture + music tests in total; Nexa's own suites still pass (offline 126, tools 146, UI 156, self-improve 61); live run on this PC confirmed audible playback.

## 12. More tools for Nexa ("make it bigger") — seven added (plus `play_music`), 46 built-in tools now
Nexa started with 38 built-in tools; gaps found: no encyclopedia/dictionary, no world clock, no date arithmetic, no page reader, no spending tracker, no one-call PC health, and the offline assistant could do none of the web-based ones. Added (all auto-discovered by `core/action_loader.py`):

| Tool | File | Notes |
|---|---|---|
| `wikipedia` | `actions/wikipedia.py` | opensearch → REST summary; handles disambiguation pages, languages (validated), sentence count |
| `dictionary` | `actions/dictionary.py` | Wiktionary REST first (fast), dictionaryapi.dev as fallback; "not found" vs "unreachable" told apart |
| `world_clock` | `actions/world_clock.py` | ~150 cities/regions + abbreviations + any IANA zone; DST-correct; time conversion across midnight |
| `date_math` | `actions/date_math.py` | days until/since, weekday, add/diff, age + next birthday; day-first dates; no year = next occurrence |
| `web_reader` | `actions/web_reader.py` + `actions/_net.py` | readable page text; **SSRF-safe** (blocks localhost/private/link-local, non-http, credentials in URLs, redirects to private hosts); output labelled as untrusted (prompt-injection guard) |
| `expenses` | `actions/expenses.py` | add/list/summary/delete, auto-categories, periods, atomic writes, corrupt-file recovery |
| `pc_health` | `actions/pc_health.py` | CPU/RAM/disk/battery/uptime/top programs + plain-language warnings |
| offline routing | `core/offline_skills.py` | `_knowledge` skill maps natural phrases to the tools; internet-dependent ones step aside when offline; money conversion uses the calculator's live rates when online |

**Bugs found by testing and fixed:** (1) my first web-page filter matched CSS class substrings and deleted Wikipedia's whole `<body>` — now token-based and never applied to html/body/main/article; (2) a regex I wrote contained literal backspace characters (my command layer ate the backslashes) so amounts like "1,200" were not understood — fixed and the test now covers it; (3) "what day is it in 3 days" was hijacked by the new weekday phrase and broke one of Nexa's own tests — the new skill now steps aside; (4) an unknown word was reported as "couldn't reach the dictionary"; (5) `dictionaryapi.dev` timed out in practice, so Wiktionary became the primary source.

**Verified:** 169 tests for the new tools (parsing, ranking, DST, leap days, month-ends, SSRF blocking incl. DNS-rebinding style hosts and redirects, prompt-injection labelling, atomic saves, corrupt files, routing, "not hijacked" phrases) — **484 gesture/tools tests** in total; Nexa's own suites pass (offline 127, tools 146, UI 156, self-improve 61; the old offline test for "play a song"/"money" was updated because that behaviour intentionally changed). Live run of 13 spoken phrases through the real offline assistant with real internet.

## 13. "Unable to read PDF and Word files" — fixed
**What was really wrong (found by testing the user's own files):**
1. **PDFs could not be read at all:** the tool needed `pdfplumber` or `PyPDF2`; neither is installed on this PC, and the code silently returned nothing ("Could not extract text"). PyMuPDF *is* installed and reads both PDFs in 0.1 s — the tool just never used it.
2. **The Word file *was* summarised, but the user never saw it:** the answer was written to `…_summarize.txt` beside the file and the model got only a 400-character stub; nothing was displayed in the chat, so it looked like Nexa ignored the request.
3. **The Word reader skipped tables and the end of the document:** the report has 12 tables (110 rows, ~7,800 characters) that were ignored, and only the first 40,000 of ~48,000 characters were used.

**Fixes:** `actions/_docread.py` (multi-backend PDF reader + OCR fallback, complete Word reader, content-based file-type detection, chunked summarising) and `actions/file_processor.py` (answers go to the chat via `player.show_content`, long answers are saved *and* returned in full, any question about a document is answered, `key_points` action added).

**Verified:** 44 new tests on generated PDFs/DOCX (document order, tables, merged cells, headers, text boxes, XML fallback, legacy `.doc`, damaged/empty/renamed files, password-protected and scanned PDFs, OCR limits, missing libraries, chunking, how answers are delivered, a broken UI not breaking the answer) — **528 gesture/tools tests** in total; Nexa's own suites pass. On the real files (AI call recorded): Word report 48,498 characters sent incl. tables (was ≈40,000 without), both PDFs read (was: failed), card shown in the chat each time.

**Bugs the tests caught:** one blank page in a text PDF wrongly triggered slow OCR (now only when ≥ half the pages are scans). **Not verified:** the real Gemini call (no API key is available to the tests) and Nexa's spoken reply — the chat card does not depend on it.

## 14. Camera robustness and performance

- **Frame rate:** camera opened through Media Foundation first (30 fps here, DirectShow gave ~17 fps); a reader thread keeps only the newest frame, so processing never lags behind.
- **Never silently dies:** the engine detects a stalled camera, re-opens it (at most 3 times), reports errors in the Hub and always frees the camera; Esc / closing the camera window ends it cleanly.
- **Idle throttle:** with no hand in view the hand model runs on every 2nd/3rd frame (about half the CPU); a hand brings the full rate back at once.
- **Crash guard:** an unhandled error inside a Qt slot or thread is logged to `crash.log` instead of aborting the program. Start/Stop run in worker threads, so the window never freezes.
- **Database:** WAL mode, busy time-out, automatic recovery of a corrupt `users.db`.
- **Dark rooms:** very dim camera images are brightened (gamma, ~0.3 ms) before face/hand detection, which fixes "Show your face" when the room is dark.
- **No "???" on the camera window:** OpenCV cannot draw characters such as an ellipsis or dash; all on-screen text is now plain ASCII.
- **Camera sharing:** Nexa's own camera features (screen/camera analysis, preview) refuse politely while gesture control owns the camera.
- Tests: `tests/gesture` (597 tests, includes fake cameras, stalls, fuzzing and UI hammering).
