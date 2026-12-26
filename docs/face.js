/* Face capture slots (examples / upload / camera) with @vladmandic/face-api, all in the browser.
   Photos are drawn on a local canvas; nothing is uploaded. */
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
  var modelsPromise = null;

  function loadModels(onMsg) {
    if (modelsPromise) return modelsPromise;
    var fa = window.faceapi;
    if (!fa) return Promise.reject(new Error("the face library did not load"));
    if (onMsg) onMsg("Loading the face models (about 12 MB, only the first time)…");
    modelsPromise = fa.tf.setBackend("webgl").catch(function () { return false; })
      .then(function (ok) { return ok ? true : fa.tf.setBackend("cpu"); })
      .then(function () { return fa.tf.ready(); })
      .then(function () {
        return Promise.all([
          fa.nets.ssdMobilenetv1.loadFromUri("models"),
          fa.nets.faceLandmark68Net.loadFromUri("models"),
          fa.nets.faceRecognitionNet.loadFromUri("models")
        ]);
      })
      .catch(function (e) { modelsPromise = null; throw e; });
    return modelsPromise;
  }

  /* p = id prefix ("fE" or "fA"); onFace(descriptor, meta) is called with the largest face */
  function FaceSlot(p, onFace) {
    var busy = false, stream = null, self = this;
    this.lastExample = null;
    function status(msg, cls) { var el = $(p + "st"); el.className = "status" + (cls ? " " + cls : ""); el.textContent = msg; }
    this.status = status;

    function toCanvas(src, w, h) {
      var s = Math.min(1, MAX_SIDE / Math.max(w, h)), c = $(p + "cv");
      c.width = Math.max(1, Math.round(w * s)); c.height = Math.max(1, Math.round(h * s));
      c.getContext("2d").drawImage(src, 0, 0, c.width, c.height);
      c.hidden = false;
      return c;
    }
    function drawBoxes(c, res, best) {
      var g = c.getContext("2d"), lw = Math.max(2, Math.round(c.width / 160));
      res.forEach(function (r, i) {
        var b = r.detection.box;
        g.lineWidth = lw; g.setLineDash(i === best ? [] : [lw * 3, lw * 2]);
        g.strokeStyle = i === best ? "#2ea043" : "#9da7b3";
        g.strokeRect(b.x, b.y, b.width, b.height);
      });
      g.setLineDash([]);
    }
    function analyse(meta, src, w, h) {
      if (busy) return Promise.resolve(null);
      busy = true;
      var c = toCanvas(src, w, h);
      status("Looking for a face…");
      return loadModels(status).then(function () {
        var fa = window.faceapi;
        return fa.detectAllFaces(c, new fa.SsdMobilenetv1Options({ minConfidence: 0.5 })).withFaceLandmarks().withFaceDescriptors();
      }).then(function (res) {
        busy = false;
        if (!res.length) {
          status("No face found in this photo. Try a clear, front-facing photo with good light.", "bad");
          onFace(null, meta);
          return null;
        }
        var best = 0;
        res.forEach(function (r, i) { if (r.detection.box.area > res[best].detection.box.area) best = i; });
        drawBoxes(c, res, best);
        status(res.length === 1 ? "1 face found." : res.length + " faces found; using the largest one (green box).", res.length === 1 ? "ok" : "warn");
        onFace(res[best].descriptor, meta);
        return res[best].descriptor;
      }).catch(function (e) { busy = false; status("Error: " + e.message, "bad"); return null; });
    }
    this.useExample = function (ex) {
      stopCam();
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
    function stopCam() {
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      stream = null; $(p + "vid").hidden = true; $(p + "shot").hidden = true; $(p + "cam").textContent = "Use camera";
    }
    function toggleCam() {
      if (stream) { stopCam(); return; }
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { status("This browser does not allow camera access here.", "bad"); return; }
      navigator.mediaDevices.getUserMedia({ video: { facingMode: "user" }, audio: false }).then(function (s) {
        stream = s; var v = $(p + "vid"); v.srcObject = s; v.hidden = false; v.play();
        $(p + "shot").hidden = false; $(p + "cam").textContent = "Close camera"; $(p + "cv").hidden = true;
        status("Look at the camera, then press “Take photo”.");
        loadModels().catch(function () {});
      }).catch(function (e) { status("Camera not available: " + e.message, "bad"); });
    }
    function takeShot() {
      var v = $(p + "vid"); if (!v.videoWidth) return;
      var c = document.createElement("canvas"); c.width = v.videoWidth; c.height = v.videoHeight;
      c.getContext("2d").drawImage(v, 0, 0); stopCam(); self.lastExample = null;
      analyse({ source: "camera" }, c, c.width, c.height);
    }
    EXAMPLES.forEach(function (e) {
      var b = document.createElement("button");
      b.type = "button"; b.className = "thumb";
      b.innerHTML = "<img src='img/" + e.key + ".jpg' alt='" + e.label + "'><span>" + e.label + "</span>";
      b.addEventListener("click", function () { self.useExample(e); });
      $(p + "ex").appendChild(b);
    });
    $(p + "file").addEventListener("change", function (ev) { stopCam(); fromFile(ev.target.files[0]); ev.target.value = ""; });
    $(p + "cam").addEventListener("click", toggleCam);
    $(p + "shot").addEventListener("click", takeShot);
  }

  window.BankFace = { FaceSlot: FaceSlot, EXAMPLES: EXAMPLES, loadModels: loadModels };
})();
