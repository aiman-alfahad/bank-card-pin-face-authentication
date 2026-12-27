# Vendored third-party files

Served with the demo so the page has no CDN dependency at runtime.

| File | Source | Version | License |
|---|---|---|---|
| `face-api.js` | [`@vladmandic/face-api`](https://github.com/vladmandic/face-api) `dist/face-api.js` (browser bundle, includes TensorFlow.js) | 1.7.15 | MIT, © Vladimir Mandic ([LICENSE-face-api.txt](LICENSE-face-api.txt)) |
| TensorFlow.js (bundled inside `face-api.js`) | [tensorflow/tfjs](https://github.com/tensorflow/tfjs) | 4.22.0 | Apache-2.0 ([LICENSE-tensorflow-js.txt](LICENSE-tensorflow-js.txt)) |
| `../models/ssd_mobilenetv1_model*`, `../models/tiny_face_detector_model*`, `../models/face_landmark_68_model*`, `../models/face_recognition_model*` | `@vladmandic/face-api/model/` (weights from face-api.js; the recognition net is a port of dlib's ResNet face model) | 1.7.15 | MIT |

Files are copied unchanged from the npm package.
