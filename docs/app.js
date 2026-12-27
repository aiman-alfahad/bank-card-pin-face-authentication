/* Bank branch + ATM simulation. Everything stays in this page's memory (no storage, no network). */
(function () {
  "use strict";
  if (typeof document === "undefined") return;
  var $ = function (id) { return document.getElementById(id); };
  var BC = window.BankCrypto, R = window.RESULTS || null;
  var TEST_CARDS = [
    ["4111111111111111", "Visa test card"],
    ["4012888888881881", "Visa test card"],
    ["5555555555554444", "Mastercard test card"]
  ];
  var MAX_PIN_TRIES = 3, MAX_FACE_ATTEMPTS = 3;
  function mask(pan) { return pan.slice(0, 4) + " **** **** " + pan.slice(-4); }

  /* ---------------- the bank (in memory) ---------------- */
  var bank = { hsmKey: BC.random(32), records: {} };   // records by masked PAN (for the demo UI)
  var log = [];
  function audit(event, card, extra) {
    var t = new Date().toTimeString().slice(0, 8);
    log.unshift(t + "  " + event + (card ? "  " + card : "") + (extra ? "  " + extra : ""));
    $("aLog").innerHTML = log.slice(0, 200).map(function (l) { return "<div>" + l.replace(/&/g, "&amp;").replace(/</g, "&lt;") + "</div>"; }).join("");
  }

  /* ---------------- enrolment ---------------- */
  var enrolFace = null, enrolMeta = null;
  var fe = new window.BankFace.EnrolSlot("fE", function (desc, meta) { enrolFace = desc; enrolMeta = meta; checkEnrol(); });
  TEST_CARDS.forEach(function (c) {
    var o = document.createElement("option"); o.value = c[0]; o.textContent = mask(c[0]) + " (" + c[1] + ")"; $("eCard").appendChild(o);
  });
  function pinMsg() {
    var p = $("ePin").value, q = $("ePin2").value;
    if (!p) return "";
    var e = BC.pinProblem(p);
    if (e) return e;
    if (q && q !== p) return "The two PINs do not match.";
    return q ? "" : "Repeat the PIN.";
  }
  function checkEnrol() {
    var m = pinMsg();
    $("ePinSt").textContent = m; $("ePinSt").className = "status" + (m && m !== "Repeat the PIN." ? " bad" : "");
    $("eEnrol").disabled = !(enrolFace && $("ePin").value && !m);
  }
  ["ePin", "ePin2"].forEach(function (id) {
    $(id).addEventListener("input", function () { this.value = this.value.replace(/\D/g, "").slice(0, 6); checkEnrol(); });
  });

  function enrol(pan, pin, name, desc, meta) {
    var masked = mask(pan), tpl = BC.templateBytes(desc), pinSalt = BC.random(16), rec = { masked: masked, pan: pan };
    $("eSt").textContent = "Encrypting the face template with a key derived from the PIN…"; $("eSt").className = "status";
    return BC.cardId(bank.hsmKey, pan).then(function (cid) {
      rec.cardId = cid;
      return BC.pinHash(pin, pinSalt, bank.hsmKey);
    }).then(function (h) {
      rec.pinSalt = pinSalt; rec.pinHash = h;
      return BC.seal(tpl, pin, rec.cardId, bank.hsmKey);
    }).then(function (sealed) {
      rec.sealed = sealed; rec.customer = name || "customer"; rec.status = "active"; rec.reason = ""; rec.pinFailures = 0;
      rec.person = meta && meta.example ? meta.example.person : "upload";
      rec.source = !meta ? "photo" : meta.source === "camera" ? "live camera, " + (meta.frames || 1) + " frames averaged" :
        (meta.source === "example" ? "example portrait" : "officer photo") + (meta.detector ? " (" + meta.detector + " detector)" : "");
      var again = !!bank.records[masked];
      bank.records[masked] = rec;
      audit(again ? "re-enrolled (old template replaced)" : "enrolled", masked, rec.customer + " · " + rec.source);
      $("eSt").textContent = (again ? "Re-enrolled " : "Enrolled ") + masked + " for " + rec.customer + " (" + rec.source + "). Go to the ATM below."; $("eSt").className = "status ok";
      showRecord(rec); refreshCards(masked);
      return rec;
    });
  }
  function recordJson(rec) {
    return {
      card_id: rec.cardId, masked: rec.masked, customer: rec.customer, status: rec.status,
      pin: { kdf: "PBKDF2-HMAC-SHA256 (browser; Python uses scrypt)", iterations: BC.ITER, salt: BC.b64(rec.pinSalt), hash: BC.b64(rec.pinHash) },
      face_template: { cipher: "AES-256-GCM", kdf: "PBKDF2-HMAC-SHA256+HKDF", iterations: rec.sealed.iter,
        key_salt: BC.b64(rec.sealed.keySalt), nonce: BC.b64(rec.sealed.nonce), ciphertext: BC.b64(rec.sealed.ct) }
    };
  }
  function showRecord(rec) { $("eRecord").textContent = JSON.stringify(recordJson(rec), null, 2); $("eExport").disabled = false; lastShown = rec; }
  var lastShown = null;
  $("eExport").addEventListener("click", function () {
    if (!lastShown) return;
    var blob = new Blob([JSON.stringify(recordJson(lastShown), null, 2)], { type: "application/json" });
    var a = document.createElement("a"); a.href = URL.createObjectURL(blob);
    a.download = "bank-record-" + lastShown.masked.slice(-4) + ".json";
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 2000);
  });
  $("eEnrol").addEventListener("click", function () {
    $("eEnrol").disabled = true;
    enrol($("eCard").value, $("ePin").value, $("eName").value.trim(), enrolFace, enrolMeta)
      .catch(function (e) { $("eSt").textContent = "Error: " + e.message; $("eSt").className = "status bad"; })
      .then(function () { $("ePin").value = ""; $("ePin2").value = ""; checkEnrol(); });
  });
  $("eQuick").addEventListener("click", function () {
    $("eQuick").disabled = true;
    $("eCard").value = TEST_CARDS[0][0]; $("eName").value = "Example Customer";
    fe.useExample(window.BankFace.EXAMPLES[0]).then(function (desc) {
      if (!desc) throw new Error("no face found in the example");
      return enrol(TEST_CARDS[0][0], "5821", "Example Customer", desc, { example: window.BankFace.EXAMPLES[0] });
    }).then(function () {
      $("eSt").textContent = "Enrolled card 4111 **** **** 1111 with PIN 5821 and the Obama 2012 portrait. Now use the ATM.";
    }).catch(function (e) { $("eSt").textContent = "Error: " + e.message; $("eSt").className = "status bad"; })
      .then(function () { $("eQuick").disabled = false; });
  });

  /* ---------------- ATM ---------------- */
  var atm = { state: "idle", rec: null, pin: "", template: null, faceAttempts: 0 };
  function screen(big, small, cls, dots) {
    $("aScreen").className = "screen" + (cls ? " " + cls : "");
    $("aScreen").innerHTML = "<div class='big'></div><div class='dots'></div><div class='small'></div>";
    $("aScreen").querySelector(".big").textContent = big;
    $("aScreen").querySelector(".small").textContent = small || "";
    $("aScreen").querySelector(".dots").textContent = dots || "";
    if (!dots) $("aScreen").querySelector(".dots").style.display = "none";
  }
  function refreshCards(select) {
    var s = $("aCard"); s.innerHTML = "";
    var keys = Object.keys(bank.records);
    if (!keys.length) { var o = document.createElement("option"); o.textContent = "(no enrolled cards)"; o.value = ""; s.appendChild(o); }
    keys.forEach(function (k) {
      var r = bank.records[k], o = document.createElement("option");
      o.value = k; o.textContent = k + " - " + r.customer + (r.status === "blocked" ? " (blocked)" : "");
      s.appendChild(o);
    });
    if (select) s.value = select;
    if (atm.state === "idle") screen("Welcome", keys.length ? "Choose a card and press “Insert card”." : "Enrol a customer first, then insert the card.");
  }
  function tol() { return parseFloat($("aTol").value); }
  function setButtons() {
    var auth = atm.state === "auth";
    $("aW100").hidden = !auth; $("aW500").hidden = !auth;
    $("aInsert").textContent = atm.state === "idle" ? "Insert card" : "Eject card";
  }
  function eject(msg) {
    stopAtmCamera();
    $("aAgain").hidden = true; $("aRetry").hidden = true;
    if (atm.rec) audit("card ejected", atm.rec.masked);
    atm = { state: "idle", rec: null, pin: "", template: null, faceAttempts: 0 };
    setButtons();
    refreshCards($("aCard").value);
    if (msg) screen(msg[0], msg[1], msg[2]);
  }
  $("aInsert").addEventListener("click", function () {
    if (atm.state !== "idle") { eject(["Card ejected", "Thank you."]); return; }
    var rec = bank.records[$("aCard").value];
    if (!rec) { screen("No card", "Enrol a customer at the branch first.", "bad"); return; }
    if (rec.status === "blocked") { audit("blocked card inserted", rec.masked); screen("Card blocked", rec.reason + ". Please visit your branch.", "bad"); return; }
    atm.state = "pin"; atm.rec = rec; atm.pin = "";
    clearResult();
    audit("card inserted", rec.masked);
    warmUp();
    screen("Enter your PIN", "then press OK", "", " ");
    setButtons();
  });
  ["1", "2", "3", "4", "5", "6", "7", "8", "9", "CLR", "0", "OK", "CANCEL"].forEach(function (k) {
    var b = document.createElement("button"); b.type = "button"; b.textContent = k === "CANCEL" ? "Cancel" : k === "CLR" ? "Clear" : k;
    if (k === "OK") b.className = "k-ok"; if (k === "CLR") b.className = "k-clr"; if (k === "CANCEL") { b.className = "k-cancel"; b.style.gridColumn = "1 / -1"; }
    b.addEventListener("click", function () { key(k); });
    $("aKeys").appendChild(b);
  });
  var pinBusy = false;
  function key(k) {
    if (k === "CANCEL") { if (atm.state !== "idle") eject(["Cancelled", "Card ejected."]); return; }
    if (atm.state !== "pin" || pinBusy) return;
    if (k === "CLR") atm.pin = "";
    else if (k === "OK") { submitPin(); return; }
    else if (atm.pin.length < 6) atm.pin += k;
    screen("Enter your PIN", "then press OK", "", atm.pin.replace(/./g, "•") || " ");
  }
  function submitPin() {
    var rec = atm.rec, pin = atm.pin;
    atm.pin = ""; pinBusy = true;
    screen("Checking PIN…", "", "", " ");
    BC.pinHash(pin, rec.pinSalt, bank.hsmKey).then(function (h) {
      if (!/^\d{4,6}$/.test(pin) || !BC.eqBytes(h, rec.pinHash)) {
        rec.pinFailures++;
        audit("PIN wrong", rec.masked, "failures=" + rec.pinFailures);
        if (rec.pinFailures >= MAX_PIN_TRIES) {
          rec.status = "blocked"; rec.reason = "3 wrong PINs"; audit("CARD BLOCKED", rec.masked, rec.reason);
          eject(["Card blocked", "Wrong PIN 3 times.", "bad"]);
          return;
        }
        var left = MAX_PIN_TRIES - rec.pinFailures;
        screen("Wrong PIN", left + (left === 1 ? " try" : " tries") + " left. Enter your PIN.", "bad", " ");
        return;
      }
      rec.pinFailures = 0;
      audit("PIN ok", rec.masked);
      return BC.open(rec.sealed, pin, rec.cardId, bank.hsmKey).then(function (bytes) {
        atm.template = BC.templateFromBytes(bytes);
        atm.state = "face"; atm.faceAttempts = 0;
        audit("face template decrypted (in memory)", rec.masked);
        screen("PIN correct", "Look at the camera. The live check starts now (" + MAX_FACE_ATTEMPTS + " attempts).", "ok");
        startAtmCamera();
      }, function () {
        rec.status = "blocked"; rec.reason = "face template could not be decrypted";
        audit("CARD BLOCKED", rec.masked, rec.reason);
        eject(["Security error", "Card retained.", "bad"]);
      });
    }).catch(function (e) { screen("Error", e.message, "bad"); })
      .then(function () { pinBusy = false; });
  }
  /* ---------------- live ATM camera: box + result above it, time-boxed attempts, FINAL result ---------------- */
  var BL = window.BankLive, verifier = null, lastState = "", attemptStart = 0;
  var GREEN = "#2ea043", RED = "#e5534b", AMBER = "#f2cc60", WHITE = "#e9f5ec";
  function camStatus(msg, cls) { $("aCamSt").textContent = msg; $("aCamSt").className = "status" + (cls ? " " + cls : ""); }
  function stepBar(text, secs, cls) {
    var el = $("aStep");
    el.hidden = !text; el.className = "stepbar" + (cls ? " " + cls : "");
    el.querySelector(".st-text").textContent = text || "";
    el.querySelector(".st-time").textContent = secs === null || secs === undefined ? "" : Math.ceil(secs) + " s";
  }
  function engineName(i) {
    if (i.backend === "webgl") return "webgl (GPU)";
    if (i.backend === "wasm") return "wasm" + (i.simd ? " SIMD" : "") + " (no GPU)";
    if (i.backend === "cpu") return "cpu (slow: no GPU, no WebAssembly)";
    return i.backend || "loading";
  }
  function slowNote() {
    var i = window.BankFace.info || {}, f = atmCam.fps(), slow = i.backend === "cpu" || i.backend === "wasm" && f > 0 && f < 2;
    $("aSlow").hidden = !slow;
    return slow;
  }
  function debugLine() {
    var i = window.BankFace.info || {}, f = atmCam.fps();
    $("aDbg").textContent = "face engine: " + engineName(i) + " · " + (i.model || "") + (f ? " · " + f.toFixed(1) + " frames/s" : "") +
      (i.frameMs ? " · " + i.frameMs + " ms/frame" : "") + (i.warmupMs ? " · warm-up " + i.warmupMs + " ms" : "") +
      (verifier ? " · check: " + (verifier.mode === "hold" ? "close-eyes (slow computer)" : "blink") : "");
    slowNote();
  }
  function warmUp() {
    var w = window.BankFace.warmUp;
    if (!w) return;
    $("aDbg").textContent = "face engine: preparing while you type the PIN…";
    Promise.resolve(w()).then(debugLine, function (e) { $("aDbg").textContent = "face engine error: " + e.message; });
  }
  var atmCam = new window.BankFace.LiveCam({
    wrap: $("aLive"), video: $("aVid"), overlay: $("aOv"), encodeEvery: 1,
    wantDescriptor: function () { return !verifier || verifier.wantDescriptor(); },
    onStatus: function (m, cls) {
      camStatus(m, cls);
      if (cls === "bad" && atm.state === "face") {
        $("aRetry").hidden = false; stepBar("");
        screen("Camera needed", "The ATM checks your face on the live camera only (no photo upload). " + m, "bad");
      }
    },
    onFrame: atmFrame
  });
  /* speed of this computer: measured frames/s of the live loop, else the warm-up estimate */
  function measuredFps() {
    // the slower of: the last live session's speed and the warm-up estimate (more time is the safe side)
    var f = atmCam.fps(), i = window.BankFace.info || {}, w = i.frameMs ? 1000 / i.frameMs : 0;
    if (f > 0 && w > 0) return Math.min(f, w);
    return f || w;
  }
  function liveOptions() {
    var o = BL.optionsForFps(measuredFps()), extra = (window.BankDemo && window.BankDemo.liveOptions) || {};
    Object.keys(extra).forEach(function (k) { o[k] = extra[k]; });
    return o;
  }
  function newVerifier() { verifier = new BL.LiveVerifier(tol(), liveOptions()); lastState = ""; }
  function attemptText() { return "Attempt " + (atm.faceAttempts + 1) + " of " + MAX_FACE_ATTEMPTS; }
  function startAtmCamera() {
    newVerifier(); $("aRetry").hidden = true; $("aAgain").hidden = true;
    stepBar(attemptText() + " · opening the camera…", null);
    atmCam.start().then(function (ok) {
      if (ok) {
        camStatus(verifier.mode === "hold" ? "Camera on. Look at it; when asked, close your eyes until the beep, then open them." : "Camera on. Look at it; blink when asked.", "ok");
        audit("live camera opened", atm.rec ? atm.rec.masked : "", "check: " + verifier.mode + ", time box " + Math.round(verifier.attemptS) + " s");
        debugLine();
      }
    });
  }
  function stopAtmCamera() { if (atmCam.running() || !$("aLive").hidden) atmCam.stop(); stepBar(""); }
  $("aRetry").addEventListener("click", function () { if (atm.state === "face") startAtmCamera(); });
  $("aAgain").addEventListener("click", function () { if (atm.state === "face") { clearResult(); startAtmCamera(); } });
  function look(st) {
    var c = st.state === "verified" ? GREEN : (st.state === "mismatch" || st.state === "timeout" || st.state === "no_blink") ? RED :
      (st.state === "blink" || st.state === "open_eyes" || st.state === "confirm") ? AMBER : WHITE;
    return { label: st.label, color: c, text: c === RED ? "#fff" : "#06140b" };
  }
  function atmFrame(r) {
    if (atm.state !== "face" || !verifier) return null;
    var face = !!r.box, d = face && r.descriptor ? BC.distance(atm.template, r.descriptor) : null;
    var ear = face && r.leftEye && r.rightEye ? BL.meanEar(r.leftEye, r.rightEye) : null;
    var st = verifier.update(face, d, ear, r.t, r.box || null);
    if (!st.final) {
      stepBar(attemptText() + " · " + st.step, st.remaining, st.state === "blink" || st.state === "open_eyes" ? "warn" : "");
      if (st.state !== lastState) {
        lastState = st.state;
        if (st.state === "blink" && verifier.mode === "hold") { screen("Close your eyes", "Your face matches. Close your eyes and keep them closed until you hear the beep, then open them.", ""); camStatus("Face matches: close your eyes until the beep (a photo cannot).", "warn"); }
        else if (st.state === "open_eyes") { window.BankFace.beep(); screen("Open your eyes", "Eyes closed seen. Open your eyes and look at the camera.", ""); camStatus("Beep: open your eyes now.", "warn"); }
        else if (st.state === "confirm") camStatus("Liveness OK: confirming it is still you…", "ok");
        else if (st.state === "blink") { screen("Blink now", "Your face matches. Close your eyes briefly, then open them.", ""); camStatus("Face matches: now blink (a photo cannot).", "warn"); }
        else if (st.state === "checking") camStatus("Checking your face on the live video…");
        else if (st.state === "no_face") camStatus("No face yet: look straight at the camera.");
      }
      debugLine();
      return look(st);
    }
    var lk = look(st);
    atmCam.finish(r, lk);          // decision made: freeze the frame and turn the camera OFF now
    debugLine();
    faceOutcome(st);
    return lk;
  }
  /* ---------------- the final result panel + printable receipt ---------------- */
  var receipt = null;
  function clearResult() { receipt = null; $("aResult").hidden = true; $("aResult").className = "result"; }
  function showResult(kind, title, lines, note) {
    receipt = { kind: kind, title: title, lines: lines.slice(), note: note || "" };
    renderResult();
  }
  function renderResult() {
    if (!receipt) return;
    var el = $("aResult");
    el.hidden = false; el.className = "result " + receipt.kind;
    el.querySelector(".r-title").textContent = receipt.title;
    el.querySelector(".r-lines").innerHTML = receipt.lines.map(function (l) {
      return "<div><span>" + esc(l[0]) + "</span><b>" + esc(l[1]) + "</b></div>";
    }).join("");
    el.querySelector(".r-note").textContent = receipt.note;
  }
  function esc(x) { return String(x).replace(/&/g, "&amp;").replace(/</g, "&lt;"); }
  function addReceiptLine(k, v, note) { if (!receipt) return; receipt.lines.push([k, v]); if (note !== undefined) receipt.note = note; renderResult(); }
  $("aPrint").addEventListener("click", function () { if (receipt) window.print(); });
  function stamp() { var d = new Date(); return d.toLocaleDateString("en-GB") + " " + d.toTimeString().slice(0, 8); }

  function faceOutcome(st) {
    var rec = atm.rec, hold = verifier && verifier.mode === "hold";
    var counted = st.state !== "timeout";      // nobody seen / no decision in time: not counted as a failed attempt
    if (counted) atm.faceAttempts++;
    stepBar("");
    var left = MAX_FACE_ATTEMPTS - atm.faceAttempts, t = tol();
    var dtxt = st.distance === null ? "- (no decision)" : st.distance.toFixed(3) + (st.distance <= t ? " \u2264 " : " > ") + t.toFixed(2) + (st.distance <= t ? " (match)" : " (no match)");
    var live = st.ok ? (hold ? "eyes closed + opened: OK" : "blink: OK") : st.state === "no_blink" ? "FAILED: " + (hold ? "eyes not seen closed and open again" : "no blink seen") :
      st.state === "mismatch" ? "not reached (face did not match)" : "not reached";
    var i = window.BankFace.info || {}, f = atmCam.fps();
    var base = [["Card", rec.masked], ["Customer", rec.customer], ["Time", stamp()], ["Face distance", dtxt], ["Tolerance", t.toFixed(2)], ["Liveness", live],
      ["Template", rec.source || "-"], ["Engine", engineName(i) + (f ? ", " + f.toFixed(1) + " frames/s" : "")]];
    if (st.ok) {
      atm.state = "auth"; atm.template = null;
      audit("FACE VERIFIED (live, " + (hold ? "eyes closed+opened" : "blink") + " seen)", rec.masked, "distance " + st.distance.toFixed(3) + " tol " + t.toFixed(2));
      showResult("ok", "\u2705 VERIFIED \u2014 access granted", base.concat([["Attempt", atm.faceAttempts + " of " + MAX_FACE_ATTEMPTS], ["Camera", "off"]]),
        "Choose an amount on the ATM.");
      screen("Face verified", "Live face matches and the liveness check passed. Choose an amount.", "ok");
      camStatus("Verified. The camera is now off.", "ok");
      setButtons();
      return;
    }
    var nf = st.reason === "no face found", photo = st.state === "no_blink";
    var why = photo ? "LIVENESS FAILED: " + (hold ? "eyes not closed and reopened" : "No blink detected") + " (a photo is not accepted)" : nf ? "No face seen in time" :
      st.state === "mismatch" ? "FACE MISMATCH: distance " + st.distance.toFixed(3) + " > " + t.toFixed(2) : "Could not verify in time";
    audit(nf ? "no face (not counted)" : photo ? "LIVENESS FAILED (" + (hold ? "eyes not closed" : "no blink") + ")" : st.state === "mismatch" ? "face MISMATCH" : "face check timed out (not counted)",
      rec.masked, (st.distance === null ? "" : "distance " + st.distance.toFixed(3)) + " tol " + t.toFixed(2));
    var advice = "";
    if (photo) advice = hold ? "Tip: close your eyes fully and keep them closed until the beep (about 2-4 s), then open them." : "Tip: blink once, clearly, while looking at the camera.";
    else if (st.state === "mismatch") advice = "If this is really you: face the camera in good, even light, or re-enrol at the branch with \u201cLive camera\u201d (same camera as the ATM).";
    if (slowNote() && (photo || !counted)) advice += " Your browser runs the face model without the graphics card (slow).";
    var lines = base.concat([["Reason", why], ["Attempt", counted ? atm.faceAttempts + " of " + MAX_FACE_ATTEMPTS : "not counted (no decision)"], ["Camera", "off"]]);
    if (left <= 0) {
      rec.status = "blocked";
      rec.reason = photo ? "PIN correct but no live face (photo?): suspected stolen card and PIN" : "PIN correct but face not verified: suspected stolen card and PIN";
      audit("CARD BLOCKED", rec.masked, rec.reason);
      showResult("bad", "\u26d4 CARD BLOCKED", lines, "3 failed face checks after a correct PIN. The bank has been alerted.");
      var w2 = photo ? "the face never blinked (a photo?)" : nf ? "no face was seen" : "the face was not verified";
      eject(["DENIED: card blocked", "The PIN was correct but " + w2 + " 3 times. The bank has been alerted.", "bad"]);
      return;
    }
    showResult("bad", "\u274c REJECTED \u2014 " + why, lines, left + " attempt" + (left > 1 ? "s" : "") + " left. Press \u201cTry again\u201d to reopen the camera." + (advice ? " " + advice : ""));
    screen("Face not verified", why + ". Attempt " + atm.faceAttempts + " of " + MAX_FACE_ATTEMPTS + ": " + left + " attempt" + (left > 1 ? "s" : "") + " left.", "bad");
    camStatus(why + ". The camera is off.", "bad");
    $("aAgain").hidden = false; $("aAgain").textContent = "Try again (" + left + " left)";
  }
  function withdraw(n) {
    if (atm.state !== "auth") return;
    audit("APPROVED: withdraw " + n, atm.rec.masked);
    var m = atm.rec.masked;
    addReceiptLine("Withdrawal", n + " approved", "Take your cash and card. Thank you.");
    atm.state = "done";
    eject(["APPROVED", "Withdraw " + n + ". Take your cash and card (" + m + ").", "ok"]);
  }
  $("aW100").addEventListener("click", function () { withdraw(100); });
  $("aW500").addEventListener("click", function () { withdraw(500); });
  $("aUnblock").addEventListener("click", function () {
    var rec = bank.records[$("aCard").value];
    if (!rec) return;
    rec.status = "active"; rec.reason = ""; rec.pinFailures = 0;
    audit("card unblocked at branch", rec.masked);
    refreshCards(rec.masked);
  });

  /* ---------------- tolerance + LFW numbers ---------------- */
  function pct(x) {
    if (x === 0) return "0%";
    if (x < 1e-4) return (100 * x).toExponential(1) + "%";
    return (100 * x).toFixed(x < 0.01 ? 3 : 1) + "%";
  }
  function renderNumbers() {
    var t = parseFloat($("tol").value);   // dlib tolerance (section 3), separate from the ATM's
    $("tolOut").textContent = t.toFixed(2);
    if (!R) return;
    var i = Math.round((t - R.tolerances[0]) / 0.01);
    i = Math.max(0, Math.min(R.tolerances.length - 1, i));
    var c = R.curves;
    $("sGen").textContent = pct(c.genuine_3[i]);
    $("sThief").textContent = pct(c.thief_3[i]);
    $("sLook").textContent = pct(c.lookalike_100[i]);
    $("sCard").textContent = pct(R.pin_guess_3_tries * c.thief_3[i]);
    $("sNote").textContent = "Without the face check, a thief with the card and PIN gets in 100% of the time; with the card only, " +
      pct(R.pin_guess_3_tries) + " (3 PIN guesses). Customers enrolled from one photo, tested with other photos of themselves.";
  }
  if (R) $("dsInfo").textContent = R.dataset.images.toLocaleString("en") + " photos of " + R.dataset.people.toLocaleString("en") + " people (LFW)";
  $("tol").addEventListener("input", renderNumbers);
  /* ATM tolerance: browser-model numbers measured on LFW (docs/browser_lfw.js) */
  var BR = window.BROWSER_LFW || null;
  function renderAtmTol() {
    var t = tol();
    $("aTolOut").textContent = t.toFixed(2);
    if (!BR) { $("aTolInfo").textContent = ""; return; }
    var i = Math.max(0, Math.min(BR.tolerances.length - 1, Math.round((t - BR.tolerances[0]) / 0.01)));
    $("aTolInfo").textContent = "Browser face model on LFW (" + BR.genuine.toLocaleString("en") + " same-person and " + BR.impostor.toLocaleString("en") +
      " different-person photo pairs) at " + t.toFixed(2) + ": the real person is rejected on " + pct(BR.frr[i]) + " of single comparisons, a stranger accepted on " +
      pct(BR.far[i]) + ". Default " + BR.default.toFixed(2) + " (" + BR.default_reason + ").";
  }
  if (BR) { $("aTol").value = BR.default.toFixed(2); }
  $("aTol").addEventListener("input", renderAtmTol);
  renderAtmTol();
  renderNumbers();
  refreshCards();
  setButtons();
  window.BankDemo = { bank: bank, atm: function () { return atm; }, enrol: enrol, key: key, log: log, camera: atmCam, liveOptions: null,
    receipt: function () { return receipt; } };
})();
