// node tools/check_demo.js      (needs: npm install jsdom jpeg-js)
// 1. Browser crypto (docs/bankcrypto.js, WebCrypto) reproduces tests/crypto_vectors.json from Python.
// 2. Runs the vendored face model (docs/vendor/face-api.js + docs/models, TF.js CPU) on the 3 example
//    portraits and prints the browser distances.
// 3. Live-check logic (docs/liveness.js): blink + vote over frames.
// 4. Loads docs/index.html in jsdom with a mocked camera and mocked live face results and drives the
//    demo: customer (blink) verified -> camera off + result panel + receipt, blink at 2 frames/s, photo
//    (no blink) refused, thief blocked, no face -> time-boxed, wrong PINs, camera refused.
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
  for (const [net, name] of [["ssdMobilenetv1", "ssd_mobilenetv1_model"], ["tinyFaceDetector", "tiny_face_detector_model"], ["faceLandmark68Net", "face_landmark_68_model"], ["faceRecognitionNet", "face_recognition_model"]]) {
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
    // the live ATM loop uses the tiny face detector (320 px input): it must find the same faces
    const tiny = await faceapi.detectAllFaces(t, new faceapi.TinyFaceDetectorOptions({ inputSize: 320, scoreThreshold: 0.45 })).withFaceLandmarks().withFaceDescriptors();
    t.dispose();
    check(res.length >= 1, `${key}: face found`);
    out[key] = res.sort((a, b) => b.detection.box.area - a.detection.box.area)[0].descriptor;
    check(tiny.length >= 1, `${key}: face found by the live (tiny) detector too`);
    if (tiny.length) out["tiny_" + key] = tiny.sort((a, b) => b.detection.box.area - a.detection.box.area)[0].descriptor;
    // photo enrolment at the branch uses the same tiny detector (input 416) as the live ATM (320)
    const t2 = faceapi.tf.tensor3d(rgb, [img.height, img.width, 3]);
    const ph = await faceapi.detectAllFaces(t2, new faceapi.TinyFaceDetectorOptions({ inputSize: 416, scoreThreshold: 0.4 })).withFaceLandmarks().withFaceDescriptors();
    t2.dispose();
    if (ph.length) out["photo_" + key] = ph.sort((a, b) => b.detection.box.area - a.detection.box.area)[0].descriptor;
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
  const run = (dists, eyes, dt = 0.1, o = { blinkTimeoutS: 1 }) => {
    const v = new BL.LiveVerifier(0.5, o); let st = null, sts = [];
    for (let i = 0; i < eyes.length; i++) {
      st = v.update(eyes[i] !== null, eyes[i] === null ? null : dists(i), eyes[i] === null ? null : 2 * eyes[i] / 3, i * dt);
      sts.push(st);
      if (st.final) break;
    }
    st.all = sts; return st;
  };
  check(run(() => 0.39, BLINK).state === "verified", "customer who blinks: verified");
  const ph = run(() => 0.39, STATIC);
  check(ph.state === "no_blink" && /blink/.test(ph.reason), "matching face that never blinks (photo): refused with \"No blink detected\"");
  check(run(() => 0.83, BLINK).state === "mismatch" && run(() => 0.83, BLINK).all.length === 3, "other person: not matching, decided after 3 frames");
  check(run((i) => (i === 3 ? 0.9 : 0.39), BLINK).state === "verified", "one bad frame does not deny the customer");
  check(run(() => 0.39, [OPEN, OPEN, OPEN, CLOSED, OPEN, OPEN], 0.5).state === "verified", "blink caught at 2 frames/s (a single closed frame, then the confirming frame)");
  const nf = run(() => 0.39, Array(400).fill(null), 0.1, {});
  check(nf.state === "timeout" && nf.reason === "no face found" && nf.all.length <= 101, "no face: attempt ends after 10 s (time-boxed)");
  const rem = run(() => 0.39, STATIC, 0.1, {}).all.map(s => s.remaining);
  check(rem[0] === 10 && rem.every((r, i) => i === 0 || r <= rem[i - 1]) && rem[rem.length - 1] === 0, "countdown goes down to 0");
  // slow computer (0.3 analysed frames/s, like the CPU engine on Aiman's PC): held "close your eyes" challenge
  const slow = BL.optionsForFps(0.3);
  check(slow.mode === "hold" && slow.attemptS === 25 && slow.blinkTimeoutS === 20 && BL.optionsForFps(10).mode === "blink" && BL.optionsForFps(10).attemptS === 10,
    "0.3 frames/s -> close-eyes challenge, 25 s attempt, 20 s liveness step (10 frames/s -> blink, 10 s)");
  const g = run(() => 0.41, [OPEN, OPEN, OPEN, CLOSED, OPEN, OPEN], 1 / 0.3, slow);
  check(g.state === "verified" && g.all.some(s => s.state === "open_eyes") && g.all.some(s => s.state === "confirm"),
    "genuine customer at 0.3 frames/s: match -> eyes closed seen -> open -> confirming frame -> VERIFIED (" + g.all.map(s => s.state).join(",") + ")");
  const sp = run(() => 0.41, Array(30).fill(OPEN), 1 / 0.3, slow);
  check(sp.state === "no_blink" && /^LIVENESS FAILED/.test(sp.label) && /liveness failed/.test(sp.reason) && sp.all.length <= 12,
    "static photo at 0.3 frames/s: LIVENESS FAILED after the 20 s liveness step (" + sp.all.length + " frames)");
  const mm = run(() => 0.57, BLINK, 0.1, {});
  check(mm.state === "mismatch" && /face mismatch: distance 0\.570 > 0\.50/.test(mm.reason) && mm.label !== sp.label,
    "face mismatch is labelled differently from a liveness failure and gives the distance: " + mm.reason);
  // a matched photo, then another (live) face blinking at a different place in the picture: restarts the check
  const v = new BL.LiveVerifier(0.5, { blinkTimeoutS: 3 }), A = { x: 100, y: 100, width: 150, height: 150 }, B = { x: 400, y: 100, width: 150, height: 150 };
  for (let i = 0; i < 3; i++) v.update(true, 0.39, 0.30, i * 0.1, A);
  check(v.matchSince !== null && v.wantDescriptor() === false, "after the match only landmarks are needed (no descriptor) until the liveness step");
  v.update(true, null, 0.30, 0.3, B);
  check(v.matchSince === null && v.wantDescriptor() === true, "face jumped to another place -> match reset, descriptor needed again");
  // after the liveness step a confirming frame is required: a different face then is a mismatch
  const v2 = new BL.LiveVerifier(0.5, {});
  [[0.39, OPEN], [0.39, OPEN], [0.39, OPEN], [null, OPEN], [null, CLOSED], [null, OPEN]].forEach(([d, h], i) => v2.update(true, d, 2 * h / 3, i * 0.1, A));
  check(v2.wantDescriptor() === true, "liveness seen -> one more descriptor requested to confirm");
  check(v2.update(true, 0.83, 0.30, 0.7, A).state === "mismatch", "confirming frame of another face -> NOT MATCHING");
}

