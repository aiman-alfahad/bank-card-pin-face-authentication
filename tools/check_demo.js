// node tools/check_demo.js      (needs: npm install jsdom jpeg-js)
// 1. Browser crypto (docs/bankcrypto.js, WebCrypto) reproduces tests/crypto_vectors.json from Python.
// 2. Runs the vendored face model (docs/vendor/face-api.js + docs/models, TF.js CPU) on the 3 example
//    portraits and prints the browser distances.
// 3. Live-check logic (docs/liveness.js): blink + vote over frames.
// 4. Loads docs/index.html in jsdom with a mocked camera and mocked live face results and drives the
//    demo: customer (blink) approved, photo (no blink) refused, thief blocked, wrong PINs, camera refused.
//    Exit code 1 on any failure.
const fs = require("fs"), path = require("path"), vm = require("vm");
const REPO = path.join(__dirname, "..");
const D = (p) => path.join(REPO, "docs", p);
let failed = 0;
function check(cond, msg) { console.log((cond ? "  ok   " : "  FAIL ") + msg); if (!cond) failed++; }
const hex = (b) => Buffer.from(b).toString("hex");
const fromHex = (h) => new Uint8Array(Buffer.from(h, "hex"));

async function cryptoVectors() {
  console.log("1. crypto vectors (browser code vs Python)");
  const ctx = { TextEncoder, crypto: globalThis.crypto, btoa, Uint8Array, ArrayBuffer, DataView, Float32Array, Promise, Math };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(D("bankcrypto.js"), "utf8"), ctx);
  const BC = ctx.BankCrypto;
  const v = JSON.parse(fs.readFileSync(path.join(REPO, "tests", "crypto_vectors.json")));
  const hsm = fromHex(v.hsm_key);
  check((await BC.cardId(hsm, v.pan)) === v.card_id, "card ID = HMAC(HSM key, PAN) matches Python");
  check(hex(await BC.templateKey(v.pin, fromHex(v.key_salt), v.card_id, hsm, v.iterations)) === v.template_key,
    "template key (PBKDF2 + HKDF) matches Python");
  const s = await BC.seal(fromHex(v.template), v.pin, v.card_id, hsm, { keySalt: fromHex(v.key_salt), nonce: fromHex(v.nonce), iter: v.iterations });
  check(hex(s.ct) === v.ciphertext, "AES-GCM ciphertext matches Python byte for byte");
  check(hex(await BC.open(s, v.pin, v.card_id, hsm)) === v.template, "decrypts with the right PIN");
  for (const [what, args] of [["wrong PIN", ["5820", v.card_id, hsm]], ["other card", [v.pin, "x" + v.card_id.slice(1), hsm]],
    ["no HSM key", [v.pin, v.card_id, new Uint8Array(32)]]]) {
    let threw = false;
    try { await BC.open(s, ...args); } catch (e) { threw = true; }
    check(threw, `cannot decrypt with ${what}`);
  }
  const bad = { ...s, ct: new Uint8Array(s.ct) }; bad.ct[5] ^= 1;
  let threw = false; try { await BC.open(bad, v.pin, v.card_id, hsm); } catch (e) { threw = true; }
  check(threw, "tampered ciphertext is rejected");
  check(BC.pinProblem("1234") !== "" && BC.pinProblem("9876") !== "" && BC.pinProblem("123") !== "" && BC.pinProblem("5821") === "",
    "PIN policy (weak PINs refused) same as Python");
  return BC;
}

