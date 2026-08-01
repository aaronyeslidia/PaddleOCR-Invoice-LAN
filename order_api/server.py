import base64
import json
import os
import re
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

BACKEND_URL = os.getenv("OCR_BACKEND_URL", "http://pp-ocr-small-api:8080/ocr")
PORT = int(os.getenv("PORT", "8080"))
REQUEST_LIMIT = int(os.getenv("REQUEST_LIMIT_MB", "100")) * 1024 * 1024

INDEX_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>订单识别 API</title><style>
:root{color-scheme:dark;font-family:Inter,"Microsoft YaHei",sans-serif;background:#0b1017;color:#edf4ff}
body{max-width:900px;margin:0 auto;padding:40px 20px}.card{background:#131c27;border:1px solid #263547;border-radius:18px;padding:24px;margin:18px 0}
h1{font-size:34px;margin:0 0 8px}.muted{color:#91a2b8}.drop{display:block;border:2px dashed #3a526c;border-radius:14px;padding:30px;text-align:center;cursor:pointer}
input{display:none}button{background:#52d6a3;color:#07130e;border:0;border-radius:10px;padding:12px 20px;font-weight:800;cursor:pointer;margin-top:14px}
button:disabled{opacity:.45;cursor:wait}.amount{font-size:42px;color:#65e6b4;font-weight:900;margin:8px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.7}
.status{display:inline-block;padding:5px 10px;border-radius:999px;background:#203246;color:#b9c9dc;font-size:13px}
</style></head><body><span class="status" id="health">检查服务…</span><h1>订单识别</h1><p class="muted">PP-OCRv6 small GPU · API 端口 8090</p>
<div class="card"><label class="drop" for="file">选择或拖入订单图片<br><small class="muted">JPG、PNG、WEBP 等图片，最大 100 MB</small></label><input id="file" type="file" accept="image/*"><div id="name" class="muted"></div><button id="run" disabled>开始识别</button></div>
<div class="card" id="result" hidden><div class="muted">消费总金额（CNY）</div><div class="amount" id="amount"></div><div class="muted">其余文字</div><pre id="text"></pre><details><summary>调试信息</summary><pre id="debug"></pre></details></div>
<script>
const file=document.querySelector('#file'),run=document.querySelector('#run'),result=document.querySelector('#result');
fetch('/health').then(r=>r.json()).then(x=>health.textContent=x.status==='healthy'?'服务正常':'后端未加载').catch(()=>health.textContent='服务异常');
file.onchange=()=>{name.textContent=file.files[0]?.name||'';run.disabled=!file.files.length};
run.onclick=async()=>{run.disabled=true;run.textContent='识别中…';result.hidden=true;try{const f=file.files[0],data=await new Promise((ok,no)=>{const r=new FileReader;r.onload=()=>ok(r.result.split(',')[1]);r.onerror=no;r.readAsDataURL(f)});const response=await fetch('/recognize',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({file:data,fileType:1})});const payload=await response.json();if(!response.ok)throw new Error(payload.error||response.status);amount.textContent='¥'+payload.total_amount;text.textContent=payload.text;debug.textContent=JSON.stringify(payload,null,2);result.hidden=false}catch(e){alert(e.message)}finally{run.disabled=false;run.textContent='开始识别'}};
</script></body></html>"""

MONEY_RE = re.compile(r"(?P<currency>[¥￥]?)\s*(?P<amount>[-−]?\d{1,7}(?:\.\d{1,2})?)")
PRIMARY_PATTERNS = (
    (re.compile(r"(?:实付款|实付金额|支付金额)\s*[：:]?\s*[¥￥]?\s*([-−]?\d+(?:\.\d{1,2})?)"), 165),
    (re.compile(r"实付\s*[：:]?\s*[¥￥]?\s*([-−]?\d+(?:\.\d{1,2})?)"), 125),
    (re.compile(r"(?:合计|总计|共计)\s*[：:]?\s*[¥￥]?\s*([-−]?\d+(?:\.\d{1,2})?)"), 115),
    (re.compile(r"(?:转账|收款)\s*[¥￥]\s*([-−]?\d+(?:\.\d{1,2})?)"), 105),
)
NEGATIVE_CONTEXT = ("优惠", "共减", "立减", "运费", "原价", "到手", "单价", "成长值")
STATUS_CONTEXT = ("已收款", "已被接收", "支付成功", "交易成功", "已完成", "转账")


def entries_from_payload(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], float, float]:
    pages = ((payload.get("result") or {}).get("ocrResults") or [])
    if not pages:
        return [], 1, 1
    page = pages[0].get("prunedResult") or {}
    texts = page.get("rec_texts") or []
    boxes = page.get("rec_boxes") or []
    scores = page.get("rec_scores") or []
    entries = []
    for index, value in enumerate(texts):
        text = str(value or "").strip()
        if not text:
            continue
        box = boxes[index] if index < len(boxes) else [0, 0, 0, 0]
        score = float(scores[index]) if index < len(scores) else None
        x1, y1, x2, y2 = (list(box) + [0, 0, 0, 0])[:4]
        entries.append({
            "text": text,
            "box": [float(x1), float(y1), float(x2), float(y2)],
            "x": (float(x1) + float(x2)) / 2,
            "y": (float(y1) + float(y2)) / 2,
            "height": max(0.0, float(y2) - float(y1)),
            "score": score,
        })
    width = float(page.get("width") or max([entry["box"][2] for entry in entries] or [1]))
    height = float(page.get("height") or max([entry["box"][3] for entry in entries] or [1]))
    return entries, width, height


def normalized_amount(value: str) -> str:
    return f"{abs(float(value.replace('−', '-'))):.2f}"


def money_candidates(entries: list[dict[str, Any]], page_height: float) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    median_height = sorted([entry["height"] for entry in entries if entry["height"] > 0])
    median_height = median_height[len(median_height) // 2] if median_height else 1
    texts = [entry["text"] for entry in entries]
    for index, entry in enumerate(entries):
        text = entry["text"]
        nearby = " ".join(texts[max(0, index - 1):index + 2])
        adjacent_texts = [texts[position] for position in (index - 1, index + 1) if 0 <= position < len(texts)]
        explicit: dict[str, int] = {}
        for pattern, score in PRIMARY_PATTERNS:
            for match in pattern.finditer(text):
                explicit[normalized_amount(match.group(1))] = max(score, explicit.get(normalized_amount(match.group(1)), 0))
        for match in MONEY_RE.finditer(text):
            raw = match.group("amount").replace("−", "-")
            currency = match.group("currency")
            if not currency and "." not in raw and not raw.startswith("-"):
                continue
            amount = normalized_amount(raw)
            score = explicit.get(amount, 0)
            reasons = []
            if score:
                reasons.append("keyword")
            amount_only = bool(re.fullmatch(r"\s*[¥￥]?\s*[-−]?\d+(?:\.\d{1,2})?\s*", text))
            adjacent_primary = any(
                re.search(r"实付款|实付金额|支付金额", value)
                and (not MONEY_RE.search(value) or re.search(r"共减|优惠|立减", value))
                for value in adjacent_texts
            )
            if amount_only and adjacent_primary and not score:
                score += 165
                reasons.append("adjacent-primary-keyword")
            if currency:
                score += 20
                reasons.append("currency")
            standalone_negative = bool(re.fullmatch(r"\s*[-−]\s*\d+(?:\.\d{1,2})\s*", text))
            if raw.startswith("-") and standalone_negative:
                score += 105
                reasons.append("negative-main-amount")
            if any(status in nearby for status in STATUS_CONTEXT):
                score += 35
                reasons.append("transaction-status")
            if entry["height"] >= median_height * 1.45:
                score += 25
                reasons.append("large-text")
            if entry["y"] < page_height * .45:
                score += 5
            local_context = text[max(0, match.start() - 8):match.end() + 2]
            for keyword in NEGATIVE_CONTEXT:
                if keyword in local_context and not (keyword == "运费" and any(primary in local_context for primary in ("实付", "合计", "总计"))):
                    score -= 90
                    reasons.append(f"excluded-{keyword}")
            if re.search(r"订单号|交易单号|商户单号|时间|日期", text):
                score -= 120
                reasons.append("identifier-or-date")
            if re.search(r"\d{4}[-年/]\d{1,2}[-月/]\d{1,2}", text):
                score -= 200
                reasons.append("date-format")
            candidates.append({
                "amount": amount,
                "raw": match.group(0).strip(),
                "source_text": text,
                "score": score,
                "reasons": reasons,
                "box": entry["box"],
                "ocr_confidence": entry["score"],
            })
    return sorted(candidates, key=lambda item: (-item["score"], item["box"][1], item["box"][0]))


def reading_order(entries: list[dict[str, Any]]) -> list[str]:
    ordered = sorted(entries, key=lambda entry: (entry["y"], entry["x"]))
    lines: list[dict[str, Any]] = []
    median_height = sorted([entry["height"] for entry in entries if entry["height"] > 0])
    tolerance = max(8.0, (median_height[len(median_height) // 2] if median_height else 16) * .55)
    for entry in ordered:
        line = lines[-1] if lines else None
        if not line or abs(entry["y"] - line["anchor_y"]) > tolerance:
            lines.append({"anchor_y": entry["y"], "entries": [entry]})
        else:
            line["entries"].append(entry)
    return [" ".join(item["text"] for item in sorted(line["entries"], key=lambda entry: entry["x"])) for line in lines]


def remove_amount(text: str, amount: str) -> str:
    number = re.escape(amount.rstrip("0").rstrip("."))
    pattern = re.compile(rf"(?<!\d)[¥￥]?\s*[-−]?{number}(?:0+)?(?!\d)")
    return re.sub(r"\s+", " ", pattern.sub("", text)).strip(" ：:，,;；")


def parse_order(payload: dict[str, Any]) -> dict[str, Any]:
    entries, _, height = entries_from_payload(payload)
    candidates = money_candidates(entries, height)
    deduplicated: list[dict[str, Any]] = []
    seen = set()
    for candidate in candidates:
        if candidate["amount"] in seen:
            continue
        seen.add(candidate["amount"])
        deduplicated.append(candidate)
    selected = deduplicated[0] if deduplicated else None
    amount = selected["amount"] if selected else ""
    paragraphs = reading_order(entries)
    if amount:
        paragraphs = [remove_amount(paragraph, amount) for paragraph in paragraphs]
    paragraphs = [paragraph for paragraph in paragraphs if paragraph]
    confidence = 0.0
    if selected:
        confidence = min(0.99, max(0.1, .5 + selected["score"] / 300))
    warnings = []
    if not selected:
        warnings.append("未找到金额")
    elif selected["score"] < 100:
        warnings.append("金额缺少明确的实付/合计语义，请人工复核")
    return {
        "total_amount": amount,
        "currency": "CNY" if amount else "",
        "text": " ".join(paragraphs),
        "paragraphs": paragraphs,
        "amount_source": selected["source_text"] if selected else "",
        "confidence": round(confidence, 3),
        "deduplicated_amounts": [item["amount"] for item in deduplicated],
        "amount_candidates": deduplicated[:10],
        "warnings": warnings,
    }


def backend_request(body: bytes) -> dict[str, Any]:
    request = urllib.request.Request(BACKEND_URL, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read().decode("utf-8"))


class Handler(BaseHTTPRequestHandler):
    server_version = "OrderOCR/1.0"

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(encoded)

    def send_html(self, status: int, html: str) -> None:
        encoded = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            return self.send_html(200, INDEX_HTML)
        if self.path == "/health":
            try:
                health_url = BACKEND_URL.rsplit("/", 1)[0] + "/health"
                with urllib.request.urlopen(health_url, timeout=3) as response:
                    backend_ok = response.status == 200
                return self.send_json(200 if backend_ok else 503, {"status": "healthy" if backend_ok else "degraded", "backend": backend_ok})
            except Exception as exc:
                return self.send_json(503, {"status": "degraded", "backend": False, "error": str(exc)})
        return self.send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path not in ("/recognize", "/api/v1/orders/recognize"):
            return self.send_json(404, {"error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > REQUEST_LIMIT:
                return self.send_json(413, {"error": "Invalid request size"})
            body = self.rfile.read(length)
            request_payload = json.loads(body)
            if not request_payload.get("file"):
                return self.send_json(400, {"error": "file must be a base64 string"})
            request_payload.setdefault("fileType", 1)
            request_payload.setdefault("visualize", False)
            request_payload.setdefault("useDocOrientationClassify", True)
            started = time.perf_counter()
            ocr_payload = backend_request(json.dumps(request_payload).encode("utf-8"))
            if ocr_payload.get("errorCode") not in (None, 0):
                return self.send_json(502, {"error": ocr_payload.get("errorMsg", "OCR backend failed")})
            result = parse_order(ocr_payload)
            result.update({"success": True, "backend": "PP-OCRv6-small-gpu", "elapsed_seconds": round(time.perf_counter() - started, 3)})
            return self.send_json(200, result)
        except urllib.error.URLError as exc:
            return self.send_json(503, {"error": f"OCR backend unavailable: {exc}"})
        except Exception as exc:
            return self.send_json(500, {"error": str(exc)})

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}", flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
