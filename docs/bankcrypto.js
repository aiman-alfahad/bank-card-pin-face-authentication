/* PIN hashing and PIN-bound template encryption with WebCrypto.
   Same template-key derivation, AAD and card-ID scheme as bankface/crypto.py:
     k_pin = PBKDF2-HMAC-SHA256(PIN, keySalt, 200000) ; key = HKDF-SHA256(k_pin, salt=hsmKey, info)
     ciphertext = AES-256-GCM(key, nonce, template512, aad="bankface/v1|card=<cardId>")
   The PIN hash uses PBKDF2 here (browsers have no scrypt); Python uses scrypt. */
(function (root) {
  "use strict";
  var ITER = 200000;
  function subtle() {
    var c = (root.crypto && root.crypto.subtle) ? root.crypto : (typeof crypto !== "undefined" ? crypto : null);
    if (!c || !c.subtle) throw new Error("WebCrypto is not available (the page must be served over https)");
    return c;
  }
  var te = new TextEncoder();
  function u8(x) { return x instanceof Uint8Array ? x : new Uint8Array(x); }
  function cat(a, b) { var o = new Uint8Array(a.length + b.length); o.set(a); o.set(b, a.length); return o; }
  function hex(b) { return Array.prototype.map.call(u8(b), function (x) { return ("0" + x.toString(16)).slice(-2); }).join(""); }
  function b64(b) { var s = ""; u8(b).forEach(function (x) { s += String.fromCharCode(x); }); return btoa(s); }
  function random(n) { var b = new Uint8Array(n); subtle().getRandomValues(b); return b; }

  function hmac(key, data) {
    var c = subtle();
    return c.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"])
      .then(function (k) { return c.subtle.sign("HMAC", k, data); }).then(u8);
  }
  function pbkdf2(pass, salt, iter) {
    var c = subtle();
    return c.subtle.importKey("raw", pass, "PBKDF2", false, ["deriveBits"])
      .then(function (k) { return c.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: salt, iterations: iter }, k, 256); })
      .then(u8);
  }
  function hkdf(ikm, salt, info) {
    var c = subtle();
    return c.subtle.importKey("raw", ikm, "HKDF", false, ["deriveBits"])
      .then(function (k) { return c.subtle.deriveBits({ name: "HKDF", hash: "SHA-256", salt: salt, info: info }, k, 256); })
      .then(u8);
  }

  var PIN_RE = /^\d{4,6}$/;
  var WEAK = {};
  "0123456789".split("").forEach(function (d) { [4, 5, 6].forEach(function (n) { WEAK[new Array(n + 1).join(d)] = 1; }); });
  ["1234", "12345", "123456", "4321", "54321", "654321", "2580", "0852", "1212", "1122", "1313", "2000", "2001",
   "1010", "6969", "0123", "9876", "1004", "7777", "0007", "2468", "1357", "1478", "3690"].forEach(function (p) { WEAK[p] = 1; });
  function isRun(p) {
    var st = null;
    for (var i = 1; i < p.length; i++) {
      var s = (+p[i]) - (+p[i - 1]);
      if (st === null) st = s; else if (s !== st) return false;
    }
    return st === 1 || st === -1;
  }
  function pinProblem(pin) {
    if (!PIN_RE.test(pin || "")) return "The PIN must be 4 to 6 digits.";
    if (WEAK[pin] || isRun(pin)) return "This PIN is too easy to guess; choose another one.";
    return "";
  }

  function cardId(hsmKey, pan) { return hmac(hsmKey, te.encode("bankface card v1|" + pan)).then(function (h) { return hex(h).slice(0, 32); }); }
  function aad(cid) { return te.encode("bankface/v1|card=" + cid); }
  function pinHash(pin, salt, hsmKey, iter) {
    return hmac(hsmKey, te.encode("bankface pin v1|" + pin)).then(function (p) { return pbkdf2(p, salt, iter || ITER); });
  }
  function templateKey(pin, keySalt, cid, hsmKey, iter) {
    return pbkdf2(te.encode(pin), keySalt, iter || ITER).then(function (kpin) {
      return hkdf(kpin, hsmKey, te.encode("bankface template key v1|" + cid));
    });
  }
  function aesKey(raw, usage) { return subtle().subtle.importKey("raw", raw, "AES-GCM", false, [usage]); }
  function seal(tpl512, pin, cid, hsmKey, opts) {
    opts = opts || {};
    var keySalt = opts.keySalt || random(16), nonce = opts.nonce || random(12);
    return templateKey(pin, keySalt, cid, hsmKey, opts.iter).then(function (k) { return aesKey(k, "encrypt"); })
      .then(function (k) { return subtle().subtle.encrypt({ name: "AES-GCM", iv: nonce, additionalData: aad(cid) }, k, tpl512); })
      .then(function (ct) { return { keySalt: keySalt, nonce: nonce, ct: u8(ct), iter: opts.iter || ITER }; });
  }
  function open(sealed, pin, cid, hsmKey) {
    return templateKey(pin, sealed.keySalt, cid, hsmKey, sealed.iter).then(function (k) { return aesKey(k, "decrypt"); })
      .then(function (k) { return subtle().subtle.decrypt({ name: "AES-GCM", iv: sealed.nonce, additionalData: aad(cid) }, k, sealed.ct); })
      .then(u8, function () { throw new Error("template could not be decrypted"); });
  }
  function eqBytes(a, b) { if (a.length !== b.length) return false; var d = 0; for (var i = 0; i < a.length; i++) d |= a[i] ^ b[i]; return d === 0; }

  function templateBytes(desc) {
    var buf = new ArrayBuffer(512), dv = new DataView(buf);
    for (var j = 0; j < 128; j++) dv.setFloat32(j * 4, desc[j], true);
    return new Uint8Array(buf);
  }
  function templateFromBytes(b) {
    var dv = new DataView(u8(b).buffer, u8(b).byteOffset, 512), out = new Float32Array(128);
    for (var j = 0; j < 128; j++) out[j] = dv.getFloat32(j * 4, true);
    return out;
  }
  function distance(a, b) { var s = 0; for (var j = 0; j < 128; j++) { var d = a[j] - b[j]; s += d * d; } return Math.sqrt(s); }

  root.BankCrypto = { ITER: ITER, random: random, hex: hex, b64: b64, cat: cat, pinProblem: pinProblem, cardId: cardId,
    pinHash: pinHash, templateKey: templateKey, seal: seal, open: open, eqBytes: eqBytes,
    templateBytes: templateBytes, templateFromBytes: templateFromBytes, distance: distance };
})(typeof window !== "undefined" ? window : globalThis);
