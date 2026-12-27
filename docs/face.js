/* Faces in the browser with @vladmandic/face-api: branch enrolment (example / officer upload / live
   camera) and the live camera loop used by the ATM. Nothing is uploaded: frames stay in this page. */
(function () {
  "use strict";
  if (typeof document === "undefined") return;
  var $ = function (id) { return document.getElementById(id); };
  var MAX_SIDE = 800;
  var EXAMPLES = [
    { key: "obama_2012", label: "Obama 2012", person: "obama" },
    { key: "obama_2009", label: "Obama 2009", person: "obama" },
    { key: "biden_2021", label: "Biden 2021", person: "biden" }
  ];
  var modelsPromise = null, ssdPromise = null, warmPromise = null;
  /* Live loop settings: TinyFaceDetector at a modest input size is ~10x lighter than SSD MobileNet. */
  var LIVE = { inputSize: 320, scoreThreshold: 0.45 };
  var info = { backend: "", model: "tiny face detector " + LIVE.inputSize };
  function now() { return (typeof performance !== "undefined" ? performance.now() : Date.now()) / 1000; }

  /* GPU first (WebGL); the CPU engine is the slow fallback. */
  function pickBackend(fa) {
    var order = ["webgl", "cpu"], i = 0;   // (the WASM engine would need extra binaries that are not bundled)
    function next() {
      if (i >= order.length) return Promise.resolve(false);
      var b = order[i++];
      if (fa.tf.findBackendFactory && !fa.tf.findBackendFactory(b)) return next();   // not bundled
      return Promise.resolve(fa.tf.setBackend(b)).catch(function () { return false; })
        .then(function (ok) { return ok ? fa.tf.ready().then(function () { return true; }, function () { return false; }) : false; })
        .then(function (ok) { return ok ? true : next(); });
    }
    return next().then(function () { info.backend = fa.tf.getBackend ? fa.tf.getBackend() : ""; });
  }

  /* Live models (detector + landmarks + descriptor). SSD is loaded only for photos at the branch. */
  function loadModels(onMsg) {
    if (modelsPromise) return modelsPromise;
    var fa = window.faceapi;
    if (!fa || !fa.nets) return Promise.reject(new Error("the face library did not load"));
    if (onMsg) onMsg("Loading the face models (about 7 MB, only the first time)…");
    modelsPromise = pickBackend(fa)
      .then(function () {
        return Promise.all([
          fa.nets.tinyFaceDetector.loadFromUri("models"),
          fa.nets.faceLandmark68Net.loadFromUri("models"),
          fa.nets.faceRecognitionNet.loadFromUri("models")
        ]);
      })
      .catch(function (e) { modelsPromise = null; throw e; });
    return modelsPromise;
  }
  function loadSsd(onMsg) {
    if (ssdPromise) return ssdPromise;
    ssdPromise = loadModels(onMsg).then(function () { return window.faceapi.nets.ssdMobilenetv1.loadFromUri("models"); })
      .catch(function (e) { ssdPromise = null; throw e; });
    return ssdPromise;
  }
  /* Load the models and run them once on an empty frame (compiles the GPU shaders), so the live check
     starts instantly when the camera opens. Called while the customer types the PIN. */
  function warmUp() {
    if (warmPromise) return warmPromise;
    warmPromise = loadModels().then(function () {
      var fa = window.faceapi;
      if (!fa.tf || !fa.tf.zeros) return;
      var t0 = now(), x = fa.tf.zeros([LIVE.inputSize, LIVE.inputSize, 3], "int32");
      var q = fa.detectSingleFace(x, new fa.TinyFaceDetectorOptions({ inputSize: LIVE.inputSize, scoreThreshold: 0.99 }));
      return Promise.resolve(q).then(function () {
        // the landmark and descriptor nets too: run them on the empty frame directly
        return Promise.all([fa.nets.faceLandmark68Net.detectLandmarks(x), fa.nets.faceRecognitionNet.computeFaceDescriptor(x)]);
      }).then(function (r) {
        if (r && r[0] && r[0].dispose) try { r[0].dispose(); } catch (e) { /* ignore */ }
        info.warmupMs = Math.round((now() - t0) * 1000);
      }).catch(function () { /* warm-up is only an optimisation */ }).then(function () { x.dispose(); });
    }).catch(function (e) { warmPromise = null; throw e; });
    return warmPromise;
  }

  /* One video frame -> null (no face) | {box, leftEye, rightEye, descriptor|null, count}.
     Resolves undefined while the video is not playing yet. Replaceable (tests use a mock). */
  function detectLive(video, wantDescriptor) {
    if (!video || video.readyState < 2 || !video.videoWidth) return Promise.resolve(undefined);
    return loadModels().then(function () {
      var fa = window.faceapi, opt = new fa.TinyFaceDetectorOptions(LIVE);
      var q = fa.detectAllFaces(video, opt).withFaceLandmarks();
      return wantDescriptor ? q.withFaceDescriptors() : q;
    }).then(function (res) {
      if (!res || !res.length) return null;
      var best = res[0];
      res.forEach(function (r) { if (r.detection.box.area > best.detection.box.area) best = r; });
      var b = best.detection.box;
      return { box: { x: b.x, y: b.y, width: b.width, height: b.height }, leftEye: best.landmarks.getLeftEye(),
        rightEye: best.landmarks.getRightEye(), descriptor: best.descriptor || null, count: res.length };
    });
  }

  function cameraError(e) {
    var n = e && e.name;
    if (n === "NotAllowedError" || n === "SecurityError") return "Camera permission was refused. Allow the camera for this page, then press “Retry camera”.";
    if (n === "NotFoundError" || n === "OverconstrainedError") return "No camera was found on this device.";
    if (n === "NotReadableError") return "The camera is busy (another app is using it).";
    return "Camera not available: " + (e && e.message ? e.message : e);
  }

  /* Live camera with a face box and a label drawn ABOVE the box on every frame.
     opts: wrap, video, overlay, encodeEvery, onFrame(result) -> {label, color} | null, onStatus(msg, cls) */
  function LiveCam(opts) {
    var stream = null, running = false, n = 0, self = this, frames = 0, t0 = 0, gen = 0, times = [];
    this.last = null;
    /* box + label ABOVE it; with withFrame the (mirrored) video frame is painted first (frozen result) */
    function draw(res, look, withFrame) {
      var v = opts.video, c = opts.overlay, w = v.videoWidth, h = v.videoHeight;
      if (!c || !w || !h) return;
      if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
      var g = c.getContext && c.getContext("2d");
      if (!g) return;
      g.clearRect(0, 0, w, h);
      if (withFrame) { try { g.save(); g.translate(w, 0); g.scale(-1, 1); g.drawImage(v, 0, 0, w, h); g.restore(); } catch (e) { /* no frame */ } }
      if (!look) return;
      var fs = Math.max(16, Math.round(w / 22));
      g.font = "700 " + fs + "px system-ui,sans-serif";
      if (!res || !res.box) {
        var tw0 = g.measureText(look.label).width;
        g.fillStyle = "rgba(0,0,0,.55)"; g.fillRect(8, 8, tw0 + 16, fs + 14);
        g.fillStyle = look.color || "#fff"; g.fillText(look.label, 16, fs + 12); return;
      }
      var b = res.box, x = w - b.x - b.width, lw = Math.max(3, Math.round(w / 140));   // the video is mirrored
      g.lineWidth = lw; g.strokeStyle = look.color; g.strokeRect(x, b.y, b.width, b.height);
      var tw = g.measureText(look.label).width, pad = Math.round(fs / 3), top = Math.max(0, b.y - fs - 2 * pad - lw / 2);
      var lx = Math.max(0, Math.min(x - lw / 2, w - tw - 2 * pad));
      g.fillStyle = look.color; g.fillRect(lx, top, tw + 2 * pad, fs + 2 * pad);
      g.fillStyle = look.text || "#06140b"; g.fillText(look.label, lx + pad, top + pad + fs * 0.85);
    }
    function tick(g) {
      if (!running || g !== gen) return;      // stopped, or an older loop after a restart
      var want = (n % (opts.encodeEvery || 1)) === 0, started = Date.now();
      Promise.resolve(window.BankFace.detectLive(opts.video, want)).then(function (res) {
        if (!running || g !== gen || res === undefined) return;     // stopped, or video not ready yet
        n++; frames++;
        var ms = Date.now() - started; times.push(ms); if (times.length > 20) times.shift();
        if (res === null) res = { box: null };
        if (res.t === undefined) res.t = now();
        self.last = res;
        var look = opts.onFrame(res);
        if (!running || g !== gen) return;       // onFrame decided and finished the camera
        self.lastLook = look;
        draw(res, look);
      }).catch(function (e) { if (opts.onStatus) opts.onStatus("Face model error: " + e.message, "bad"); })
        .then(function () { if (running && g === gen) setTimeout(function () { tick(g); }, Math.max(0, 15 - (Date.now() - started))); });
    }
    /* frames per second over the last 20 analysed frames */
    this.fps = function () {
      if (!times.length) return 0;
      var s = times.reduce(function (a, b) { return a + b; }, 0) / times.length;
      return s > 0 ? 1000 / s : 0;
    };
    this.running = function () { return running; };
    this.start = function () {
      if (running) return Promise.resolve(true);
      opts.wrap.classList.remove("frozen");
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        if (opts.onStatus) opts.onStatus("This browser does not allow camera access on this page.", "bad");
        return Promise.resolve(false);
      }
      if (opts.onStatus) opts.onStatus("Opening the camera…");
      return navigator.mediaDevices.getUserMedia({ video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 } }, audio: false })
        .then(function (s) {
          stream = s; running = true; n = 0; frames = 0; t0 = Date.now(); times = [];
          opts.video.srcObject = s; opts.wrap.hidden = false;
          var p = opts.video.play && opts.video.play(); if (p && p.catch) p.catch(function () {});
          window.BankFace.loadModels(function (m) { if (opts.onStatus) opts.onStatus(m); }).catch(function (e) { if (opts.onStatus) opts.onStatus("Error: " + e.message, "bad"); });
          gen++; tick(gen);
          return true;
        }, function (e) { if (opts.onStatus) opts.onStatus(cameraError(e), "bad"); return false; });
    };
    function stopTracks() {
      running = false; gen++;
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      stream = null;
    }
    /* The decision is made: freeze the last frame with the box and the final label, then turn the camera OFF. */
    this.finish = function (res, look) {
      if (!running) return;
      self.lastLook = look;
      draw(res, look, true);
      stopTracks();
      try { opts.video.srcObject = null; } catch (e) { /* jsdom */ }
      opts.wrap.classList.add("frozen");
    };
    this.stop = function () {
      stopTracks();
      try { opts.video.srcObject = null; } catch (e) { /* jsdom */ }
      opts.wrap.classList.remove("frozen");
      opts.wrap.hidden = true;
      var c = opts.overlay, g = c && c.getContext && c.getContext("2d"); if (g) g.clearRect(0, 0, c.width, c.height);
    };
  }

  /* Branch enrolment (bank officer): example portrait, officer upload, or live camera capture. */
  function EnrolSlot(p, onFace) {
    var busy = false, self = this;
    this.lastExample = null;
    function status(msg, cls) { var el = $(p + "st"); el.className = "status" + (cls ? " " + cls : ""); el.textContent = msg; }
    this.status = status;
    function toCanvas(src, w, h) {
      var s = Math.min(1, MAX_SIDE / Math.max(w, h)), c = $(p + "cv");
      c.width = Math.max(1, Math.round(w * s)); c.height = Math.max(1, Math.round(h * s));
      var g = c.getContext && c.getContext("2d"); if (g) g.drawImage(src, 0, 0, c.width, c.height);
      c.hidden = false;
      return c;
    }
    function drawBoxes(c, res, best) {
      var g = c.getContext && c.getContext("2d"); if (!g) return;
      var lw = Math.max(2, Math.round(c.width / 160));
      res.forEach(function (r, i) {
        var b = r.detection.box;
        g.lineWidth = lw; g.setLineDash(i === best ? [] : [lw * 3, lw * 2]);
        g.strokeStyle = i === best ? "#2ea043" : "#9da7b3"; g.strokeRect(b.x, b.y, b.width, b.height);
      });
      g.setLineDash([]);
    }
    function analyse(meta, src, w, h) {
      if (busy) return Promise.resolve(null);
      busy = true;
      var c = toCanvas(src, w, h);
      status("Looking for a face…");
      return loadSsd(status).then(function () {
        var fa = window.faceapi;
        return fa.detectAllFaces(c, new fa.SsdMobilenetv1Options({ minConfidence: 0.5 })).withFaceLandmarks().withFaceDescriptors();
      }).then(function (res) {
        busy = false;
        if (!res.length) { status("No face found in this photo. Use a clear, front-facing photo with good light.", "bad"); onFace(null, meta); return null; }
        var best = 0;
        res.forEach(function (r, i) { if (r.detection.box.area > res[best].detection.box.area) best = i; });
        drawBoxes(c, res, best);
        status(res.length === 1 ? "1 face found." : res.length + " faces found; using the largest one (green box).", res.length === 1 ? "ok" : "warn");
        onFace(res[best].descriptor, meta);
        return res[best].descriptor;
      }).catch(function (e) { busy = false; status("Error: " + e.message, "bad"); return null; });
    }
    var good = null;
    var cam = new LiveCam({
      wrap: $(p + "live"), video: $(p + "vid"), overlay: $(p + "ov"), encodeEvery: 1,
      onStatus: status,
      onFrame: function (r) {
        good = null;
        if (!r.box) { $(p + "shot").disabled = true; status("No face: look at the camera."); return { label: "No face", color: "#e5534b" }; }
        if (r.count > 1) { $(p + "shot").disabled = true; status("Only one person in front of the camera, please.", "warn"); return { label: r.count + " faces: one person only", color: "#d29922" }; }
        if (r.descriptor) good = r;
        $(p + "shot").disabled = !good;
        status("1 face found. Press “Capture face” to enrol it.", "ok");
        return { label: "1 face \u2713", color: "#2ea043" };
      }
    });
    function camUi(on) { $(p + "cam").textContent = on ? "Close camera" : "Live camera"; $(p + "shot").hidden = !on; $(p + "shot").disabled = true; }
    this.useExample = function (ex) {
      cam.stop(); camUi(false);
      self.lastExample = ex;
      return new Promise(function (resolve) {
        var img = new Image();
        img.onload = function () { resolve(analyse({ source: "example", example: ex }, img, img.naturalWidth, img.naturalHeight)); };
        img.onerror = function () { status("Could not open this image.", "bad"); resolve(null); };
        img.src = "img/" + ex.key + ".jpg";
      });
    };
    function fromFile(file) {
      if (!file) return;
      if (!/^image\//.test(file.type)) { status("Please choose an image file (JPG, PNG, WebP…).", "bad"); return; }
      self.lastExample = null;
      var url = URL.createObjectURL(file), img = new Image();
      img.onload = function () { analyse({ source: "upload" }, img, img.naturalWidth, img.naturalHeight); URL.revokeObjectURL(url); };
      img.onerror = function () { status("Could not open this image.", "bad"); URL.revokeObjectURL(url); };
      img.src = url;
    }
    function toggleCam() {
      if (cam.running()) { cam.stop(); camUi(false); return; }
      $(p + "cv").hidden = true; self.lastExample = null;
      cam.start().then(function (ok) { camUi(ok); });
    }
    function capture() {
      if (!good) return;
      var r = good, v = $(p + "vid"), c = $(p + "cv");
      if (v.videoWidth) {
        var s = Math.min(1, MAX_SIDE / Math.max(v.videoWidth, v.videoHeight));
        c.width = Math.round(v.videoWidth * s); c.height = Math.round(v.videoHeight * s);
        var g = c.getContext && c.getContext("2d");
        if (g) { g.drawImage(v, 0, 0, c.width, c.height); g.lineWidth = 3; g.strokeStyle = "#2ea043"; g.strokeRect(r.box.x * s, r.box.y * s, r.box.width * s, r.box.height * s); }
        c.hidden = false;
      }
      cam.stop(); camUi(false);
      status("Face captured from the live camera.", "ok");
      onFace(r.descriptor, { source: "camera" });
    }
    EXAMPLES.forEach(function (e) {
      var b = document.createElement("button");
      b.type = "button"; b.className = "thumb";
      b.innerHTML = "<img src='img/" + e.key + ".jpg' alt='" + e.label + "'><span>" + e.label + "</span>";
      b.addEventListener("click", function () { self.useExample(e); });
      $(p + "ex").appendChild(b);
    });
    $(p + "file").addEventListener("change", function (ev) { cam.stop(); camUi(false); fromFile(ev.target.files[0]); ev.target.value = ""; });
    $(p + "cam").addEventListener("click", toggleCam);
    $(p + "shot").addEventListener("click", capture);
    this.cam = cam;
  }

  window.BankFace = { EnrolSlot: EnrolSlot, LiveCam: LiveCam, EXAMPLES: EXAMPLES, loadModels: loadModels, loadSsd: loadSsd,
    warmUp: warmUp, info: info, LIVE: LIVE, detectLive: detectLive, cameraError: cameraError };
})();
