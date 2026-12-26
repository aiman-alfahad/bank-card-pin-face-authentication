# Changelog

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