/* engine selection in docs/face.js: GPU -> WebAssembly -> CPU (fake TF.js, no real models) */
async function engineChecks() {
  console.log("3b. face engine order (docs/face.js)");
  const run = async (renderer, ok) => {
    const calls = [], paths = [];
    const gl = renderer === null ? null : { getExtension: () => ({ UNMASKED_RENDERER_WEBGL: 1 }), getParameter: () => renderer };
    const net = { loadFromUri: () => Promise.resolve() };
    let cur = "";
    const tf = { findBackendFactory: () => true, setWasmPaths: (p) => paths.push(p), ready: () => Promise.resolve(), getBackend: () => cur,
      setBackend: (b) => { calls.push(b); if (!ok.includes(b)) return b === "wasm" ? Promise.reject(new Error("no wasm")) : Promise.resolve(false); cur = b; return Promise.resolve(true); },
      env: () => ({ getAsync: () => Promise.resolve(true) }) };
    const win = { faceapi: { tf, nets: { tinyFaceDetector: net, faceLandmark68Net: net, faceRecognitionNet: net } } };
    const doc = { createElement: () => ({ getContext: () => gl }), getElementById: () => null };
    const ctx = { window: win, document: doc, performance, setTimeout, Promise, Math, Date, Float32Array, console };
    vm.createContext(ctx);
    vm.runInContext(fs.readFileSync(D("face.js"), "utf8"), ctx);
    await win.BankFace.loadModels();
    return { calls, paths, info: win.BankFace.info };
  };
  let r = await run("ANGLE (NVIDIA GeForce GTX 1050)", ["webgl", "wasm", "cpu"]);
  check(r.calls.join() === "webgl" && r.info.backend === "webgl", "real GPU -> webgl");
  r = await run(null, ["webgl", "wasm", "cpu"]);
  check(r.calls.join() === "wasm" && r.info.backend === "wasm" && r.info.simd === true && r.paths[0] === "vendor/", "no WebGL -> wasm (SIMD) from the vendored vendor/*.wasm");
  r = await run("Google SwiftShader", ["webgl", "wasm", "cpu"]);
  check(r.calls.join() === "wasm", "software WebGL (SwiftShader) is skipped -> wasm");
  r = await run(null, ["cpu"]);
  check(r.calls.join() === "wasm,cpu" && r.info.backend === "cpu", "wasm fails to start -> cpu fallback");
  for (const f of ["tfjs-backend-wasm.wasm", "tfjs-backend-wasm-simd.wasm"]) check(fs.existsSync(D("vendor/" + f)), "vendored " + f);
}

