# PP-OCRv6 small 发票识别部署交接说明

> 本文面向未来在另一台电脑上协助部署的 AI。请先阅读全文，再根据目标电脑的操作系统、CPU、GPU、驱动和网络情况选择具体安装命令。不要机械照搬当前机器的 CUDA 镜像。

## 1. 目标

部署两条互相独立、可以手动加载或卸载的推理路径：

- `PP-OCRv6 small GPU`：局域网 API 默认端口 `8083`
- `PP-OCRv6 small CPU`：局域网 API 默认端口 `8084`
- 可选测试前端：局域网端口 `3000`
- 订单识别 API：局域网端口 `8090`，复用 small GPU，不额外加载模型

订单服务同时提供 `http://HOST_IP:8090/` 上传测试页、`GET /health`
健康检查，以及 `POST /recognize` / `POST /api/v1/orders/recognize` 两个识别入口。

用途以中国增值税发票为主，也会测试出租车票、购物小票等票据。API 必须监听 `0.0.0.0`，但只允许可信局域网访问，不应直接暴露到互联网。

## 2. 当前已验证环境

- 主机：Windows 11、Docker Desktop、WSL2
- CPU：AMD Ryzen 9 9950X3D
- GPU：NVIDIA RTX 5090（Blackwell / SM120）
- PaddleOCR：`3.7.0`
- CPU PaddlePaddle：`3.2.1`
- CPU 线程数：`16`
- GPU 设备：`gpu:0`
- 当前工作目录：`E:\AI\paddleocr`

现有可工作的部署位于 `deploy/paddleocr-vl-sm120/`。不要重新引入 PaddleOCR-VL 或 PP-StructureV3；当前目标只保留 PP-OCRv6 small CPU/GPU。

## 3. 模型组成与固定版本

完整流水线不是一个权重文件，而是以下四个 PaddlePaddle 官方 Hugging Face 仓库。新电脑应下载到一个宿主机模型目录，并由 CPU/GPU 服务只读共享。

| 用途 | Hugging Face 仓库 | 已验证 commit |
|---|---|---|
| 文字检测 | `PaddlePaddle/PP-OCRv6_small_det` | `106c97591b235f607453300d9fc8c1cad1b25488` |
| 文字识别 | `PaddlePaddle/PP-OCRv6_small_rec` | `bd619643acac4b9650c040234da8d944476ee3f1` |
| 页面方向 | `PaddlePaddle/PP-LCNet_x1_0_doc_ori` | `d3b95a6dff5fe8a94f2748e12b61cb26818a0df8` |
| 文字行方向 | `PaddlePaddle/PP-LCNet_x1_0_textline_ori` | `cd237a44b0e359d4fe38310a416203cf7403faa5` |

每个模型至少下载：

- `inference.json`
- `inference.pdiparams`
- `inference.yml`
- 两个方向模型另有 `config.json`，一并保留

不要使用浮动的 `main` 作为可复现版本。可使用 `huggingface-cli download REPO --revision COMMIT --local-dir DIR`，也可以让目标电脑上的 AI 选择其他可靠的断点续传方式。

## 4. OCR 配置

已有配置：

- GPU：`deploy/paddleocr-vl-sm120/ocr-small.yaml`
- CPU：`deploy/paddleocr-vl-sm120/ocr-small-cpu.yaml`

CPU 配置关闭了 `use_doc_unwarping`，这是当前发票测试采用的稳妥设置；页面方向和文字行方向仍开启。检测与识别关键参数：

```yaml
TextDetection:
  model_name: PP-OCRv6_small_det
  limit_side_len: 64
  limit_type: min
  max_side_limit: 4000
  thresh: 0.3
  box_thresh: 0.6
  unclip_ratio: 1.5

TextRecognition:
  model_name: PP-OCRv6_small_rec
  batch_size: 6
  score_thresh: 0.0
```

从 Hugging Face 手工下载模型后，应把四处 `model_dir: null` 改成容器中的绝对目录，例如：

```yaml
model_dir: /models/PP-OCRv6_small_det
```

并把宿主机模型根目录挂载为 `/models:ro`。CPU 与 GPU 必须使用同一份权重，避免重复下载。

## 5. 服务启动原则

建议继续使用 Docker Compose，但 Compose 文件可以由目标电脑上的 AI 根据实际环境重新整理：

