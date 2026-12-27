# Changelog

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
