# PaddleOCR-VL 1.6 (NVIDIA Blackwell / SM120)

This directory tracks the official PaddleOCR Docker Compose deployment for
NVIDIA Blackwell GPUs, with local configuration for the API port and GPU ID.

## Start

```powershell
docker compose pull
docker compose up -d
docker compose ps
```

The services are exposed as follows:

- PaddleOCR-VL: `http://localhost:8080` (`POST /layout-parsing`)
- PP-OCR: `http://localhost:8081` (`POST /ocr`)
- PP-OCRv6 small: `http://localhost:8083` (`POST /ocr`)
- PP-OCRv6 small CPU: `http://localhost:8084` (`POST /ocr`)
- PP-StructureV3: `http://localhost:8082` (`POST /layout-parsing`)

The VLM container is intentionally internal: clients should call the complete
API so layout detection, region recognition, and result merging all run.

For local invoice and order recognition, `vllm-backend-local.yaml` limits the
context and batch ceiling to 8192 tokens and reserves exactly 2 GiB for the KV
cache. This avoids the official server default of reserving roughly half of a
32 GB GPU for concurrent requests.

The PP-OCR and PP-Structure services use a small derived image that upgrades
the official Blackwell runtime to PaddleOCR 3.7.0. This is required because
PP-OCRv6 was introduced in 3.7, while the current PaddleOCR-VL offline image
contains PaddleOCR 3.6.0.

## Stop

```powershell
docker compose down
```

Source: PaddlePaddle/PaddleOCR
`deploy/paddleocr_vl_docker/accelerators/nvidia-gpu-sm120`.