- CPU 命令：`paddlex --serve --pipeline /path/ocr-small-cpu.yaml --device cpu --port 8080`
- GPU 命令：`paddlex --serve --pipeline /path/ocr-small.yaml --device gpu:0 --port 8080`
- CPU 端口映射：`0.0.0.0:8084:8080`
- GPU 端口映射：`0.0.0.0:8083:8080`
- 模型挂载：`HOST_MODEL_DIR:/models:ro`
- CPU 环境变量：`OMP_NUM_THREADS=16`、`OPENBLAS_NUM_THREADS=16`、`FLAGS_paddle_num_threads=16`
- 两个容器必须能单独 start/stop，以便释放 GPU 显存或 CPU 内存

RTX 5090 当前可用 GPU 基础镜像为 PaddleOCR 官方 Blackwell/SM120 镜像，再将 PaddleOCR 升级到 `3.7.0`。其他显卡不要照搬 SM120 镜像，应根据其 CUDA 与计算能力选择官方镜像。

CPU 当前已验证的处理方法是卸载 `paddlepaddle-gpu` 后安装 `paddlepaddle==3.2.1`。目标电脑也可以使用干净的 CPU Python 镜像，只要完成健康检查和样本回归即可。

## 6. API 协议

健康检查：

```http
GET http://HOST_IP:8084/health
GET http://HOST_IP:8083/health
```

OCR 请求：

```http
POST http://HOST_IP:8084/ocr
Content-Type: application/json
```

请求体中的 `file` 是完整文件的 Base64 字符串；PDF 的 `fileType` 为 `0`，图片为 `1`：

```json
{
  "file": "BASE64_DATA",
  "fileType": 0,
  "visualize": false,
  "useDocOrientationClassify": true
}
```

GPU 只需把端口换成 `8083`。现有前端请求实现可参考 `frontend/app.js` 中的 `requestBody()` 与 `runEngine()`。

## 7. 前端和模型加载按钮

现有前端位于 `frontend/`，Nginx 反向代理配置位于 `frontend/nginx.conf`：

- `/api/ocr-small/` → GPU small
- `/api/ocr-small-cpu/` → CPU small
- `/api/manage/` → 模型管理服务

管理服务位于 `manager/server.py`，通过 Docker socket 对两个固定容器执行 start/stop。它有较高本机权限，只能用于可信局域网，并应设置强 `CONTROL_TOKEN`。目标电脑上的 AI 可以沿用它，也可以根据现场情况改成更简单的 Compose start/stop；不要为了形式一致牺牲可维护性。

## 8. 回归基准

当前测试集有 96 份文件，CPU/GPU small 全部成功：

| 指标 | GPU small | CPU small |
|---|---:|---:|
| 平均耗时 | 0.467 秒 | 0.476 秒 |
| 中位耗时 | 0.428 秒 | 0.471 秒 |
| 平均置信度 | 97.64% | 97.61% |

字段一致情况：购买方名称、销售方名称、销售方税号、金额均为 `96/96`；发票号码、日期、购买方税号均为 `95/96`。主要差异集中在开票人和发票标题标点。

已知困难样本：低清图片可能把税号中的 `Q` 与 `O` 混淆；CPU/GPU 浮点推理也可能导致边缘文字框是否保留的差异。换机后至少选取清晰 PDF、低清 JPG、出租车票各一份回归，不要只检查 `/health`。

测试脚本：

- `compare_small_cpu_gpu.py`
- `batch_invoice_ocr.py`
- `compare_ocr_models.py`

真实测试集、原始识别结果和发票不得上传到 GitHub。

## 9. GitHub 应包含与排除的内容

应包含源码、YAML、Dockerfile/Compose（如果保留）、本文档和脱敏示例。必须排除：

- `测试集/`
- `tmp/`
- `PaddlePaddle/` 中的 GGUF/模型权重
- Hugging Face 模型缓存
- `.env`、`.env.local` 和管理密码
- 真实 PDF/JPG/PNG 发票

## 10. 交给未来 AI 的建议提示词

```text
请先完整阅读仓库中的 DEPLOYMENT.md。根据当前电脑的操作系统、CPU、NVIDIA
显卡及驱动，部署 PP-OCRv6 small CPU 或 GPU 服务。模型从文档列出的 Hugging
Face 固定 commit 下载，不要提交到 Git。完成 /health、一次 PDF API 请求、一次
低清图片请求和局域网访问验证，并记录最终版本与启动命令。遇到镜像或依赖问题时，
以当前硬件兼容性为准排查，不要强行照搬 RTX 5090 的 SM120 镜像。
```
