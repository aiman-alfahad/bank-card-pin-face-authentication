# Changelog

## 1.3.0 (2026-12-27)

Real-browser test on a Windows PC without a usable GPU (Chrome, engine `cpu`, 0.3-0.4 analysed
frames/s): the genuine customer, enrolled from his own photo, was rejected 3 times
(distances 0.572, 0.636, 0.541 at tolerance 0.50) and his card was blocked. Three causes, all fixed:

* **Too slow without a GPU.** The plain-JavaScript `cpu` engine needs ~5 s per frame for detector +
  landmarks + descriptor. Now the engine order is WebGL (real GPU) -> **WebAssembly with SIMD**
  -> cpu. The WebAssembly binaries of TensorFlow.js 4.22.0 (`tfjs-backend-wasm.wasm`,
  `tfjs-backend-wasm-simd.wasm`, Apache-2.0) are vendored in `docs/vendor`; WebGL is skipped when the
  browser only has a software renderer (SwiftShader, llvmpipe). Measured in Node on the same
  bundle (640x480 frame): cpu 5123 ms vs wasm 107 ms per full frame (tiny 320 + landmarks +
  descriptor); tiny detector alone 3242 vs 59 ms. When the engine is still slow, the detector
  input drops to 224 px and the descriptor is computed only until the face is matched (then only the
  cheaper landmarks, for the eyes) and once more to confirm. A yellow note at the ATM explains how to
  turn on graphics acceleration in Chrome when the `cpu` engine is in use.
* **Enrolment and ATM crops did not match.** Photo enrolment used SSD MobileNet, the ATM the tiny
  detector. Now photos are enrolled with the **same tiny detector** (SSD only as a fallback), and
  **live-camera enrolment averages 5 live frames** with the ATM's own pipeline; it is the recommended
  way and labelled so. Enrolling a card again replaces its template (re-enrolment).
* **The tolerance was calibrated for dlib, not for the browser model.** Measured the browser model itself on LFW (live pipeline, 1,287 same-person and 1,246
  different-person pairs): at 0.50 it rejected 23.4% of real people; EER 1.4% at 0.637. The ATM now has its own tolerance,
  default **0.58** (FRR 4.1%, 1 of 1,246 strangers accepted = 0.08%), shown with the measured numbers under the ATM
  slider. The dlib slider in section 3 is separate (its numbers are dlib's).
* **Liveness at low frame rates:** below 3 analysed frames/s the blink is replaced by a held
  challenge, "close your eyes until the beep, then open them", with a time box sized to the measured
  speed (at least ~6 analysed frames for the liveness step, up to 20 s; attempt up to 25 s). After the
  liveness step one more matching frame of the same face is required, and a face that jumps to
  another place in the picture restarts the check (a matched photo cannot hand over to a live
  accomplice). Same rules in Python (`HoldEyesDetector`, `options_for_fps`, `LiveVerifier(mode=...)`).
* **Clear results:** a face mismatch (`FACE MISMATCH: distance 0.572 > 0.50`) is now labelled
  differently from a liveness failure (`LIVENESS FAILED: no blink` / `eyes not closed`). Every receipt
  shows the distance, the tolerance, the liveness result, how the template was enrolled and the face
  engine with its frames/s, plus advice. "No face seen in time" is no longer counted as a failed attempt;
  mismatches and liveness failures still are (3 -> card blocked).
* Tests: 63 Python tests (new: hold challenge at 0.3 frames/s, static photo, distinct mismatch / liveness
  results, descriptor only until the match, confirming frame, face jump); 100 browser checks (new: engine
  order with a fake TF.js, live enrolment averaging 5 frames, close-eyes path with beep and slow-engine note,
  mismatch receipt with distance, ATM tolerance from the LFW measurement, photo enrolment with the tiny
  detector on the real portraits: Obama 0.413, Biden 0.823).

## 1.2.0 (2026-12-27)

The live check is now fast, time-boxed and always ends with a clear, final result.

* Problem seen on a real webcam with 1.1.0: the check took long and showed no clear verdict. Causes:
  SSD MobileNet on every live frame (about 4x slower than the tiny detector in a CPU benchmark of
  this bundle), a 5-frame vote plus a blink detector that needed several frames with closed eyes
  (easily missed at a few frames per second), up to 15 s per attempt, and small status text.
* Live loop: TinyFaceDetector (320 px) + landmarks + descriptor on every frame, GPU (WebGL) first,
  models loaded and warmed up while the PIN is typed; engine and frames/s shown under the camera.
* Decision: 2 of the last 3 frames; blink = one frame 22% below the person's open-eye EAR, then open
  again (works at 2 frames/s); every attempt time-boxed (about 10 s) with a step indicator and
  countdown; new outcome "No blink detected".
* Final result: as soon as it is decided the camera tracks are stopped, the last frame stays frozen
  with the box and label, and a big panel shows VERIFIED - access granted (card, time, distance,
  liveness) or REJECTED with the reason, plus "Print receipt" (print stylesheet) and the audit log;
  "Try again" after a rejection; CARD BLOCKED after 3.
* Python CLI: same rules; prints the step and countdown, one line per attempt, releases the camera
  right after the decision and prints a final result block (like a receipt).
* Tests: 57 Python tests, browser checks for the camera stopping at the decision, the result panel
  (approve / reject / block), the timeout, blinks at 2 frames/s and the tiny detector on the portraits.

## 1.1.0 (2026-12-27)

Live face check at the ATM: no uploads, no snapshots.

* After a correct PIN the camera opens by itself. Every frame the face gets a box and the current
  result is drawn above it in real time (Checking, Blink to confirm, Verified, Not matching).
* Decision over several live frames (4 of the last 5 must agree) instead of one photo.
* Blink liveness from the 68 face landmarks (eye aspect ratio, thresholds relative to the person's
  open-eye EAR): a matching face that never blinks (a photo held up to the camera) is refused.
  Video replays and masks are not stopped; see Limits.
* Browser demo: photo upload, example photos and snapshot removed from the ATM; live camera
  enrolment at the branch (upload kept there, labelled for the bank officer); clear messages when
  the camera is refused or missing, with a Retry button; thief scenario rewritten (you are the thief).
* Python: `bankface.liveness` (EAR, blink detector, live verifier), `bankface.camera` (OpenCV
  webcam loop with box + label above it), `ATM.verify_live()`; `bankface atm` uses the live
  camera by default (`--camera`, `--headless`); `--image` kept only for tests and offline
  evaluation.
* Tests: 22 new Python tests (incl. a real portrait fed to the live camera loop: matched, never
  blinks, card blocked) and new browser checks with a mocked camera.

## 1.0.0 (2026-12-27)

First release.

* `bankface` package and CLI (`enroll`, `atm`, `status`, `show`, `unblock`, `audit`, `test-cards`).
* PIN stored as a scrypt hash (peppered with the HSM key); 512-byte dlib face template stored
  encrypted with AES-256-GCM under a key derived from the PIN (PBKDF2 + HKDF with the HSM key),
  bound to the card.
* ATM flow: card, PIN (3 tries, then blocked), face (3 tries, then blocked as suspected stolen
  card and PIN), transaction; audit log.
* Attack evaluation on real LFW dlib descriptors: customers, thieves with card + PIN, lookalike
  thieves, card-only thieves, end-to-end runs of the Bank/ATM code, and a stolen-database test.
* Live browser demo (GitHub Pages): branch enrolment, ATM keypad, thief scenario, LFW numbers;
  faces and encryption processed in the browser only.
* Tests (Python unittest, browser checks with Node) and GitHub Actions CI.