async function realDescriptors() {
  console.log("2. face model on the example portraits");
  let jpeg;
  try { jpeg = require("jpeg-js"); } catch (e) { console.log("  (jpeg-js not installed: skipped)"); return null; }
  const ctx = { console, setTimeout, clearTimeout, setInterval, clearInterval, TextEncoder, TextDecoder, URL, performance, fetch, Response, Uint8Array, Float32Array, Int32Array, ArrayBuffer, DataView, Promise, Math, Date, JSON, Object, Array, Error, Symbol, Map, Set, WeakMap, Number, String, Boolean, RegExp, isFinite, parseFloat, parseInt, Function, navigator: { userAgent: "node" }, document: { createElement: () => ({ getContext: () => null }) }, location: { href: "http://localhost/" } };
  ctx.self = ctx; ctx.window = ctx; ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(D("vendor/face-api.js"), "utf8") + "\nglobalThis.faceapi=faceapi;", ctx);
  const faceapi = ctx.faceapi;
  await faceapi.tf.setBackend("cpu");
  class Dummy {}
  faceapi.env.setEnv({ Canvas: Dummy, CanvasRenderingContext2D: Dummy, Image: Dummy, ImageData: Dummy, Video: Dummy, createCanvasElement: () => ({}), createImageElement: () => ({}), createVideoElement: () => ({}), fetch, readFile: () => { throw new Error("no fs"); } });
  await faceapi.tf.ready();
  for (const [net, name] of [["ssdMobilenetv1", "ssd_mobilenetv1_model"], ["faceLandmark68Net", "face_landmark_68_model"], ["faceRecognitionNet", "face_recognition_model"]]) {
    const man = JSON.parse(fs.readFileSync(D(`models/${name}-weights_manifest.json`)));
    const buf = fs.readFileSync(D("models/" + man[0].paths[0]));
    const w = faceapi.tf.io.decodeWeights(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.length), man.flatMap(g => g.weights));
    faceapi.nets[net].loadFromWeightMap(w);
  }
  const out = {};
  for (const key of ["obama_2012", "obama_2009", "biden_2021"]) {
    const img = jpeg.decode(fs.readFileSync(D(`img/${key}.jpg`)), { useTArray: true });
    const rgb = new Uint8Array(img.width * img.height * 3);
    for (let i = 0, j = 0; i < img.data.length; i += 4) { rgb[j++] = img.data[i]; rgb[j++] = img.data[i + 1]; rgb[j++] = img.data[i + 2]; }
    const t = faceapi.tf.tensor3d(rgb, [img.height, img.width, 3]);
    const res = await faceapi.detectAllFaces(t, new faceapi.SsdMobilenetv1Options({ minConfidence: 0.5 })).withFaceLandmarks().withFaceDescriptors();
    t.dispose();
    check(res.length >= 1, `${key}: face found`);
    out[key] = res.sort((a, b) => b.detection.box.area - a.detection.box.area)[0].descriptor;
  }
  return out;
}

/* eyes: heights of a synthetic eye (EAR = 2h/3); null = no face in the frame */
const OPEN = 0.45, CLOSED = 0.05;
const BLINK = [...Array(8).fill(OPEN), CLOSED, CLOSED, ...Array(4).fill(OPEN)];
const STATIC = Array(140).fill(OPEN);
function eye(h, x0) { return [[x0, 0], [x0 + 1, -h], [x0 + 2, -h], [x0 + 3, 0], [x0 + 2, h], [x0 + 1, h]].map(([x, y]) => ({ x: x, y: y })); }

function liveChecks() {
  console.log("3. live check logic (docs/liveness.js)");
  const BL = require(path.join(REPO, "docs", "liveness.js"));
  check(Math.abs(BL.eyeAspectRatio(eye(OPEN, 0)) - 0.30) < 1e-9, "eye aspect ratio of an open eye = 0.30");
  const run = (dists, eyes) => {
    const v = new BL.LiveVerifier(0.5, { blinkTimeoutS: 1 }); let st = null;
    for (let i = 0; i < eyes.length; i++) {
      st = v.update(eyes[i] !== null, eyes[i] === null ? null : dists(i), eyes[i] === null ? null : 2 * eyes[i] / 3, i / 10);
      if (st.final) break;
    }
    return st;
  };
  check(run(() => 0.39, BLINK).state === "verified", "customer who blinks: verified");
  check(run(() => 0.39, STATIC).state === "timeout" && /blink/.test(run(() => 0.39, STATIC).reason), "matching face that never blinks (photo): refused");
  check(run(() => 0.83, BLINK).state === "mismatch", "other person: not matching");
  check(run((i) => (i === 3 ? 0.9 : 0.39), BLINK).state === "verified", "one bad frame out of five does not deny the customer");
}

