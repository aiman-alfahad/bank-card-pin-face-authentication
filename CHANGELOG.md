# Changelog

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
