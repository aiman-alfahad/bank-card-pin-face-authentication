/* Live ATM face check: liveness (blink, or "close your eyes, then open" on slow computers) + vote over a
   few frames + a confirming match after the liveness step, time-boxed. Same rules as bankface/liveness.py.
   Pure logic: no camera, no DOM. */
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
  /* overlap of two boxes {x,y,width,height} (intersection over union) */
  function iou(a, b) {
    if (!a || !b) return 0;
    var x1 = Math.max(a.x, b.x), y1 = Math.max(a.y, b.y), x2 = Math.min(a.x + a.width, b.x + b.width), y2 = Math.min(a.y + a.height, b.y + b.height);
    var i = Math.max(0, x2 - x1) * Math.max(0, y2 - y1), u = a.width * a.height + b.width * b.height - i;
    return u > 0 ? i / u : 0;
  }

  /* One blink = open -> (at least ONE low frame) -> open again within maxClosedS seconds.
     "Low" is relative to the person's own open-eye EAR (median of recent open frames). */
  function BlinkDetector(o) {
    o = o || {};
    this.dipRatio = o.dipRatio || 0.78; this.reopenRatio = o.reopenRatio || 0.88;
    this.absClose = o.absClose || 0.16; this.minOpenFrames = o.minOpenFrames || 2;
    this.maxClosedS = o.maxClosedS || 2.5; this.history = o.history || 12;
    this.open = []; this.closedAt = null; this.waitOpen = false; this.blinks = 0; this.phase = "open";
  }
  BlinkDetector.prototype.baseline = function () {
    return this.open.length < this.minOpenFrames ? null : median(this.open);
  };
  BlinkDetector.prototype.push = function (e) { this.open.push(e); if (this.open.length > this.history) this.open.shift(); };
  BlinkDetector.prototype.update = function (ear, t) {
    if (ear === null || ear === undefined) { this.closedAt = null; this.phase = "open"; return false; }   // face lost: cancel a half blink
    var base = this.baseline();
    if (this.waitOpen) { if (base !== null && ear > base * this.reopenRatio) this.waitOpen = false; return false; }
    if (base === null) { if (ear > this.absClose) this.push(ear); return false; }
    if (this.closedAt === null) {
      if (ear < base * this.dipRatio || ear < this.absClose) { this.closedAt = t; this.phase = "closed"; } else this.push(ear);
      return false;
    }
    if (t - this.closedAt > this.maxClosedS) { this.closedAt = null; this.waitOpen = true; this.phase = "open"; return false; }   // eyes covered
    if (ear > base * this.reopenRatio) { this.closedAt = null; this.phase = "open"; this.blinks++; return true; }
    return false;
  };

  /* Held challenge for slow computers (under ~3 analysed frames/s, where a quick blink falls between two
     frames): "close your eyes until the beep, then open them". The closed state lasts long enough to be
     seen on at least one frame, then the eyes must be seen open again. A photo never closes its eyes.
     One open frame is enough as the baseline (the match frames before the challenge provide it). */
  function HoldEyesDetector(o) {
    o = o || {};
    BlinkDetector.call(this, { dipRatio: o.dipRatio || 0.75, reopenRatio: o.reopenRatio || 0.85, absClose: o.absClose || 0.16,
      minOpenFrames: o.minOpenFrames || 1, maxClosedS: o.maxClosedS || 60, history: o.history || 12 });
  }
  HoldEyesDetector.prototype = Object.create(BlinkDetector.prototype);

  /* One live attempt, time-boxed. update(face, distance|null, ear|null, tSeconds, box?) -> status
     status.state: no_face | checking | blink | open_eyes | confirm | verified | mismatch | no_blink | timeout
       mismatch = the face does NOT match the card's template (another person); reason has the distance;
       no_blink = LIVENESS failed: the face matched but never blinked / never closed its eyes (a photo?).
     status.final ends the attempt; status.remaining = seconds left; status.step = text for the step bar.
     o.mode: "blink" (fast computers) or "hold" (slow ones: close the eyes until the beep, then open). */
  function LiveVerifier(tolerance, o) {
    o = o || {};
    this.tol = tolerance; this.window = o.window || 3; this.need = o.need || 2;
    if (this.need > this.window) throw new Error("need must be <= window");
    this.mode = o.mode === "hold" ? "hold" : "blink";
    this.attemptS = o.attemptS || 10; this.blinkTimeoutS = o.blinkTimeoutS || 6; this.minBlinkS = o.minBlinkS || 3;
    this.blink = this.mode === "hold" ? new HoldEyesDetector(o.blink) : new BlinkDetector(o.blink);
    this.confirm = o.confirm !== false;   // after the liveness step: one more matching frame of the SAME face
    this.confirmS = o.confirmS || 2;      // time allowed for that confirming frame
    this.d = []; this.t0 = null; this.matchSince = null; this.blinked = false; this.last = null; this.box = null; this.liveAt = null;
  }
  LiveVerifier.prototype.vote = function () {
    if (this.d.length < this.window) return null;
    var tol = this.tol, hits = this.d.filter(function (x) { return x <= tol; }).length;
    if (hits >= this.need) return true;
    if (this.window - hits >= this.need) return false;
    return null;
  };
  /* Does the next frame need a face descriptor (the expensive network)? Only until the match is decided,
     and once more after the liveness step, to confirm it is still the same matching face. In between, the
     cheaper landmarks are enough for the eyes. */
  LiveVerifier.prototype.wantDescriptor = function () {
    if (this.matchSince === null) return true;
    return this.blinked && this.confirm;
  };
  LiveVerifier.prototype.deadline = function () {
    var end = this.t0 + this.attemptS;
    if (this.matchSince !== null) end = Math.min(this.matchSince + this.blinkTimeoutS, Math.max(end, this.matchSince + this.minBlinkS));
    if (this.blinked && this.liveAt !== null) end = Math.max(end, this.liveAt + this.confirmS);   // time for the confirming frame
    return end;
  };
  function S(state, label, distance, final, reason, step) {
    return { state: state, label: label, distance: distance === undefined ? null : distance, final: !!final,
      reason: reason || "", ok: state === "verified", step: step || "", remaining: 0 };
  }
  LiveVerifier.prototype.reset = function (t) { this.d = []; this.matchSince = null; this.blinked = false; this.blink.update(null, t); };
  LiveVerifier.prototype.update = function (face, distance, ear, t, box) {
    if (this.last && this.last.final) return this.last;
    if (this.t0 === null) this.t0 = t;
    var st, hold = this.mode === "hold", hasD = distance !== null && distance !== undefined;
    // the same face must stay in view: a jump to another place in the picture restarts the check
    if (face && box && this.box && iou(box, this.box) < 0.2) this.reset(t);
    this.box = face ? (box || this.box) : null;
    if (!face) {
      this.reset(t);
      st = S("no_face", "Looking for your face", null, false, "", "Step 1: looking for your face");
    } else if (this.matchSince !== null && this.blinked && this.confirm && hasD) {
      var med2 = median(this.d.concat([distance]));
      if (distance <= this.tol) st = S("verified", "VERIFIED \u2713 " + med2.toFixed(2), med2, true, "", "Result");
      else st = S("mismatch", "NOT MATCHING \u2717 " + distance.toFixed(2), distance, true,
        "face mismatch after the liveness step: distance " + distance.toFixed(3) + " > " + this.tol.toFixed(2), "Result");
    } else {
      if (this.blink.update(ear, t) && this.matchSince !== null) { this.blinked = true; this.liveAt = t; }
      if (hasD && this.matchSince === null) { this.d.push(distance); if (this.d.length > this.window) this.d.shift(); }
      var v = this.matchSince !== null ? true : this.vote(), med = median(this.d), m = med === null ? "" : " " + med.toFixed(2);
      if (v === false) st = S("mismatch", "NOT MATCHING \u2717" + m, med, true, "face mismatch: distance " + med.toFixed(3) + " > " + this.tol.toFixed(2), "Result");
      else if (v === true) {
        if (this.matchSince === null) this.matchSince = t;
        if (this.blinked && !this.confirm) st = S("verified", "VERIFIED \u2713" + m, med, true, "", "Result");
        else if (this.blinked) st = S("confirm", "Live \u2713 confirming\u2026", med, false, "", "Step 3: confirming it is still you");
        else if (hold && this.blink.phase === "closed") st = S("open_eyes", "Eyes closed \u2713 now OPEN", med, false, "", "Step 2: now open your eyes");
        else if (hold) st = S("blink", "Matched" + m + ": close your eyes", med, false, "", "Step 2: close your eyes until the beep, then open them");
        else st = S("blink", "Matched" + m + ": now blink", med, false, "", "Step 2: face matched, now blink");
      } else st = S("checking", "Checking\u2026" + m, med, false, "", "Step 1: checking your face");
    }
    if (!st.final && t >= this.deadline()) {
      if (st.state === "blink" || st.state === "open_eyes" || st.state === "confirm") {
        st = S("no_blink", "LIVENESS FAILED: " + (hold ? "eyes not closed" : "no blink"), st.distance, true,
          "liveness failed: the face matched (distance " + (st.distance === null ? "-" : st.distance.toFixed(3)) + ") but " +
          (hold ? "the eyes were not seen closed and open again" : "no blink was seen") + " (a photo?)", "Result");
      } else st = S("timeout", "Time is up", st.distance, true, st.state === "no_face" ? "no face found" : "could not verify in time", "Result");
    }
    st.remaining = Math.max(0, this.deadline() - t);
    this.last = st;
    return st;
  };

  /* Time box and challenge for a measured speed (analysed frames per second): the liveness step gets
     time for at least ~6 analysed frames (6 s minimum, 20 s maximum); the "hold" challenge below 3 frames/s. */
  function optionsForFps(fps) {
    var f = fps > 0 ? fps : 1, frameS = 1 / f, clamp = function (x, a, b) { return Math.max(a, Math.min(b, x)); };
    var blinkS = clamp(6 * frameS, 6, 20);
    return { mode: f < 3 ? "hold" : "blink", attemptS: clamp(8 * frameS, 10, 25), blinkTimeoutS: blinkS,
      minBlinkS: Math.min(blinkS, clamp(4 * frameS, 3, 20)), confirmS: clamp(2.5 * frameS, 2, 10) };
  }

  var api = { eyeAspectRatio: eyeAspectRatio, meanEar: meanEar, BlinkDetector: BlinkDetector, HoldEyesDetector: HoldEyesDetector,
    LiveVerifier: LiveVerifier, median: median, iou: iou, optionsForFps: optionsForFps };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.BankLive = api;
})(typeof window !== "undefined" ? window : globalThis);
