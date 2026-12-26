"""Run the attack-scenario evaluation on real LFW face descriptors.

    python tools/run_attack_evaluation.py [--encodings PATH] [--seed 2021]

Input: the cached dlib encodings of the 7,701 LFW images used by
face-verification-biometric-template (``data/lfw_enc_scale1.npz`` in that repo,
built by its ``tools/run_lfw_benchmark.py``). LFW itself is not stored here.

Writes results/metrics.json, results/results_table.md, results/figures/*.png and
docs/data.js (numbers for the live demo).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bankface import cards, crypto  # noqa: E402
from bankface import evaluation as E  # noqa: E402
from bankface.atm import ATM  # noqa: E402
from bankface.bank import Bank  # noqa: E402

DEFAULT_ENC = ROOT.parent / "face-verification-biometric-template" / "data" / "lfw_enc_scale1.npz"
TOLS = np.round(np.arange(0.30, 0.701, 0.01), 2)
REPORT_TOLS = [0.40, 0.45, 0.50, 0.55, 0.60]
BANK_TOL = 0.50
POOLS = [10, 100, 1000]


def pct(x, digits=2):
    if 0 < x < 1e-5:
        return f"{100 * x:.1e}%"
    return f"{100 * x:.{digits}f}%"


def atm_end_to_end(groups, rng, n_customers=200, tol=BANK_TOL):
    """Run the real Bank/ATM code (encryption, lockout) with LFW faces."""
    names = [n for n in sorted(groups) if len(groups[n]) >= 4]
    pick = rng.choice(len(names), size=min(n_customers, len(names)), replace=False)
    with tempfile.TemporaryDirectory() as tmp:
        bank = Bank(tmp, iterations=1_000)  # fewer PBKDF2 rounds only to keep the run short
        atm = ATM(bank, tolerance=tol)
        custs = []
        for i, j in enumerate(pick):
            name = names[j]
            X = groups[name][rng.permutation(len(groups[name]))]
            pan = cards.make_test_pan(i)
            while True:
                pin = f"{rng.integers(10000):04d}"
                try:
                    crypto.check_pin_policy(pin)
                    break
                except crypto.PinError:
                    pass
            bank.enrol(pan, pin, X[0], name)
            custs.append((pan, pin, X))
        res = {"customers": len(custs), "genuine_ok": 0, "thief_ok": 0, "thief_blocked": 0,
               "guess_ok": 0, "guess_blocked": 0}
        for k, (pan, pin, X) in enumerate(custs):
            s = atm.authenticate(pan, pin, X[1:4])
            res["genuine_ok"] += s.ok
            atm.eject()
            bank.unblock(pan)
            # thief: the next customer in the list uses this card with the right PIN
            _, _, Y = custs[(k + 1) % len(custs)]
            s = atm.authenticate(pan, pin, Y[:3])
            res["thief_ok"] += s.ok
            res["thief_blocked"] += bank.get(pan).status == "blocked"
            atm.eject()
            bank.unblock(pan)
            # card only: 3 random PIN guesses
            ok = False
            for _ in range(3):
                if atm.state == "idle":
                    if not atm.insert_card(pan).ok:
                        break
                g = f"{rng.integers(10000):04d}"
                st = atm.enter_pin(g)
                ok = ok or st.ok
                if st.code == "card_blocked":
                    break
            res["guess_ok"] += ok
            res["guess_blocked"] += bank.get(pan).status == "blocked"
            atm.eject()
            bank.unblock(pan)
        res["audit_events"] = len(bank.audit.events)
    return res


def db_theft_demo(template, rng):
    """Steal bank.json; try to recover the face with and without the HSM key."""
    out = {}
    pan, pin = "4111111111111111", "5821"
    with tempfile.TemporaryDirectory() as tmp:
        # (a) with HSM key (default)
        b = Bank(Path(tmp) / "hsm", use_hsm=True)
        b.enrol(pan, pin, template, "victim")
        stolen = json.loads((Path(tmp) / "hsm" / "bank.json").read_text())
        rec = b.get(pan)
        raw = (Path(tmp) / "hsm" / "bank.json").read_bytes()
        tb = np.asarray(template, dtype="<f4").tobytes()
        out["template_bytes_in_db_in_clear"] = tb in raw or tb.hex().encode() in raw
        guess_key = crypto.new_hsm_key()
        try:  # even the CORRECT PIN fails without the real HSM key
            crypto.open_template(rec.sealed, pin, rec.card_id, guess_key)
            out["correct_pin_without_hsm_key_decrypts"] = True
        except crypto.DecryptionError:
            out["correct_pin_without_hsm_key_decrypts"] = False
        out["fields_in_stolen_record"] = sorted(stolen["cards"][0].keys())
        # (b) without HSM key: offline brute force of the PIN hash is possible
        b2 = Bank(Path(tmp) / "nohsm", use_hsm=False)
        rec2 = b2.enrol(pan, pin, template, "victim")
        t0 = time.perf_counter()
        n = 40
        for i in range(n):
            crypto.verify_pin(f"{i:04d}", rec2.pin_salt, rec2.pin_hash, None)
        per_guess = (time.perf_counter() - t0) / n
        out["scrypt_seconds_per_guess"] = per_guess
        out["no_hsm_expected_bruteforce_minutes_4digit"] = per_guess * 5000 / 60
        out["no_hsm_worst_bruteforce_minutes_4digit"] = per_guess * 10000 / 60
        t0 = time.perf_counter()
        crypto.template_key(pin, rec2.sealed.key_salt, rec2.card_id, None)
        out["pbkdf2_seconds"] = time.perf_counter() - t0
        # and the real decryption with the right PIN works in that mode
        out["no_hsm_correct_pin_decrypts"] = bool(np.allclose(
            b2.unseal_template(rec2, pin), np.asarray(template, dtype="<f4"), atol=0))
        # wrong PINs never decrypt
        wrong_ok = 0
        for g in ("1357", "5820", "8521", "0000", "9999"):
            try:
                crypto.open_template(rec2.sealed, g, rec2.card_id, None)
                wrong_ok += 1
            except crypto.DecryptionError:
                pass
        out["no_hsm_wrong_pins_decrypted"] = wrong_ok
    return out


def figures(r, outdir: Path, docs_img: Path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    G = "#1a7f37"
    t = np.array(r["tolerances"])
    a = r["curves"]
    fig, ax = plt.subplots(figsize=(8.4, 4.8))
    ax.plot(t, a["genuine_1"], color=G, lw=2.2, label="customer accepted (1 photo)")
    ax.plot(t, a["genuine_3"], color=G, lw=2.2, ls="--", label="customer accepted (best of 3)")
    ax.plot(t, a["thief_1"], color="#cf222e", lw=2, label="thief with card+PIN accepted (1 photo)")
    ax.plot(t, a["thief_3"], color="#cf222e", lw=2, ls="--", label="thief accepted (best of 3)")
    for p, c in zip(POOLS, ["#bc8cff", "#8250df", "#4c2889"]):
        ax.plot(t, a[f"lookalike_{p}"], color=c, lw=1.5, ls=":",
                label=f"lookalike thief (best of {p} strangers)")
    ax.axvline(BANK_TOL, color="#555", lw=1, ls="-.")
    ax.text(BANK_TOL + 0.004, 0.5, f"bank setting {BANK_TOL}", rotation=90, va="center", color="#555")
    ax.axvline(0.6, color="#999", lw=1, ls=":")
    ax.text(0.604, 0.5, "library default 0.6", rotation=90, va="center", color="#999")
    ax.set_xlabel("face tolerance (max. distance to the stored template)")
    ax.set_ylabel("acceptance rate")
    ax.set_title("Who gets through the face check after a correct PIN? (LFW, real dlib descriptors)")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8, loc="center left")
    fig.tight_layout()
    for d in (outdir, docs_img):
        fig.savefig(d / "acceptance_vs_tolerance.png", dpi=130)
    plt.close(fig)

    # bar chart: PIN only vs PIN + face, at the bank tolerance
    s = r["scenarios_at_bank_tol"]
    labels = ["customer\n(best of 3)", "thief: card+PIN\n(best of 3)",
              "lookalike thief\n(best of 100)", "thief: card only\n(guesses PIN)"]
    pin_only = [1.0, 1.0, 1.0, s["card_only_pin_only"]]
    both = [s["genuine_3"], s["thief_3"], s["lookalike_100"], s["card_only_pin_face"]]
    fig, ax = plt.subplots(figsize=(8.4, 4.4))
    x = np.arange(len(labels))
    ax.bar(x - 0.19, pin_only, 0.38, color="#d0d7de", label="PIN only (today)")
    ax.bar(x + 0.19, both, 0.38, color=G, label=f"PIN + face (tolerance {BANK_TOL})")
    for xi, v in zip(x - 0.19, pin_only):
        ax.text(xi, v + 0.02, pct(v, 2 if v < 0.01 else 0), ha="center", fontsize=8)
    for xi, v in zip(x + 0.19, both):
        ax.text(xi, v + 0.02, pct(v, 3 if v < 0.01 else 1), ha="center", fontsize=8)
    ax.set_xticks(x, labels)
    ax.set_ylim(0, 1.15)
    ax.set_ylabel("chance of getting cash")
    ax.set_title("Adding face verification after the PIN")
    ax.legend(fontsize=9)
    fig.tight_layout()
    for d in (outdir, docs_img):
        fig.savefig(d / "scenarios.png", dpi=130)
    plt.close(fig)

    # distance histograms
    h = r["hist"]
    fig, ax = plt.subplots(figsize=(8.4, 4.0))
    edges = np.array(h["edges"])
    ctr = (edges[:-1] + edges[1:]) / 2
    w = edges[1] - edges[0]
    for key, c, lab in [("genuine", G, "same customer"), ("thief", "#cf222e", "random thief"),
                        ("lookalike_1000", "#4c2889", "best lookalike of 1000")]:
        ax.bar(ctr, h[key], width=w, color=c, alpha=0.45, label=lab)
    ax.axvline(BANK_TOL, color="#555", lw=1, ls="-.")
    ax.axvline(0.6, color="#999", lw=1, ls=":")
    ax.set_xlabel("distance between live face and stored template")
    ax.set_ylabel("share of trials")
    ax.legend(fontsize=9)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    for d in (outdir, docs_img):
        fig.savefig(d / "distance_histograms.png", dpi=130)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--encodings", default=str(DEFAULT_ENC))
    ap.add_argument("--seed", type=int, default=2021)
    ap.add_argument("--per-victim", type=int, default=100)
    a = ap.parse_args(argv)
    if not Path(a.encodings).exists():
        sys.exit(f"encodings not found: {a.encodings} (run the LFW benchmark of "
                 "face-verification-biometric-template first)")
    enc = np.load(a.encodings, allow_pickle=True)["d"].item()
    groups = E.group_by_identity(enc)
    rng = np.random.default_rng(a.seed)
    n_img = sum(len(v) for v in groups.values())
    print(f"{len(groups)} people, {n_img} images with a detected face")

    gen1, gen3 = E.genuine_trials(groups, rng)
    th1, th3 = E.thief_trials(groups, rng, per_victim=a.per_victim)
    look = {p: E.lookalike_trials(groups, rng, pool=p) for p in POOLS}
    p_pin = E.pin_guess_probability(3, 4)

    curves = {
        "genuine_1": E.macro_acceptance(gen1, TOLS).tolist(),
        "genuine_3": E.acceptance(gen3, TOLS).tolist(),
        "thief_1": E.acceptance(th1, TOLS).tolist(),
        "thief_3": E.acceptance(th3, TOLS).tolist(),
        **{f"lookalike_{p}": E.acceptance(look[p], TOLS).tolist() for p in POOLS},
    }

    def at(tol):
        return {
            "genuine_1": float(E.macro_acceptance(gen1, [tol])[0]),
            "genuine_3": float(E.acceptance(gen3, [tol])[0]),
            "thief_1": float(E.acceptance(th1, [tol])[0]),
            "thief_3": float(E.acceptance(th3, [tol])[0]),
            **{f"lookalike_{p}": float(E.acceptance(look[p], [tol])[0]) for p in POOLS},
            "card_only_pin_only": p_pin,
            "card_only_pin_face": p_pin * float(E.acceptance(th3, [tol])[0]),
            "thief_3_ci95": E.wilson(int((th3 <= tol).sum()), len(th3)),
        }

    edges = np.linspace(0.1, 1.1, 51)
    gall = np.concatenate(gen1)
    hist = {"edges": edges.tolist(),
            "genuine": (np.histogram(gall, edges)[0] / len(gall)).tolist(),
            "thief": (np.histogram(th1, edges)[0] / len(th1)).tolist(),
            "lookalike_1000": (np.histogram(look[1000], edges)[0] / len(look[1000])).tolist()}

    print("running the real Bank/ATM code end to end ...")
    e2e = atm_end_to_end(groups, rng)
    print("database-theft demo ...")
    any_t = next(iter(groups.values()))[0]
    theft = db_theft_demo(any_t, rng)

    r = {
        "dataset": {"name": "LFW (funneled), dlib ResNet descriptors, 5-point alignment",
                    "people": len(groups), "images": n_img,
                    "genuine_customers": len(gen1), "genuine_probes": int(sum(len(d) for d in gen1)),
                    "genuine_customers_3_attempts": int(len(gen3)),
                    "thief_trials": int(len(th1)), "seed": a.seed},
        "tolerances": TOLS.tolist(), "curves": curves, "hist": hist,
        "bank_tolerance": BANK_TOL,
        "scenarios_at_bank_tol": at(BANK_TOL),
        "scenarios": {f"{t:.2f}": at(t) for t in REPORT_TOLS},
        "pin_guess_3_tries": p_pin,
        "atm_end_to_end": e2e,
        "db_theft": theft,
    }
    res = ROOT / "results"
    (res / "figures").mkdir(parents=True, exist_ok=True)
    (ROOT / "docs" / "img").mkdir(parents=True, exist_ok=True)
    (res / "metrics.json").write_text(json.dumps(r, indent=2, default=float))
    figures(r, res / "figures", ROOT / "docs" / "img")

    rows = ["| Tolerance | Customer accepted (1 photo) | Customer accepted (best of 3) | Thief with card+PIN (1 photo) | Thief (best of 3) | Lookalike of 10 | of 100 | of 1000 |",
            "|---|---|---|---|---|---|---|---|"]
    for t in REPORT_TOLS:
        s = r["scenarios"][f"{t:.2f}"]
        rows.append(f"| {t:.2f}{' (bank setting)' if t == BANK_TOL else ''}{' (library default)' if t == 0.6 else ''} | "
                    f"{pct(s['genuine_1'], 1)} | {pct(s['genuine_3'], 1)} | {pct(s['thief_1'], 3)} | "
                    f"{pct(s['thief_3'], 3)} | {pct(s['lookalike_10'], 2)} | {pct(s['lookalike_100'], 1)} | "
                    f"{pct(s['lookalike_1000'], 1)} |")
    (res / "results_table.md").write_text("\n".join(rows) + "\n")
    demo = {"tolerances": r["tolerances"], "curves": curves, "bank_tolerance": BANK_TOL,
            "scenarios": r["scenarios"], "pin_guess_3_tries": p_pin, "dataset": r["dataset"]}
    (ROOT / "docs" / "data.js").write_text("window.RESULTS = " + json.dumps(demo, default=float) + ";\n")
    print("\n".join(rows))
    print(json.dumps({"bank_tol": r["scenarios_at_bank_tol"], "e2e": e2e, "theft": theft},
                     indent=1, default=str))


if __name__ == "__main__":
    main()
