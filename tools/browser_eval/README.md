# Browser face model: speed and LFW calibration (Node)

Runs the vendored `docs/vendor/face-api.js` (TensorFlow.js 4.22.0) in Node, with the plain `cpu` engine or the
vendored WebAssembly engine (`docs/vendor/*.wasm`).

```bash
npm install jpeg-js            # image decoding for the scripts
node tools/browser_eval/timing.js                      # ms per frame: cpu vs wasm
LFW_HOME=data/lfw_home node tools/browser_eval/lfw_descriptors.js   # descriptors (tiny + SSD) for LFW folds 1-5
node tools/browser_eval/metrics.js                     # EER, FAR/FRR per tolerance
```

`LFW_HOME` must contain `pairs.txt` and `lfw_funneled/` (the LFW data is not part of this repository).
Results used by the page: [`docs/browser_lfw.js`](../../docs/browser_lfw.js), [`results/browser_lfw_metrics.json`](../../results/browser_lfw_metrics.json).