async function pageFlow(desc) {
  console.log("4. demo page in jsdom (mocked camera + mocked face results)");
  const { JSDOM } = require("jsdom");
  const dom = new JSDOM(fs.readFileSync(D("index.html"), "utf8"), { runScripts: "outside-only", pretendToBeVisual: true, url: "https://example.org/" });
  const w = dom.window;
  Object.defineProperty(w, "crypto", { value: globalThis.crypto });
  w.faceapi = { tf: {} };  // the real model is not needed: the detector is mocked below
  w.HTMLMediaElement.prototype.play = () => Promise.resolve();
  // --- mocked camera ---
  let gumCalls = 0, gumMode = "ok", tracksStopped = 0;
  Object.defineProperty(w.navigator, "mediaDevices", { value: { getUserMedia: (c) => {
    gumCalls++;
    if (gumMode === "denied") { const e = new Error("Permission denied"); e.name = "NotAllowedError"; return Promise.reject(e); }
    return Promise.resolve({ getTracks: () => [{ stop: () => { tracksStopped++; } }] });
  } } });
  const errors = [];
  w.addEventListener("error", (e) => errors.push(e.message));
  for (const f of ["data.js", "bankcrypto.js", "liveness.js", "face.js", "app.js"]) w.eval(fs.readFileSync(D(f), "utf8"));
  // --- mocked detector: plays a script of live frames ---
  let queue = [], T = 0, labels = [];
  w.BankFace.detectLive = () => Promise.resolve(queue.length ? queue.shift() : undefined);
  const play = (d, eyes) => { queue = eyes.map((h) => { T += 0.1; return h === null ? { box: null, t: T } :
    { box: { x: 200, y: 120, width: 180, height: 220 }, leftEye: eye(h, 0), rightEye: eye(h, 5), descriptor: d, count: 1, t: T }; }); };
  const $ = (id) => w.document.getElementById(id);
  const screen = () => $("aScreen").textContent;
  const wait = async (pred, ms = 30000) => { const t0 = Date.now(); while (!pred()) { if (Date.now() - t0 > ms) return false; await new Promise(r => setTimeout(r, 15)); } return true; };
  const keys = (s) => { for (const k of s) w.BankDemo.key(k); w.BankDemo.key("OK"); };
  const BD = w.BankDemo;
  BD.liveOptions = { blinkTimeoutS: 1, timeoutS: 6 };
  const spy = setInterval(() => { const l = BD.camera.lastLook; if (l && labels[labels.length - 1] !== l.label) labels.push(l.label); }, 5);

  const atmCard = $("aLive").closest(".card");
  check(atmCard && !atmCard.querySelector("input[type=file]") && !$("aThief") && !$("fAfile") && !$("fAshot"),
    "ATM has no photo upload, no example photos and no snapshot button");
  check(w.document.querySelectorAll("input[type=file]").length === 1 && /officer/i.test($("fEfile").parentElement.textContent),
    "the only upload is at the branch, labelled for the bank officer");
  check($("eCard").options.length === 3, "3 test cards offered at the branch");
  check(/\d/.test($("sGen").textContent) && /\d/.test($("sThief").textContent), "LFW numbers shown for the default tolerance 0.50");
  await BD.enrol("4111111111111111", "5821", "Customer", desc.obama_2012, { example: { person: "obama" } });
  const rec = JSON.parse($("eRecord").textContent);
  check(!JSON.stringify(rec).includes("5821") && !JSON.stringify(rec).includes("4111111111111111"), "stored record contains neither PIN nor full card number");
  check(Buffer.from(rec.face_template.ciphertext, "base64").length === 528, "face template stored encrypted (512 bytes + 16-byte tag)");

  // genuine customer: PIN -> camera opens by itself -> live frames with a blink -> verified
  $("aInsert").click();
  check(/Enter your PIN/.test(screen()) && gumCalls === 0 && $("aLive").hidden, "card accepted, PIN requested, camera still off");
  keys("5821");
  check(await wait(() => gumCalls === 1 && !$("aLive").hidden), "correct PIN -> the camera opens automatically");
  play(desc.obama_2009, BLINK);
  check(await wait(() => /Face verified/.test(screen())), "live face + blink -> verified: " + (screen().match(/distance [\d.]+/) || [""])[0]);
  await new Promise(r => setTimeout(r, 60));
  check(labels.some(l => /^Checking/.test(l)) && labels.some(l => /^Blink to confirm/.test(l)) && labels.some(l => /^Verified ✓/.test(l)),
    "labels drawn above the face box: " + labels.join(" | "));
  check(!$("aW100").hidden, "withdraw buttons shown only after PIN + live face");
  $("aW100").click();
  check(/APPROVED/.test(screen()), "transaction approved");
  check(await wait(() => $("aLive").hidden && tracksStopped >= 1), "camera switched off after the transaction");

  // a photo of the customer held up to the camera: matches, but never blinks
  labels = []; $("aInsert").click(); keys("5821");
  await wait(() => gumCalls === 2);
  play(desc.obama_2009, STATIC);
  const okPhoto = await wait(() => /never blinked/.test(screen()));
  if (!okPhoto) console.log("    screen: " + screen() + "\n    log: " + BD.log.slice(0, 12).join(" / ") + "\n    queue left: " + queue.length);
  check(okPhoto, "photo of the customer (no blink) refused 3 times -> card blocked");
  check(labels.some(l => /No blink/.test(l)), "\"No blink: photo?\" drawn above the face");
  check(BD.log.filter(l => /LIVENESS FAILED/.test(l)).length === 3, "audit log: 3 liveness failures");
  $("aUnblock").click();

  // thief with the stolen card + PIN, live in front of the camera
  labels = []; $("aInsert").click(); keys("5821");
  await wait(() => gumCalls === 3);
  play(desc.biden_2021, [...BLINK, ...BLINK, ...BLINK, ...BLINK, ...BLINK]);
  check(await wait(() => /Face not verified/.test(screen()) && /2 attempts left/.test(screen())), "thief's live face rejected, 2 attempts left");
  check(await wait(() => /face did not match 3 times/.test(screen())), "3 live mismatches after a correct PIN -> card blocked");
  await new Promise(r => setTimeout(r, 60));
  check(labels.some(l => /^Not matching ✗/.test(l)), "\"Not matching ✗\" drawn above the thief's face");
  $("aInsert").click();
  check(/Card blocked/.test(screen()), "blocked card refused, even for the right owner");
  $("aUnblock").click();

  // wrong PINs: the camera never opens
  const g0 = gumCalls;
  $("aInsert").click(); keys("1111");
  check(await wait(() => /2 tries left/.test(screen())), "wrong PIN: 2 tries left");
  keys("2222"); await wait(() => /1 try left/.test(screen()));
  keys("3333");
  check(await wait(() => /Wrong PIN 3 times/.test(screen())) && gumCalls === g0, "3 wrong PINs -> card blocked, camera never opened");
  $("aUnblock").click();

  // camera permission refused: clear message, retry button, no upload fallback
  gumMode = "denied";
  $("aInsert").click(); keys("5821");
  check(await wait(() => /Camera needed/.test(screen()) && !$("aRetry").hidden), "camera refused -> clear message + Retry camera");
  check(/refused/.test($("aCamSt").textContent) && !atmCard.querySelector("input[type=file]"), "no photo upload offered as a fallback");
  gumMode = "ok"; $("aRetry").click();
  check(await wait(() => !$("aLive").hidden), "Retry camera opens it once allowed");
  w.BankDemo.key("CANCEL");
  check(await wait(() => $("aLive").hidden), "Cancel ejects the card and closes the camera");

  $("tol").value = "0.60"; $("tol").dispatchEvent(new w.Event("input"));
  check($("tolOut").textContent === "0.60", "tolerance slider updates");
  clearInterval(spy);
  check(errors.length === 0, "no script errors" + (errors.length ? ": " + errors.join("; ") : ""));
}

(async () => {
  const BC = await cryptoVectors();
  let desc = process.env.SKIP_FACE_MODEL ? null : await realDescriptors();
  if (desc) {
    const d = (a, b) => BC.distance(desc[a], desc[b]);
    console.log(`  browser distances: Obama 2012-2009 ${d("obama_2012", "obama_2009").toFixed(3)}, Obama 2012-Biden ${d("obama_2012", "biden_2021").toFixed(3)}, Obama 2009-Biden ${d("obama_2009", "biden_2021").toFixed(3)}`);
    check(d("obama_2012", "obama_2009") < 0.5 && d("obama_2012", "biden_2021") > 0.5, "verdicts at the demo tolerance 0.50 as expected");
  } else {
    const r = (s) => { let x = s; return Array.from({ length: 128 }, () => ((x = (x * 16807) % 2147483647) / 2147483647 - 0.5) * 0.18); };
    const a = r(7);
    desc = { obama_2012: a, obama_2009: a.map((v, i) => v + (i % 2 ? 0.02 : -0.02)), biden_2021: r(99) };
  }
  liveChecks();
  await pageFlow(desc);
  console.log(failed ? `${failed} check(s) FAILED` : "all checks passed");
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
