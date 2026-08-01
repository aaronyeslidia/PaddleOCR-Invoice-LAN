# PaddleOCR Invoice LAN

基于 PP-OCRv6 small 的本地票据 OCR 测试与局域网 API 项目，包含 CPU、NVIDIA GPU 两条独立推理路径，以及用于上传、对比结果和加载/卸载模型的 Web 前端。

当前主要针对中国增值税发票优化，也可用于测试出租车票、购物小票和其他文档。
订单图片可通过 `http://HOST_IP:8090/` 测试页上传，程序输出消费总金额和按阅读顺序拼接的其余文字。

## 已验证结果

在 96 份本地票据测试集中：

- PP-OCRv6 small GPU：平均 `0.467 秒/份`
- PP-OCRv6 small CPU：平均 `0.476 秒/份`
- 购买方名称、销售方名称、销售方税号、金额：CPU/GPU `96/96` 一致
- CPU 版本适合作为不占显存的默认服务

测试硬件为 AMD Ryzen 9 9950X3D 与 NVIDIA RTX 5090。其他电脑应根据实际 CPU、GPU、驱动和操作系统调整部署方式。

## 部署

请先完整阅读 [DEPLOYMENT.md](DEPLOYMENT.md)。该文档专门用于把项目交接给另一台电脑上的 AI，记录了：

- 已验证的软件版本与启动参数
- Hugging Face 官方模型和固定 commit
- CPU/GPU 服务端口与 API 协议
- OCR 配置、模型目录挂载和局域网要求
- 回归基准、已知问题与验证步骤

模型权重、真实发票、测试结果和本地密码不会提交到本仓库。

## 目录

```text
frontend/                         Web 测试界面
manager/                          模型加载/卸载服务
order_api/                        订单金额与正文提取 API（端口 8090）
deploy/paddleocr-vl-sm120/        当前 RTX 5090 Docker 配置与 OCR YAML
batch_invoice_ocr.py              批量发票测试
compare_ocr_models.py             OCR 模型对比工具
compare_small_cpu_gpu.py          small CPU/GPU 对比工具
DEPLOYMENT.md                     完整部署交接说明
```

## 安全

服务设计用于可信局域网。不要把 OCR API 或挂载 Docker socket 的模型管理服务直接暴露到互联网。部署时请更换管理密码，并仅通过系统防火墙向专用网络开放必要端口。
