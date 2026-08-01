import argparse
import base64
import csv
import json
import re
import time
import urllib.request
from pathlib import Path


FIELD_NAMES = (
    "invoice_type", "invoice_number", "date", "buyer_name", "buyer_tax_id",
    "seller_name", "seller_tax_id", "total", "issuer",
)


def post_json(url, payload, timeout=180):
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def clean_value(value):
    return re.sub(r"^[：:\s]+|[：:\s]+$", "", value or "")


def extract_page(page):
    result = page.get("prunedResult") or {}
    texts = [str(value).strip() for value in result.get("rec_texts") or []]
    scores = [float(value) for value in result.get("rec_scores") or []]
    boxes = result.get("rec_boxes") or result.get("rec_polys") or []
    entries = []
    for index, text in enumerate(texts):
        flat = []
        for value in (boxes[index] if index < len(boxes) else []):
            flat.extend(value if isinstance(value, list) else [value])
        xs = [float(value) for value in flat[0::2]]
        ys = [float(value) for value in flat[1::2]]
        entries.append({
            "text": text,
            "score": scores[index] if index < len(scores) else None,
            "x": sum(xs) / len(xs) if xs else 0,
            "y": sum(ys) / len(ys) if ys else 0,
        })
    joined = "\n".join(texts)
    page_width = max((entry["x"] for entry in entries), default=1)

    def match(pattern):
        found = re.search(pattern, joined, re.I)
        return clean_value(found.group(1)) if found else ""

    names = [entry for entry in entries if re.match(r"^名称\s*[：:]", entry["text"])]
    tax_ids = [entry for entry in entries if "纳税人识别号" in entry["text"]]
    buyer_name = next((x for x in names if x["x"] < page_width / 2), names[0] if names else None)
    seller_name = next((x for x in names if x["x"] >= page_width / 2), names[1] if len(names) > 1 else None)
    buyer_tax = next((x for x in tax_ids if x["x"] < page_width / 2), tax_ids[0] if tax_ids else None)
    seller_tax = next((x for x in tax_ids if x["x"] >= page_width / 2), tax_ids[1] if len(tax_ids) > 1 else None)

    fields = {
        "invoice_type": next((x for x in texts if "发票" in x and len(x) <= 30), ""),
        "invoice_number": match(r"(?:发票号码|发票代码)[：:]?\s*([0-9A-Za-z]{8,24})"),
        "date": match(r"开票日期[：:]?\s*([^\n]+)"),
        "buyer_name": re.sub(r"^名称\s*[：:]\s*", "", buyer_name["text"]) if buyer_name else "",
        "buyer_tax_id": re.sub(r"^.*纳税人识别号\s*[：:]\s*", "", buyer_tax["text"]) if buyer_tax else "",
        "seller_name": re.sub(r"^名称\s*[：:]\s*", "", seller_name["text"]) if seller_name else "",
        "seller_tax_id": re.sub(r"^.*纳税人识别号\s*[：:]\s*", "", seller_tax["text"]) if seller_tax else "",
        "total": match(r"[（(]小写[）)]\s*[¥￥]?\s*([0-9,]+(?:\.[0-9]{1,2})?)"),
        "issuer": match(r"开票人[：:]?\s*([^\n]+)"),
    }
    if not fields["invoice_number"]:
        candidates = re.findall(r"(?<![A-Za-z0-9])\d{20}(?![A-Za-z0-9])", joined)
        fields["invoice_number"] = candidates[0] if candidates else ""
    return fields, entries


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=r"E:\AI\paddleocr\测试集")
    parser.add_argument("--output", default=r"E:\AI\paddleocr\tmp\invoice-benchmark")
    parser.add_argument("--url", default="http://127.0.0.1:8081/ocr")
    args = parser.parse_args()
    input_dir, output_dir = Path(args.input), Path(args.output)
    raw_dir = output_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(path for path in input_dir.iterdir() if path.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"})
    rows = []
    for position, path in enumerate(files, 1):
        started = time.perf_counter()
        row = {"file": path.name, "ok": False, "pages": 0, "seconds": 0, "error": ""}
        try:
            payload = {
                "file": base64.b64encode(path.read_bytes()).decode("ascii"),
                "fileType": 0 if path.suffix.lower() == ".pdf" else 1,
                "visualize": False,
                "useDocOrientationClassify": True,
            }
            response = post_json(args.url, payload)
            if response.get("errorCode") not in (None, 0):
                raise RuntimeError(response.get("errorMsg") or f"errorCode={response.get('errorCode')}")
            pages = (response.get("result") or {}).get("ocrResults") or []
            all_fields, all_entries = [], []
            for page in pages:
                fields, entries = extract_page(page)
                all_fields.append(fields)
                all_entries.extend(entries)
            fields = all_fields[0] if all_fields else {name: "" for name in FIELD_NAMES}
            valid_scores = [entry["score"] for entry in all_entries if entry["score"] is not None]
            low_scores = [score for score in valid_scores if score < 0.80]
            coverage = sum(bool(fields.get(name)) for name in FIELD_NAMES) / len(FIELD_NAMES)
            row.update(fields)
            row.update({
                "ok": True,
                "pages": len(pages),
                "text_lines": len(all_entries),
                "avg_confidence": round(sum(valid_scores) / len(valid_scores), 4) if valid_scores else 0,
                "low_confidence_lines": len(low_scores),
                "field_coverage": round(coverage, 4),
            })
            (raw_dir / f"{path.stem}.json").write_text(json.dumps(response, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            row["error"] = str(exc)
        row["seconds"] = round(time.perf_counter() - started, 3)
        rows.append(row)
        print(f"[{position:02d}/{len(files)}] {path.name}: ok={row['ok']} coverage={row.get('field_coverage', 0):.0%} {row['seconds']:.2f}s", flush=True)

    columns = ["file", "ok", "pages", "seconds", "text_lines", "avg_confidence", "low_confidence_lines", "field_coverage", *FIELD_NAMES, "error"]
    with (output_dir / "results.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    successful = [row for row in rows if row["ok"]]
    summary = {
        "files": len(rows),
        "successful": len(successful),
        "failed": len(rows) - len(successful),
        "average_seconds": round(sum(row["seconds"] for row in successful) / len(successful), 3) if successful else 0,
        "average_confidence": round(sum(row.get("avg_confidence", 0) for row in successful) / len(successful), 4) if successful else 0,
        "average_field_coverage": round(sum(row.get("field_coverage", 0) for row in successful) / len(successful), 4) if successful else 0,
        "field_presence": {name: sum(bool(row.get(name)) for row in successful) for name in FIELD_NAMES},
        "lowest_coverage": sorted(
            ({"file": row["file"], "coverage": row.get("field_coverage", 0), "confidence": row.get("avg_confidence", 0)} for row in successful),
            key=lambda item: (item["coverage"], item["confidence"]),
        )[:15],
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
