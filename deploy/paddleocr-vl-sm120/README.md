# PP-OCRv6 local invoice services

This directory now retains only the classic PP-OCR services used by the local
invoice lab. PaddleOCR-VL and PP-StructureV3 are retired from the active UI;
the small CPU/GPU paths are the supported options.

## Active endpoints

- PP-OCRv6 small GPU: `http://localhost:8083/ocr`
- PP-OCRv6 small CPU: `http://localhost:8084/ocr`
- Test UI: `http://localhost:3000`
- Order OCR API: `http://localhost:8090/recognize` (reuses small GPU)

The GPU image uses the official NVIDIA Blackwell/SM120 runtime as its build
base and upgrades PaddleOCR to 3.7.0. This base is an implementation detail;
there is no PaddleOCR-VL service or VLM server in the Compose application.

Downloaded classic OCR models persist in the `pp-ocr-small-models` Docker
volume. The CPU and GPU services can be loaded and unloaded independently.

See the repository-level `DEPLOYMENT.md` for model revisions, API requests,
LAN access and migration guidance.
