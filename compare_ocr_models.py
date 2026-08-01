import base64
import csv
import json
import re
import time
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path

from batch_invoice_ocr import FIELD_NAMES, extract_page


ROOT = Path(r"E:\AI\paddleocr\测试集")
OUTPUT = Path(r"E:\AI\paddleocr\tmp\ocr-model-comparison")
ENDPOINTS = {
    "medium": "http://127.0.0.1:8081/ocr",
    "small": "http://127.0.0.1:8083/ocr",
}


def request_model(url, encoded, file_type):
    payload = json.dumps({
        "file": encoded,
        "fileType": file_type,
        "visualize": False,
        "useDocOrientationClassify": True,
    }).encode("utf-8")
    request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=180) as response:
        result = json.loads(response.read().decode("utf-8"))
    elapsed = time.perf_counter() - started
    pages = (result.get("result") or {}).get("ocrResults") or []
    fields, entries = extract_page(pages[0]) if pages else ({name: "" for name in FIELD_NAMES}, [])
    texts = [entry["text"] for entry in entries]
    scores = [entry["score"] for entry in entries if entry["score"] is not None]
    return {
        "seconds": elapsed,
        "fields": fields,
        "texts": texts,
        "avg_confidence": sum(scores) / len(scores) if scores else 0,
        "response": result,
    }


def normalize(value):
    return re.sub(r"[\s：:（）()¥￥,]", "", str(value or "")).lower()


def main():
    raw = OUTPUT / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    files = sorted(path for path in ROOT.iterdir() if path.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"})
    rows = []
    for index, path in enumerate(files, 1):
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        results = {}
        error = ""
        try:
            for model, endpoint in ENDPOINTS.items():
                results[model] = request_model(endpoint, encoded, 0 if path.suffix.lower() == ".pdf" else 1)
                (raw / f"{path.stem}-{model}.json").write_text(
                    json.dumps(results[model]["response"], ensure_ascii=False), encoding="utf-8"
                )
        except Exception as exc:
            error = str(exc)
        row = {"file": path.name, "error": error}
        if not error:
            medium, small = results["medium"], results["small"]
            mismatches = [name for name in FIELD_NAMES if normalize(medium["fields"].get(name)) != normalize(small["fields"].get(name))]
            medium_text = "\n".join(normalize(text) for text in medium["texts"])
            small_text = "\n".join(normalize(text) for text in small["texts"])
            row.update({
                "medium_seconds": round(medium["seconds"], 3),
                "small_seconds": round(small["seconds"], 3),
                "medium_confidence": round(medium["avg_confidence"], 4),
                "small_confidence": round(small["avg_confidence"], 4),
                "medium_lines": len(medium["texts"]),
                "small_lines": len(small["texts"]),
                "text_exact": medium["texts"] == small["texts"],
                "normalized_text_similarity": round(SequenceMatcher(None, medium_text, small_text).ratio(), 5),
                "core_fields_equal": not mismatches,
                "field_mismatches": ",".join(mismatches),
            })
            for name in FIELD_NAMES:
                row[f"medium_{name}"] = medium["fields"].get(name, "")
                row[f"small_{name}"] = small["fields"].get(name, "")
        rows.append(row)
        print(f"[{index:02d}/{len(files)}] {path.name}: fields={row.get('core_fields_equal')} similarity={row.get('normalized_text_similarity', 0):.2%}", flush=True)

    columns = [
        "file", "error", "medium_seconds", "small_seconds", "medium_confidence", "small_confidence",
        "medium_lines", "small_lines", "text_exact", "normalized_text_similarity", "core_fields_equal", "field_mismatches",
        *[f"{model}_{name}" for model in ENDPOINTS for name in FIELD_NAMES],
    ]
    with (OUTPUT / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    good = [row for row in rows if not row["error"]]
    summary = {
        "files": len(rows),
        "successful_pairs": len(good),
        "core_fields_equal": sum(bool(row["core_fields_equal"]) for row in good),
        "text_exact": sum(bool(row["text_exact"]) for row in good),
        "average_text_similarity": round(sum(row["normalized_text_similarity"] for row in good) / len(good), 5),
        "medium_average_seconds": round(sum(row["medium_seconds"] for row in good) / len(good), 3),
        "small_average_seconds": round(sum(row["small_seconds"] for row in good) / len(good), 3),
        "medium_average_confidence": round(sum(row["medium_confidence"] for row in good) / len(good), 4),
        "small_average_confidence": round(sum(row["small_confidence"] for row in good) / len(good), 4),
        "field_mismatch_counts": {name: sum(name in row["field_mismatches"].split(",") for row in good) for name in FIELD_NAMES},
        "largest_differences": [
            {"file": row["file"], "similarity": row["normalized_text_similarity"], "field_mismatches": row["field_mismatches"]}
            for row in sorted(good, key=lambda item: (item["core_fields_equal"], item["normalized_text_similarity"]))[:15]
        ],
    }
    (OUTPUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
