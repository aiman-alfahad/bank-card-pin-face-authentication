/* Live ATM face check: blink liveness (eye aspect ratio) + vote over several frames.
   Same rules as bankface/liveness.py. Pure logic: no camera, no DOM. */
(function (root) {
  "use strict";
  function dist(a, b) { var dx = a.x - b.x, dy = a.y - b.y; return Math.sqrt(dx * dx + dy * dy); }
  function pt(p) { return Array.isArray(p) ? { x: p[0], y: p[1] } : p; }

  /* EAR of one eye from its 6 landmarks (68-point model order): (|p2-p6|+|p3-p5|) / (2|p1-p4|) */
  function eyeAspectRatio(eye) {
    if (!eye || eye.length !== 6) throw new Error("an eye needs 6 landmarks");
    var p = eye.map(pt), h = dist(p[0], p[3]);
    if (h <= 1e-9) return 0;
    return (dist(p[1], p[5]) + dist(p[2], p[4])) / (2 * h);
  }
  function meanEar(l, r) { return 0.5 * (eyeAspectRatio(l) + eyeAspectRatio(r)); }
  function median(a) {
    if (!a.length) return null;
    var s = a.slice().sort(function (x, y) { return x - y; }), m = s.length >> 1;
    return s.length % 2 ? s[m] : 0.5 * (s[m - 1] + s[m]);
  }

  /* open -> closed -> open within maxClosedS seconds; thresholds relative to the person's open-eye EAR */
  function BlinkDetector(o) {
    o = o || {};
    this.closeRatio = o.closeRatio || 0.72; this.openRatio = o.openRatio || 0.88;
    this.absClose = o.absClose || 0.20; this.minOpenFrames = o.minOpenFrames || 3;
    this.maxClosedS = o.maxClosedS || 1.5;
    this.open = []; this.closedAt = null; this.waitOpen = false; this.blinks = 0;
  }
  BlinkDetector.prototype.baseline = function () {
    return this.open.length < this.minOpenFrames ? null : median(this.open);
  };
  BlinkDetector.prototype.push = function (e) { this.open.push(e); if (this.open.length > 15) this.open.shift(); };
  BlinkDetector.prototype.update = function (ear, t) {
    if (ear === null || ear === undefined) { this.closedAt = null; return false; }
    var base = this.baseline();
    if (this.waitOpen) { if (base !== null && ear > base * this.openRatio) this.waitOpen = false; return false; }
    if (base === null) { if (ear > this.absClose) this.push(ear); return false; }
    if (this.closedAt === null) {
      if (ear < base * this.closeRatio) this.closedAt = t; else this.push(ear);
      return false;
    }
    if (t - this.closedAt > this.maxClosedS) { this.closedAt = null; this.waitOpen = true; return false; }
    if (ear > base * this.openRatio) { this.closedAt = null; this.blinks++; return true; }
    return false;
  };

  /* One live attempt. update(face, distance|null, ear|null, tSeconds) -> status
     status.state: no_face | checking | blink | verified | mismatch | timeout ; status.final ends the attempt */
  function LiveVerifier(tolerance, o) {
    o = o || {};
    this.tol = tolerance; this.window = o.window || 5; this.need = o.need || 4;
    if (this.need > this.window) throw new Error("need must be <= window");
    this.timeoutS = o.timeoutS || 15; this.blinkTimeoutS = o.blinkTimeoutS || 8;
    this.blink = new BlinkDetector(o.blink);
    this.d = []; this.t0 = null; this.matchSince = null; this.blinked = false; this.last = null;
  }
  LiveVerifier.prototype.vote = function () {
    if (this.d.length < this.window) return null;
    var tol = this.tol, hits = this.d.filter(function (x) { return x <= tol; }).length;
    if (hits >= this.need) return true;
    if (this.window - hits >= this.need) return false;
    return null;
  };
  function S(state, label, distance, final, reason) {
    return { state: state, label: label, distance: distance === undefined ? null : distance, final: !!final, reason: reason || "", ok: state === "verified" };
  }
  LiveVerifier.prototype.update = function (face, distance, ear, t) {
    if (this.last && this.last.final) return this.last;
    if (this.t0 === null) this.t0 = t;
    var st;
    if (!face) {
      this.d = []; this.matchSince = null; this.blink.update(null, t);
      st = S("no_face", "Look at the camera");
    } else {
      if (this.blink.update(ear, t)) this.blinked = true;
      if (distance !== null && distance !== undefined) { this.d.push(distance); if (this.d.length > this.window) this.d.shift(); }
      var v = this.vote(), med = median(this.d), m = med === null ? "" : med.toFixed(2);
      if (v === false) st = S("mismatch", "Not matching \u2717 " + m, med, true, "face does not match");
      else if (v === true) {
        if (this.matchSince === null) this.matchSince = t;
        if (this.blinked) st = S("verified", "Verified \u2713 " + m, med, true);
        else if (t - this.matchSince > this.blinkTimeoutS) st = S("timeout", "No blink: photo?", med, true, "matching face but no blink (static photo?)");
        else st = S("blink", "Blink to confirm (" + m + ")", med);
      } else st = S("checking", "Checking\u2026", med);
    }
    if (!st.final && t - this.t0 > this.timeoutS)
      st = S("timeout", "Time is up", st.distance, true, st.state === "no_face" ? "no face found" : "could not verify in time");
    this.last = st;
    return st;
  };

  var api = { eyeAspectRatio: eyeAspectRatio, meanEar: meanEar, BlinkDetector: BlinkDetector, LiveVerifier: LiveVerifier, median: median };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.BankLive = api;
})(typeof window !== "undefined" ? window : globalThis);