async function pageFlow(desc) {
  console.log("4. demo page in jsdom (mocked camera + mocked face results)");
  const { JSDOM } = require("jsdom");
  const dom = new JSDOM(fs.readFileSync(D("index.html"), "utf8"), { runScripts: "outside-only", pretendToBeVisual: true, url: "https://example.org/" });
  const w = dom.window;
  Object.defineProperty(w, "crypto", { value: globalThis.crypto });
  w.faceapi = { tf: {} };  // the real model is not needed: the detector is mocked below
  w.HTMLMediaElement.prototype.play = () => Promise.resolve();
  let printed = 0; w.print = () => { printed++; };
  // --- mocked camera ---
  let gumCalls = 0, gumMode = "ok", tracksStopped = 0, live = 0, queue = [];
  Object.defineProperty(w.navigator, "mediaDevices", { value: { getUserMedia: (c) => {
    gumCalls++;
    if (gumMode === "denied") { const e = new Error("Permission denied"); e.name = "NotAllowedError"; return Promise.reject(e); }
    live++; queue = [];   // a new camera session sees only the frames played after it opened
    return Promise.resolve({ getTracks: () => [{ stop: () => { tracksStopped++; live--; } }] });
  } } });
  const errors = [];
  w.addEventListener("error", (e) => errors.push(e.message));
  for (const f of ["data.js", "browser_lfw.js", "bankcrypto.js", "liveness.js", "face.js", "app.js"]) w.eval(fs.readFileSync(D(f), "utf8"));
  // --- mocked face engine: plays a script of live frames ---
  let T = 0, labels = [], warm = 0;
  w.BankFace.loadModels = () => Promise.resolve();
  let beeps = 0;
  w.BankFace.warmUp = () => { warm++; if (!w.BankFace.info.backend) w.BankFace.info.backend = "webgl"; if (!w.BankFace.info.frameMs) w.BankFace.info.frameMs = 50; return Promise.resolve(); };
  w.BankFace.beep = () => { beeps++; };
  w.BankFace.detectLive = () => Promise.resolve(queue.length ? queue.shift() : undefined);
  const play = (d, eyes, dt = 0.1) => { queue = eyes.map((h) => { T += dt; return h === null ? { box: null, t: T } :
    { box: { x: 200, y: 120, width: 180, height: 220 }, leftEye: eye(h, 0), rightEye: eye(h, 5), descriptor: d, count: 1, t: T }; }); };
  const $ = (id) => w.document.getElementById(id);
  const screen = () => $("aScreen").textContent;
  const result = () => ($("aResult").hidden ? "" : $("aResult").textContent);
  const wait = async (pred, ms = 30000) => { const t0 = Date.now(); while (!pred()) { if (Date.now() - t0 > ms) return false; await new Promise(r => setTimeout(r, 15)); } return true; };
  const keys = (s) => { for (const k of s) w.BankDemo.key(k); w.BankDemo.key("OK"); };
  const BD = w.BankDemo;
  BD.liveOptions = { blinkTimeoutS: 1, attemptS: 3, minBlinkS: 0.5 };
  const spy = setInterval(() => { const l = BD.camera.lastLook; if (l && labels[labels.length - 1] !== l.label) labels.push(l.label); }, 5);

  const atmCard = $("aLive").closest(".card");
  check(atmCard && !atmCard.querySelector("input[type=file]") && !$("aThief") && !$("fAfile") && !$("fAshot"),
    "ATM has no photo upload, no example photos and no snapshot button");
  check(w.document.querySelectorAll("input[type=file]").length === 1 && /officer/i.test($("fEfile").parentElement.textContent),
    "the only upload is at the branch, labelled for the bank officer");
  check($("eCard").options.length === 3, "3 test cards offered at the branch");
  check($("aTol").value === "0.58" && /0\.58/.test($("aTolInfo").textContent) && /LFW/.test($("aTolInfo").textContent),
    "ATM tolerance defaults to the browser-model value measured on LFW: " + $("aTolInfo").textContent);
  check(/\d/.test($("sGen").textContent) && /\d/.test($("sThief").textContent), "dlib LFW numbers shown (section 3, dlib tolerance 0.50)");
  await BD.enrol("4111111111111111", "5821", "Customer", desc.obama_2012, { example: { person: "obama" } });
  const rec = JSON.parse($("eRecord").textContent);
  check(!JSON.stringify(rec).includes("5821") && !JSON.stringify(rec).includes("4111111111111111"), "stored record contains neither PIN nor full card number");
  check(Buffer.from(rec.face_template.ciphertext, "base64").length === 528, "face template stored encrypted (512 bytes + 16-byte tag)");
  // live-camera enrolment: 5 live frames averaged into the template
  $("fEcam").click();
  await wait(() => gumCalls === 1);
  play(desc.obama_2009, [OPEN, OPEN]);
  check(await wait(() => !$("fEshot").disabled), "branch live camera: face found, Capture enabled");
  $("fEshot").click();
  play(desc.obama_2009, Array(8).fill(OPEN));
  check(await wait(() => /5 frames averaged/.test($("fEst").textContent)), "Capture face averages 5 live frames: " + $("fEst").textContent);
  $("eCard").value = "4012888888881881"; $("ePin").value = "7391"; $("ePin2").value = "7391"; $("ePin").dispatchEvent(new w.Event("input"));
  check(!$("eEnrol").disabled, "enrol button enabled with live face + valid PIN");
  $("eEnrol").click();
  check(await wait(() => /live camera, 5 frames averaged/.test($("eSt").textContent)), "enrolled from the live camera: " + $("eSt").textContent);
  check(live === 0, "branch camera off after capture");
  $("aCard").value = "4111 **** **** 1111";
  gumCalls = 0;

  // genuine customer: PIN -> camera opens by itself -> live frames with a blink -> FINAL verified, camera off
  $("aInsert").click();
  check(/Enter your PIN/.test(screen()) && gumCalls === 0 && $("aLive").hidden, "card accepted, PIN requested, camera still off");
  check(warm === 1, "face models warmed up while the PIN is typed");
  keys("5821");
  check(await wait(() => gumCalls === 1 && !$("aLive").hidden), "correct PIN -> the camera opens automatically");
  check(await wait(() => !$("aStep").hidden && /Attempt 1 of 3/.test($("aStep").textContent)), "step indicator shown: " + $("aStep").textContent);
  play(desc.obama_2009, BLINK);
  check(await wait(() => /VERIFIED/.test(result())), "live face + blink -> big VERIFIED result panel");
  check(live === 0 && !BD.camera.running() && $("aLive").classList.contains("frozen"), "decision made -> camera tracks stopped immediately, last frame frozen");
  check(/access granted/.test(result()) && /blink: OK/.test(result()) && /4111 \*\*\*\* \*\*\*\* 1111/.test(result()) && /\d\.\d{3}/.test(result()),
    "result shows access granted, distance, masked card and liveness");
  check($("aStep").hidden, "step indicator hidden after the decision");
  await new Promise(r => setTimeout(r, 40));
  check(labels.some(l => /^Checking/.test(l)) && labels.some(l => /now blink$/.test(l)) && labels.some(l => /confirming/.test(l)) && labels.some(l => /^VERIFIED ✓/.test(l)),
    "labels drawn above the face box: " + labels.join(" | "));
  check(/face engine: webgl/.test($("aDbg").textContent), "debug line shows the engine: " + $("aDbg").textContent);
  check(BD.log.some(l => /FACE VERIFIED/.test(l)), "audit log: face verified");
  $("aPrint").click();
  check(printed === 1, "Print receipt opens the print dialog");
  check(!$("aW100").hidden, "withdraw buttons shown only after PIN + live face");
  $("aW100").click();
  check(/APPROVED/.test(screen()) && /Withdrawal\s*100 approved/.test(result()), "transaction approved and added to the receipt");
  check(await wait(() => $("aLive").hidden && tracksStopped >= 1), "camera view closed after the transaction");

  // sparse frames (slow computer, 2 frames/s): the blink is still caught
  labels = []; $("aInsert").click();
  check($("aResult").hidden, "new card: previous result cleared");
  keys("5821");
  await wait(() => gumCalls === 2);
  play(desc.obama_2009, [OPEN, OPEN, OPEN, CLOSED, OPEN, OPEN], 0.5);
  check(await wait(() => /VERIFIED/.test(result())), "2 frames/s: blink caught, verified");
  $("aInsert").click();   // eject

  // very slow computer (CPU engine, 0.3 frames/s): close-eyes challenge with a beep, longer time box
  const saved = BD.liveOptions; BD.liveOptions = null;
  w.BankFace.info.frameMs = 3300; w.BankFace.info.backend = "cpu";
  labels = []; $("aInsert").click(); keys("5821");
  await wait(() => gumCalls === 3);
  check(await wait(() => !$("aSlow").hidden), "CPU engine -> yellow 'graphics acceleration' note shown at the ATM");
  play(desc.obama_2009, [OPEN, OPEN, OPEN, CLOSED, OPEN, OPEN], 1 / 0.3);
  check(await wait(() => /VERIFIED/.test(result())), "0.3 frames/s: genuine customer verified with the close-eyes challenge");
  await new Promise(r => setTimeout(r, 40));
  check(beeps === 1 && labels.some(l => /close your eyes/.test(l)) && labels.some(l => /now OPEN/.test(l)) && /eyes closed \+ opened: OK/.test(result()),
    "close-eyes step: instruction above the face, beep when closed eyes were seen, receipt says so");
  check(/check: close-eyes/.test($("aDbg").textContent) && /cpu/.test($("aDbg").textContent), "debug line: " + $("aDbg").textContent);
  $("aInsert").click();
  labels = []; $("aInsert").click(); keys("5821");
  await wait(() => gumCalls === 4);
  play(desc.obama_2009, Array(30).fill(OPEN), 1 / 0.3);
  check(await wait(() => /REJECTED/.test(result()) && /LIVENESS FAILED/.test(result())), "0.3 frames/s: photo (eyes never close) -> REJECTED - LIVENESS FAILED");
  check(/Liveness\s*FAILED/.test(result()) && /graphics card/.test(result()) && /Tip: close your eyes/.test(result()), "liveness receipt: reason, advice and the slow-engine hint");
  w.BankDemo.key("CANCEL");
  $("aUnblock").click();
  BD.liveOptions = saved; w.BankFace.info.frameMs = 50; w.BankFace.info.backend = "webgl";

  // a photo of the customer held up to the camera: matches, but never blinks
  labels = []; $("aInsert").click(); keys("5821");
  await wait(() => gumCalls === 5);
  play(desc.obama_2009, STATIC);
  check(await wait(() => /REJECTED/.test(result()) && /No blink detected/.test(result())), "photo (no blink): REJECTED - No blink detected");
  check(live === 0 && !BD.camera.running() && !$("aAgain").hidden && /2 left/.test($("aAgain").textContent), "camera off after the rejection, Try again (2 left) offered");
  check(/attempt 1 of 3|1 of 3/i.test(result()), "result says attempt 1 of 3");
  for (let k = 2; k <= 3; k++) {
    $("aAgain").click();
    await wait(() => gumCalls === 4 + k);
    play(desc.obama_2009, STATIC);
    if (k < 3) await wait(() => /REJECTED/.test(result()) && new RegExp(k + " of 3").test(result()));
  }
  const okPhoto = await wait(() => /CARD BLOCKED/.test(result()) && /never blinked/.test(screen()));
  if (!okPhoto) console.log("    screen: " + screen() + "\n    result: " + result() + "\n    log: " + BD.log.slice(0, 12).join(" / "));
  check(okPhoto, "photo refused 3 times -> CARD BLOCKED panel, card ejected");
  check(live === 0 && $("aLive").hidden, "camera off after the card is blocked");
  check(labels.some(l => /LIVENESS FAILED: no blink/.test(l)), "\"LIVENESS FAILED: no blink\" drawn above the face");
  check(BD.log.filter(l => /LIVENESS FAILED/.test(l)).length === 4, "audit log: 3 liveness failures here (+1 in the slow-computer test)");
  $("aUnblock").click();

  // thief with the stolen card + PIN, live in front of the camera
  labels = []; $("aInsert").click(); keys("5821");
  await wait(() => gumCalls === 8);
  play(desc.biden_2021, BLINK);
  check(await wait(() => /REJECTED/.test(result()) && /FACE MISMATCH: distance 0\.\d{3} > 0\.\d\d/.test(result())), "thief: REJECTED - FACE MISMATCH with the distance (attempt 1 of 3)");
  check(/Liveness\s*not reached/.test(result()) && !/LIVENESS FAILED/.test(result()), "mismatch receipt is not labelled as a liveness failure");
  check(/2 attempts left/.test(screen()), "ATM screen: 2 attempts left");
  for (let k = 2; k <= 3; k++) { $("aAgain").click(); await wait(() => gumCalls === 7 + k); play(desc.biden_2021, BLINK); if (k < 3) await wait(() => new RegExp(k + " of 3").test(result())); }
  check(await wait(() => /CARD BLOCKED/.test(result())), "3 live mismatches after a correct PIN -> CARD BLOCKED");
  await new Promise(r => setTimeout(r, 40));
  check(labels.some(l => /^NOT MATCHING ✗/.test(l)), "\"NOT MATCHING ✗\" drawn above the thief's face");
  $("aInsert").click();
  check(/Card blocked/.test(screen()), "blocked card refused, even for the right owner");
  $("aUnblock").click();

  // nobody in front of the camera: the attempt is time-boxed
  $("aInsert").click(); keys("5821");
  await wait(() => gumCalls === 11);
  play(desc.obama_2009, Array(60).fill(null));
  check(await wait(() => /REJECTED/.test(result()) && /No face seen in time/.test(result())), "no face -> time is up after the time box: REJECTED - No face seen in time");
  check(/not counted/.test(result()) && /3 attempts left/.test(result()), "no decision (nobody in view) is not counted as a failed attempt");
  check(live === 0, "camera off after the timeout");
  w.BankDemo.key("CANCEL");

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
  check(await wait(() => $("aLive").hidden && live === 0), "Cancel ejects the card and closes the camera");

  const css = fs.readFileSync(D("index.html"), "utf8");
  check(/@media print/.test(css) && /#aResult/.test(css.slice(css.indexOf("@media print"))), "print stylesheet prints only the receipt");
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
    if (desc.tiny_obama_2009 && desc.tiny_biden_2021) {
      // enrolment (SSD crop) vs live check (tiny detector crop): the verdicts must not change
      const g = BC.distance(desc.obama_2012, desc.tiny_obama_2009), i = BC.distance(desc.obama_2012, desc.tiny_biden_2021);
      console.log(`  enrolled (SSD) vs live (tiny) detector: Obama 2012-2009 ${g.toFixed(3)}, Obama 2012-Biden ${i.toFixed(3)}`);
      check(g < 0.5 && i > 0.5, "SSD-enrolled template vs tiny-detector live crops: same verdicts");
    }
    if (desc.photo_obama_2012 && desc.tiny_obama_2009 && desc.tiny_biden_2021) {
      const BRL = {}; vm.runInNewContext(fs.readFileSync(D("browser_lfw.js"), "utf8"), { window: BRL });
      const tolD = BRL.BROWSER_LFW.default;
      const g = BC.distance(desc.photo_obama_2012, desc.tiny_obama_2009), i = BC.distance(desc.photo_obama_2012, desc.tiny_biden_2021);
      console.log(`  photo enrolment (tiny 416) vs live (tiny 320): Obama 2012-2009 ${g.toFixed(3)}, Obama 2012-Biden ${i.toFixed(3)}`);
      check(g < tolD && i > tolD, "photo enrolled with the live detector: verdicts correct at the ATM default tolerance");
    }
  } else {
    const r = (s) => { let x = s; return Array.from({ length: 128 }, () => ((x = (x * 16807) % 2147483647) / 2147483647 - 0.5) * 0.18); };
    const a = r(7);
    desc = { obama_2012: a, obama_2009: a.map((v, i) => v + (i % 2 ? 0.02 : -0.02)), biden_2021: r(99) };
  }
  liveChecks();
  await engineChecks();
  await pageFlow(desc);
  console.log(failed ? `${failed} check(s) FAILED` : "all checks passed");
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
