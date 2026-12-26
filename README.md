# Bank Card + PIN + Face: two-factor ATM authentication

[![tests](https://github.com/aiman-alfahad/bank-card-pin-face-authentication/actions/workflows/tests.yml/badge.svg)](https://github.com/aiman-alfahad/bank-card-pin-face-authentication/actions/workflows/tests.yml) ![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

**[▶ Live demo](https://aiman-alfahad.github.io/bank-card-pin-face-authentication/)**: open a test bank account with a PIN and a face (example portrait, your own photo or the camera), then use a green ATM: type the PIN on the keypad, show a face, and get *Approved* or *Denied*. Try the **thief scenario**: a different person with the stolen card and the right PIN. It all runs in your browser; photos are never uploaded.

Today a stolen bank card plus its PIN (watched over a shoulder, filmed, or written down) is all it takes to empty an account at an ATM. This project adds a second factor that cannot be handed over: the customer's **face**.

* At the branch, each customer gets a **PIN** and a **face template** (128 numbers, 512 bytes, the same format as my [face-verification-biometric-template](https://github.com/aiman-alfahad/face-verification-biometric-template) project).
* The face template is **saved with the PIN**: it is encrypted with a key derived from the PIN, so without the right PIN it cannot even be read.
* At the ATM the customer inserts the card and **enters the PIN first**; only if the PIN is correct is the template decrypted and **compared with the live face**. Cash is given only when both match.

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
      U --> V{live face within<br/>tolerance? 3 tries}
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

ATM rules: 3 wrong PINs in a row block the card. After a correct PIN the face gets 3 attempts (each a new photo); if none matches, the card is blocked as *suspected stolen card and PIN*. The decrypted template exists only in memory, between the correct PIN and the end of the session. Every step goes to an audit log.

## Results: attack scenarios on real faces

All numbers are measured with real dlib face descriptors of the **LFW** benchmark (7,668 photos of 4,268 people in which a face was found; the descriptors were computed by [face-verification-biometric-template](https://github.com/aiman-alfahad/face-verification-biometric-template), whose LFW EER is 1.2%). A "customer" is enrolled from one photo and comes back with *different* photos of themselves; a "thief" is someone else holding the card and the correct PIN. Script: [`tools/run_attack_evaluation.py`](tools/run_attack_evaluation.py), seed 2021, full output in [`results/metrics.json`](results/metrics.json).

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

# ATM: the customer
bankface atm --card 4111111111111111 --face examples/images/obama_2009.jpg --amount 200
#  Card 4111 **** **** 1111 accepted. Enter your PIN.
#  PIN correct. Look at the camera for face verification.
#  Face verified (distance 0.315). Choose a transaction.
#  Transaction approved: withdraw 200.

# ATM: a thief with the card and the right PIN
bankface atm --card 4111111111111111 --pin 5821 \
    --face examples/images/biden_2021.jpg --face examples/images/biden_2021.jpg --face examples/images/biden_2021.jpg
#  Face does not match (distance 0.850). 2 attempts left.
#  Face does not match (distance 0.850). 1 attempt left.
#  Face not verified. Card blocked for your protection; the bank has been alerted.

bankface atm --card 4111111111111111 --camera 0      # live webcam
bankface status | bankface show --card ... | bankface unblock --card ... | bankface audit
```

Data goes to `bank_data/` (`bank.json`, `audit.jsonl`, and `hsm.key`, which in a real bank would live in an HSM). Faces can be photos or 512-byte `.bin` templates. Exit codes: 0 approved, 1 denied or blocked, 2 input error.

As a library:

```python
from bankface import ATM, Bank
bank = Bank("bank_data")
bank.enrol("4111111111111111", "5821", face_encoding, "Test Customer")
atm = ATM(bank, tolerance=0.5)
step = atm.authenticate("4111111111111111", "5821", [live_encoding])
print(step.ok, step.message)
```

## Tests

```bash
python -m unittest discover tests -v            # 29 tests (2 need dlib, skipped otherwise)
node tools/check_demo.js                         # needs: npm install jsdom jpeg-js
python tools/run_attack_evaluation.py            # regenerates results/ and docs/data.js
```

The tests cover card numbers, the PIN policy, encryption (wrong PIN, missing or wrong HSM key, wrong card and any tampering are all rejected), lockouts, the ATM order (no face check before the PIN, no cash before the face), the CLI and the evaluation code. `tests/crypto_vectors.json` is reproduced both by Python and by the browser code, so the demo encrypts byte-for-byte like the package. CI runs everything on Python 3.10 and 3.12, plus the real dlib model on the example portraits.

## The live demo

`docs/` is a static page (GitHub Pages): a bank branch, an ATM with a keypad and an audit log, and the LFW numbers above with the same tolerance slider. Faces are found and encoded in the browser with [@vladmandic/face-api](https://github.com/vladmandic/face-api) (MIT, a TensorFlow.js port of the same dlib face model), bundled in `docs/vendor` and `docs/models`, so nothing is loaded from a CDN and no photo leaves the device. Templates are encrypted with WebCrypto (PBKDF2 + HKDF + AES-GCM, same scheme as Python; the PIN hash uses PBKDF2 because browsers have no scrypt). The "bank" exists only in the page's memory.

The browser model's distances are close to, but not the same as, dlib's: 0.391 vs 0.315 for the two Obama portraits, 0.806 vs 0.850 for Obama vs Biden. The verdicts agree at 0.50; the LFW numbers are for the Python version.

## Limits

* **Liveness.** A printed photo, a screen or a mask of the customer could pass a plain face check. A real ATM must add presentation-attack detection; see my [face-anti-spoofing](https://github.com/aiman-alfahad/face-anti-spoofing) project.
* **Lookalikes and twins** remain the main face-recognition risk (table above). Identical twins were not measured.
* **A 4-6 digit PIN is a weak key on its own**, which is why the HSM key, the PIN hash with lockout, and the weak-PIN blocklist matter. Real banks also verify PINs inside HSMs (ISO 9564 PIN blocks), use EMV chip cryptograms, and protect the camera-to-server path, none of which is modelled here.
* **Evaluation data.** LFW photos are celebrity press photos, not ATM camera images; real lighting, angles and cameras will change the numbers. LFW also over-represents some groups of people, so error rates are not the same for everyone.
* **Privacy and law.** Face templates are biometric data (for example "special category" data under the EU GDPR) and need consent, purpose limits and protection; here they are always encrypted at rest.

## Project layout

```
bankface/            # package: cards, crypto, bank, atm, face, backends, evaluation, cli
tests/               # unittest suite + crypto_vectors.json
tools/               # run_attack_evaluation.py, check_demo.js, make_crypto_vectors.py
results/             # metrics.json, results_table.md, figures/
docs/                # live demo (GitHub Pages)
examples/images/     # 3 public portraits (see CREDITS.md)
```

## Author

**Aiman Al-Fahad**, M.Sc. Networks & Telecommunications (USTO-MB, Oran, Algeria). My M.Sc. thesis was on face identification that is robust against spoofing. More projects: [github.com/aiman-alfahad](https://github.com/aiman-alfahad).

Licence: MIT. Example portraits: public domain and CC BY 3.0, see [`examples/images/CREDITS.md`](examples/images/CREDITS.md).
