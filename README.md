# Bank Card + PIN + Face: two-factor ATM authentication

[![tests](https://github.com/aiman-alfahad/bank-card-pin-face-authentication/actions/workflows/tests.yml/badge.svg)](https://github.com/aiman-alfahad/bank-card-pin-face-authentication/actions/workflows/tests.yml) ![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

**[▶ Live demo](https://aiman-alfahad.github.io/bank-card-pin-face-authentication/)**: open a test bank account with a PIN and a face (live camera, an example portrait, or a photo uploaded by the bank officer), then use a green ATM: type the PIN on the keypad and, as soon as it is accepted, **the camera opens by itself**. A box follows your face and the result is written **above the box in real time** (*Checking…*, *Matched: now blink*, *VERIFIED ✓* or *NOT MATCHING ✗*), with a step indicator and countdown. Each attempt takes at most about 10 s; once decided, **the camera turns off** and a big result panel (✅ VERIFIED — access granted, or ❌ REJECTED with the reason) appears, with a printable receipt. There is **no photo upload and no snapshot at the ATM**, and you must **blink**, so a photo of the customer held up to the camera is refused. Try the **thief scenario**: enrol the example customer, type the stolen PIN and look at the camera yourself. It all runs in your browser; camera frames are never uploaded.

Today a stolen bank card plus its PIN (watched over a shoulder, filmed, or written down) is all it takes to empty an account at an ATM. This project adds a second factor that cannot be handed over: the customer's **face**.

* At the branch, each customer gets a **PIN** and a **face template** (128 numbers, 512 bytes, the same format as my [face-verification-biometric-template](https://github.com/aiman-alfahad/face-verification-biometric-template) project).
* The face template is **saved with the PIN**: it is encrypted with a key derived from the PIN, so without the right PIN it cannot even be read.
* At the ATM the customer inserts the card and **enters the PIN first**; only if the PIN is correct is the template decrypted, the **camera opens** and the template is **compared with the live face, frame by frame**. Cash is given only when both match **and the face blinks** (a photo cannot).

It is the same idea as my 2021 code, where the "PIN" selected the customer's `.bin` face template, turned into a bank scenario with proper security and an evaluation on real faces.

> **A teaching and portfolio simulation, not a real banking system.** Only public test card numbers are used, and the "HSM" is a key file. See [Limits](#limits).

![Scenarios](results/figures/scenarios.png)

## How it works

```mermaid
flowchart LR
    subgraph Branch[Bank branch: enrolment]
      P[PIN] --> H[scrypt hash<br/>+ HSM key]
      P --> K[PBKDF2 + HKDF<br/>with HSM key]
      F[face photo] --> D[dlib 128-d template<br/>512 bytes]
      K --> E[AES-256-GCM<br/>bound to the card]
      D --> E
      H --> DB[(bank.json)]
      E --> DB
    end
    subgraph ATM
      C[insert card] --> Q{PIN correct?<br/>3 tries}
      Q -- no x3 --> B[card blocked]
      Q -- yes --> U[decrypt template<br/>with the PIN]
      U --> L[camera opens:<br/>live frames]
      L --> V{2 of 3 frames match<br/>+ blink? max ~10 s, 3 tries}
      V -- yes --> OK[transaction approved]
      V -- no x3 --> B2[card blocked:<br/>suspected stolen card + PIN]
    end
    DB -.-> Q
```

What the bank stores for each card (`bankface show`):

| Field | Content |
|---|---|
| `card_id` | HMAC of the card number with the HSM key (the number itself is not stored, only `4111 **** **** 1111`) |
| `pin` | scrypt hash of HMAC(HSM key, PIN), random salt. **The PIN is never stored.** |
| `face_template` | AES-256-GCM ciphertext of the 512-byte template. Key = HKDF(PBKDF2(PIN, salt, 200 000), HSM key). The card ID is the AAD, so a template copied onto another card is rejected. |
| `status`, `pin_failures` | lockout state |

The **HSM key** stands for the secret a real bank keeps in a hardware security module, apart from the customer database. It is what makes a stolen database useless (see scenario 5).

ATM rules: 3 wrong PINs in a row block the card. After a correct PIN the camera opens and the face gets 3 live attempts; if none succeeds, the card is blocked as *suspected stolen card and PIN*. The decrypted template exists only in memory, between the correct PIN and the end of the session. Every step goes to an audit log.

### The live face check (no uploads, no snapshots)

A photo-based check has an obvious hole: an impostor could simply upload or hold up a photo of the customer. So at the ATM the face is checked **only on the live camera**:

1. **Real time.** Every video frame: find the face, draw the box, and write the current result *above the box* (`Checking… 0.41` → `Matched 0.39: now blink` → `VERIFIED ✓ 0.39`, or `NOT MATCHING ✗ 0.83` in red). A step indicator with a countdown sits above the video (`Attempt 1 of 3 · Step 2: face matched, now blink · 4 s`).
2. **Vote over frames.** The distance to the template is measured on live frames; **2 of the last 3** must agree. One lucky frame is not enough for a thief, one bad frame does not reject the customer, and a different person is rejected after 3 frames.
3. **Blink (liveness).** Once the face matches, the customer must blink. The blink is found with the **eye aspect ratio** (EAR, Soukupová & Čech 2016) from the 6 landmarks of each eye in the 68-point face model: `EAR = (|p2−p6| + |p3−p5|) / (2|p1−p4|)`, about 0.3 with the eye open and close to 0 when it closes. A blink is **one** frame at least 22% below the person's own open-eye EAR, followed by open eyes again within 2.5 s, so it is caught even at 2 frames per second. A matching face that does not blink within 6 s is refused: *"LIVENESS FAILED: no blink"*. **On a slow computer** (under 3 analysed frames per second, e.g. no GPU) a quick blink falls between two frames, so the challenge becomes *"close your eyes until the beep, then open them"*: the closed eyes are seen on at least one frame, a beep says "open now", and the open eyes must be seen again. The time box grows with the measured speed (at least ~6 analysed frames for the liveness step, up to 20 s). After the liveness step **one more matching frame of the same face** is required, and a face that jumps to another place in the picture restarts the check, so a matched photo cannot hand over to a live accomplice.
4. **Time-boxed and final.** Every attempt ends within about 10 s (a face that matches late still gets 3 s to blink) with one clear result: verified, **face mismatch** (with the distance, e.g. `FACE MISMATCH: distance 0.636 > 0.58`), **liveness failed**, or no face in time (not counted as a failed attempt). **As soon as it is decided the camera turns off**, the last frame stays frozen with the box and the result, and a big result panel appears: ✅ *VERIFIED — access granted* (card, time, distance, "liveness: blink OK") or ❌ *REJECTED* with the reason. The panel is a receipt: **Print receipt** prints only the panel. After a rejection the customer presses *Try again*; after 3 failed attempts: ⛔ *CARD BLOCKED*.
5. **Speed.** The live loop uses the small **TinyFaceDetector** (320 px input) instead of SSD MobileNet, and the models are loaded and warmed up while the PIN is typed. Engine order: **WebGL** (real GPU) → **WebAssembly with SIMD** (vendored TensorFlow.js `.wasm` files) → plain JavaScript `cpu`. WebGL is skipped when the browser only has a software renderer. Measured in Node on this bundle, one full 640×480 frame (detector + landmarks + descriptor): **cpu 5,123 ms, WebAssembly 107 ms** (tiny detector alone: 3,242 vs 59 ms). The face descriptor (the expensive network) is computed only until the face matches, then only landmarks for the eyes, then once more to confirm; on a slow engine the detector input drops to 224 px. A grey line under the camera shows the engine and frames per second, and a yellow note explains how to turn on graphics acceleration in Chrome when the `cpu` engine is in use.
6. **Same pipeline at enrolment.** "Live camera" at the branch averages **5 live frames** with the ATM's own detector and camera (recommended); photos are enrolled with the same tiny detector (SSD only as a fallback). A photo from another camera can still come out further away at the ATM (light, pose, camera), so re-enrolling with the live camera is the fix. Enrolling a card again replaces its template.

| | Plain photo check | This ATM |
|---|---|---|
| Upload a photo of the customer | accepted | **impossible** (no upload at the ATM) |
| Hold a printed / on-screen photo of the customer up to the camera | accepted | **refused** (never blinks) |
| Different person with the stolen card + PIN | refused | refused (2 of 3 live frames must match) |
| Video replay of the customer blinking, 3-D mask | – | **not stopped** (needs presentation-attack detection, see [Limits](#limits)) |

The same rules run in Python ([`bankface/liveness.py`](bankface/liveness.py), webcam loop in [`bankface/camera.py`](bankface/camera.py)) and in the browser ([`docs/liveness.js`](docs/liveness.js)). An end-to-end test feeds a real portrait to the live camera loop frame after frame: the dlib face model matches it, the box and *"Matched …: now blink"* are drawn, it never blinks, and the card is blocked after 3 attempts.

## Results: attack scenarios on real faces

The face-matching numbers below are measured on still photos (one photo per attempt), which is what the LFW benchmark provides; the live ATM additionally needs 2 of 3 frames to agree and a blink, so it is at least as strict for a thief. All numbers are measured with real dlib face descriptors of the **LFW** benchmark (7,668 photos of 4,268 people in which a face was found; the descriptors were computed by [face-verification-biometric-template](https://github.com/aiman-alfahad/face-verification-biometric-template), whose LFW EER is 1.2%). A "customer" is enrolled from one photo and comes back with *different* photos of themselves; a "thief" is someone else holding the card and the correct PIN. Script: [`tools/run_attack_evaluation.py`](tools/run_attack_evaluation.py), seed 2021, full output in [`results/metrics.json`](results/metrics.json).

**At the bank setting, tolerance 0.50:**

| Scenario | PIN only (today) | PIN + face (this project) |
|---|---|---|
| 1. Real customer gets in (best of 3 photos) | 100% | **93.3%** (81.2% with the first photo; 1,553 customers, 435 with 3+ extra photos) |
| 2. Thief with stolen card **and** PIN, random person (best of 3) | **100%** | **0.046%** (95% CI 0.036-0.058%, 155,300 trials) |
| 2b. Thief who picks the best lookalike out of 10 / 100 / 1,000 strangers | 100% | 0.13% / **1.5%** / 8.8% |
| 3. Thief with the card only, guessing the PIN (3 tries, 4 digits) | 0.030% | 0.030% × 0.046% = **0.000014%** |
| 4. Run through the real `Bank`/`ATM` code (encryption, lockout), 200 LFW customers | - | 187/200 customers approved; 0/200 thieves approved, **200/200 cards blocked** |
| 5. Attacker steals `bank.json` but not the HSM key | PIN hashes can be cracked offline | **0 faces readable**: even the correct PIN does not decrypt without the HSM key |

**Choosing the tolerance** (the maximum allowed distance between the live face and the template):

| Tolerance | Customer accepted (1 photo) | Customer accepted (best of 3) | Thief with card+PIN (1 photo) | Thief (best of 3) | Lookalike of 10 | of 100 | of 1000 |
|---|---|---|---|---|---|---|---|
| 0.40 | 34.2% | 52.4% | 0.0006% | 0.0006% | 0.00% | 0.0% | 0.3% |
| 0.45 | 59.4% | 80.9% | 0.004% | 0.011% | 0.00% | 0.1% | 2.0% |
| **0.50 (bank setting)** | **81.2%** | **93.3%** | **0.021%** | **0.046%** | **0.13%** | **1.5%** | **8.8%** |
| 0.55 | 92.7% | 98.4% | 0.124% | 0.249% | 1.16% | 8.2% | 35.2% |
| 0.60 (library default) | 98.0% | 99.8% | 0.569% | 1.141% | 5.09% | 33.3% | 85.2% |

![Acceptance vs tolerance](results/figures/acceptance_vs_tolerance.png)

What this shows:

* **The face check closes the stolen-card-and-PIN hole.** A random thief who knows the PIN goes from 100% success to about 1 in 2,000 (best of 3 photos), and the card is then blocked.
* **The library default 0.6 is too loose for a bank.** It is fine for "is this the same person?" on average, but a thief who looks for a lookalike among 100 people gets in a third of the time. 0.50 keeps customers at 93% (best of 3) while cutting that to 1.5%. That is why the ATM here defaults to 0.50.
* **Lookalikes are the real weak point**, as with any face system: the pessimistic "best of 1,000 strangers" thief still passes 8.8% at 0.50. A real deployment would use a stricter threshold with a better camera and enrolment photo, plus liveness detection.
* **Without an HSM key the PIN is the only secret, and it is small.** Measured here: one scrypt guess takes 0.055 s, so all 10,000 four-digit PINs fall in about **9 minutes** (4.6 on average) to anyone with a copy of the database, and with the PIN the face template decrypts. With the HSM key held apart, the database alone gives nothing.

![Distance histograms](results/figures/distance_histograms.png)

## Install

```bash
git clone https://github.com/aiman-alfahad/bank-card-pin-face-authentication
cd bank-card-pin-face-authentication
pip install -r requirements.txt && pip install .
# real face model (dlib, prebuilt wheel, nothing to compile):
pip install -r requirements-dlib.txt && pip install --no-deps "face_recognition>=1.4"
```

## Usage

```bash
bankface test-cards
#  4111111111111111  4111 **** **** 1111  Visa test card  ...

# branch: enrol (asks for the PIN twice if --pin is not given)
bankface enroll --card 4111111111111111 --name "Test Customer" --face examples/images/obama_2012.jpg
#  enrolled 4111 **** **** 1111 for Test Customer: PIN stored as scrypt hash,
#  face template stored encrypted (AES-256-GCM, key from PIN + HSM key)

# ATM: the customer. After the PIN the webcam opens (a window with the box and the
# live result above it; q cancels). Look at it and blink when asked.
bankface atm --card 4111111111111111 --amount 200
#  Card 4111 **** **** 1111 accepted. Enter your PIN.
#  PIN: ****
#  PIN correct. Look at the camera for face verification.
#  Look at the camera and blink when asked.
#  Face verified live (distance …). Choose a transaction.
#  Transaction approved: withdraw 200.

bankface atm --card 4111111111111111 --camera 1 --headless   # other webcam, no window: prints the live status

# OFFLINE TESTS ONLY (no liveness, never at a real ATM): one still image or .bin per attempt
bankface atm --card 4111111111111111 --pin 5821 \
    --image examples/images/biden_2021.jpg --image examples/images/biden_2021.jpg --image examples/images/biden_2021.jpg
#  [offline test mode: still images, no liveness check - not for ATM use]
#  Face does not match (distance 0.850). 2 attempts left.
#  Face does not match (distance 0.850). 1 attempt left.
#  Face not verified. Card blocked for your protection; the bank has been alerted.

bankface status | bankface show --card ... | bankface unblock --card ... | bankface audit
```

Data goes to `bank_data/` (`bank.json`, `audit.jsonl`, and `hsm.key`, which in a real bank would live in an HSM). Enrolment faces can be photos or 512-byte `.bin` templates. The webcam window needs `opencv-python` (`pip install .[camera]`); with `opencv-python-headless` use `--headless`. `--image` exists only for tests and offline evaluation: anyone can show a photo, so it must never be used at a real ATM. Exit codes: 0 approved, 1 denied or blocked, 2 input error.

As a library:

```python
from bankface import ATM, Bank
bank = Bank("bank_data")
bank.enrol("4111111111111111", "5821", face_encoding, "Test Customer")
atm = ATM(bank, tolerance=0.5)
atm.insert_card("4111111111111111")
atm.enter_pin("5821")
cam = LiveCamera(DlibBackend())                 # from bankface.camera / bankface.backends
step = atm.verify_live(cam.observations(), on_frame=cam.show)   # vote over frames + blink
print(step.ok, step.message)
```

## Tests

```bash
python -m unittest discover tests -v            # 63 tests (3 need dlib, skipped otherwise)
node tools/check_demo.js                         # 100 checks; needs: npm install jsdom jpeg-js
python tools/run_attack_evaluation.py            # regenerates results/ and docs/data.js
```

The tests cover card numbers, the PIN policy, encryption (wrong PIN, missing or wrong HSM key, wrong card and any tampering are all rejected), lockouts, the ATM order (no face check before the PIN, no cash before the face), the live check (eye aspect ratio, blink detection, the 2-of-3 vote, the close-eyes challenge at 0.3 frames/s, the confirming frame, a face that jumps away, a photo that never blinks, a thief, no face, the camera loop and the live CLI), the CLI and the evaluation code. The browser checks drive the page with a mocked camera: the camera opens only after a correct PIN, live-camera enrolment averages 5 frames, the engine order is WebGL → WebAssembly → cpu (software WebGL skipped), a blinking customer is approved, a customer at 0.3 frames/s is approved with the close-eyes challenge and the slow-engine note appears, a mismatch and a liveness failure are labelled differently, a still photo of the customer is refused, a thief is blocked, a refused camera permission gives a clear message, and the ATM has no upload control. `tests/crypto_vectors.json` is reproduced both by Python and by the browser code, so the demo encrypts byte-for-byte like the package. CI runs everything on Python 3.10 and 3.12, plus the real dlib model on the example portraits.

## The live demo

`docs/` is a static page (GitHub Pages): a bank branch (live-camera enrolment, example portraits, or an officer upload), an ATM with a keypad, a live camera that opens after the PIN with the box and the result drawn above it, an audit log, and the LFW numbers above (with the dlib tolerance slider; the ATM has its own browser-model tolerance). Camera access needs HTTPS (GitHub Pages) and the browser's permission. Faces are found and encoded in the browser with [@vladmandic/face-api](https://github.com/vladmandic/face-api) (MIT, a TensorFlow.js port of the same dlib face model), bundled in `docs/vendor` and `docs/models`, so nothing is loaded from a CDN and no photo leaves the device. Templates are encrypted with WebCrypto (PBKDF2 + HKDF + AES-GCM, same scheme as Python; the PIN hash uses PBKDF2 because browsers have no scrypt). The "bank" exists only in the page's memory.

The browser model's distances are close to, but not the same as, dlib's: 0.391 vs 0.315 for the two Obama portraits, 0.806 vs 0.850 for Obama vs Biden. **Same-person distances are higher in the browser**, so the browser ATM has its own tolerance, measured on LFW:

### Browser ATM tolerance (measured, not guessed)

The live pipeline (tiny detector 320 + landmarks + descriptor, WebAssembly) on LFW `pairs.txt` folds 1-5 (3,000 pairs; 467 pairs skipped because the tiny detector missed a face on LFW's small 250×250 crops): 1,287 same-person and 1,246 different-person pairs, one photo against one photo.

| tolerance | real person rejected (FRR) | stranger accepted (FAR) |
|---|---|---|
| 0.50 (old default) | 23.4% | 0 of 1,246 |
| 0.55 | 8.5% | 0 of 1,246 |
| **0.58 (new ATM default)** | **4.1%** | **1 of 1,246 (0.08%)** |
| 0.60 | 3.0% | 6 of 1,246 (0.48%) |
| 0.65 | 0.9% | 1.9% |

Equal error rate 1.4% at 0.637; same-person median 0.439, different-person median 0.817. **0.50 rejected a quarter of real customers** with this model, which matches what happened on a real webcam (the customer's own face at 0.541-0.636). The ATM now defaults to **0.58**, the largest tolerance with no more than 0.1% of strangers accepted in this measurement. Caveats: 1,246 impostor pairs can only resolve about 0.1%; LFW press photos are not webcam frames; and a thief who picks a lookalike does much better than a random stranger (see the dlib table). Enrolling with an SSD crop and verifying with a tiny crop costs a little (EER 1.6% vs 1.4%), which is why both sides now use the tiny detector. Numbers: [`results/browser_lfw_metrics.json`](results/browser_lfw_metrics.json); scripts: [`tools/browser_eval/`](tools/browser_eval/).

## Limits

* **Liveness.** The blink challenge stops uploads and printed or on-screen photos held up to the camera, but **not a video replay** of the customer blinking or a 3-D mask, and a blink detector can be tuned too strictly or too loosely for some people. A real ATM must add presentation-attack detection (texture, depth or infrared cameras); see my [face-anti-spoofing](https://github.com/aiman-alfahad/face-anti-spoofing) project. The live check depends on frame rate: below 3 analysed frames/s the demo switches to the held close-eyes challenge, which is easier to catch but can be faked by swapping two photos (eyes open / eyes closed) in front of the camera in the right order.
* **Lookalikes and twins** remain the main face-recognition risk (table above). Identical twins were not measured.
* **A 4-6 digit PIN is a weak key on its own**, which is why the HSM key, the PIN hash with lockout, and the weak-PIN blocklist matter. Real banks also verify PINs inside HSMs (ISO 9564 PIN blocks), use EMV chip cryptograms, and protect the camera-to-server path, none of which is modelled here.
* **Evaluation data.** LFW photos are celebrity press photos, not ATM camera images; real lighting, angles and cameras will change the numbers. LFW also over-represents some groups of people, so error rates are not the same for everyone.
* **Privacy and law.** Face templates are biometric data (for example "special category" data under the EU GDPR) and need consent, purpose limits and protection; here they are always encrypted at rest.

## Project layout

```
bankface/            # package: cards, crypto, bank, atm, liveness, camera, face, backends, evaluation, cli
tests/               # unittest suite + crypto_vectors.json
tools/               # run_attack_evaluation.py, check_demo.js, make_crypto_vectors.py
results/             # metrics.json, results_table.md, figures/
docs/                # live demo (GitHub Pages)
examples/images/     # 3 public portraits (see CREDITS.md)
```

## Author

**Aiman Al-Fahad**, M.Sc. Networks & Telecommunications (USTO-MB, Oran, Algeria). My M.Sc. thesis was on face identification that is robust against spoofing. More projects: [github.com/aiman-alfahad](https://github.com/aiman-alfahad).

Licence: MIT. Example portraits: public domain and CC BY 3.0, see [`examples/images/CREDITS.md`](examples/images/CREDITS.md).
