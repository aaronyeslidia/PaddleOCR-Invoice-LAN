# Order OCR API

This lightweight service reuses the existing PP-OCRv6 small GPU container. It
does not load another model or consume additional model VRAM.

## Endpoints

- `GET /health`
- `GET /` (local upload test page)
- `POST /recognize`
- `POST /api/v1/orders/recognize` (versioned alias)

The default LAN port is `8090`. The small GPU OCR backend must be loaded and
healthy; otherwise health and recognition return HTTP 503.

## Request

```json
{
  "file": "BASE64_IMAGE_DATA",
  "fileType": 1,
  "visualize": false,
  "useDocOrientationClassify": true
}
```

## Response

```json
{
  "success": true,
  "backend": "PP-OCRv6-small-gpu",
  "total_amount": "303.86",
  "currency": "CNY",
  "text": "除消费总金额外的其余文字，段落之间用空格连接",
  "paragraphs": ["按视觉阅读顺序排列的原始段落"],
  "amount_source": "实付款￥303.86",
  "confidence": 0.99,
  "deduplicated_amounts": ["303.86"],
  "amount_candidates": [],
  "warnings": [],
  "elapsed_seconds": 0.52
}
```

Repeated equal transfer amounts in the same image are deduplicated. The full
OCR text is retained in reading order, while occurrences of the selected total
amount are removed from the `text` and `paragraphs` fields.

## Validation

The amount parser has been validated against all 36 current images in the
local `测试2` set, covering JD, Taobao/Tmall, WeChat transfers, payment bills,
Meituan and restaurant orders. The private samples are intentionally excluded
from Git.
