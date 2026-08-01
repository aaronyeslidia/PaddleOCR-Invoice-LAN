import base64
import csv
import json
from difflib import SequenceMatcher
from pathlib import Path

from batch_invoice_ocr import FIELD_NAMES
from compare_ocr_models import normalize, request_model


ROOT = Path(r"E:\AI\paddleocr\测试集")
OUTPUT = Path(r"E:\AI\paddleocr\tmp\small-cpu-gpu-comparison")
MODELS = {
    "gpu": "http://127.0.0.1:8083/ocr",
    "cpu": "http://127.0.0.1:8084/ocr",
}


def main():
    raw_dir = OUTPUT / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(path for path in ROOT.iterdir() if path.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"})
    rows = []
    for index, path in enumerate(files, 1):
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        results, error = {}, ""
        try:
            for model, endpoint in MODELS.items():
                results[model] = request_model(endpoint, encoded, 0 if path.suffix.lower() == ".pdf" else 1)
                (raw_dir / f"{path.stem}-{model}.json").write_text(
                    json.dumps(results[model]["response"], ensure_ascii=False), encoding="utf-8"
                )
        except Exception as exc:
            error = str(exc)
        row = {"file": path.name, "error": error}
        if not error:
            gpu, cpu = results["gpu"], results["cpu"]
            mismatches = [name for name in FIELD_NAMES if normalize(gpu["fields"].get(name)) != normalize(cpu["fields"].get(name))]
            gpu_text = "\n".join(normalize(text) for text in gpu["texts"])
            cpu_text = "\n".join(normalize(text) for text in cpu["texts"])
            row.update({
                "gpu_seconds": round(gpu["seconds"], 3),
                "cpu_seconds": round(cpu["seconds"], 3),
                "gpu_confidence": round(gpu["avg_confidence"], 4),
                "cpu_confidence": round(cpu["avg_confidence"], 4),
                "gpu_lines": len(gpu["texts"]),
                "cpu_lines": len(cpu["texts"]),
                "normalized_text_similarity": round(SequenceMatcher(None, gpu_text, cpu_text).ratio(), 5),
                "fields_equal": not mismatches,
                "field_mismatches": ",".join(mismatches),
            })
            for name in FIELD_NAMES:
                row[f"gpu_{name}"] = gpu["fields"].get(name, "")
                row[f"cpu_{name}"] = cpu["fields"].get(name, "")
        rows.append(row)
        print(f"[{index:02d}/{len(files)}] {path.name}: fields={row.get('fields_equal')} similarity={row.get('normalized_text_similarity', 0):.2%} gpu={row.get('gpu_seconds', 0):.2f}s cpu={row.get('cpu_seconds', 0):.2f}s", flush=True)

    columns = [
        "file", "error", "gpu_seconds", "cpu_seconds", "gpu_confidence", "cpu_confidence",
        "gpu_lines", "cpu_lines", "normalized_text_similarity", "fields_equal", "field_mismatches",
        *[f"{model}_{name}" for model in MODELS for name in FIELD_NAMES],
    ]
    with (OUTPUT / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    good = [row for row in rows if not row["error"]]
    ordered = sorted(good, key=lambda item: (item["fields_equal"], item["normalized_text_similarity"]))
    summary = {
        "files": len(rows),
        "successful_pairs": len(good),
        "fields_equal": sum(bool(row["fields_equal"]) for row in good),
        "average_text_similarity": round(sum(row["normalized_text_similarity"] for row in good) / len(good), 5),
        "gpu_average_seconds": round(sum(row["gpu_seconds"] for row in good) / len(good), 3),
        "cpu_average_seconds": round(sum(row["cpu_seconds"] for row in good) / len(good), 3),
        "gpu_median_seconds": sorted(row["gpu_seconds"] for row in good)[len(good) // 2],
        "cpu_median_seconds": sorted(row["cpu_seconds"] for row in good)[len(good) // 2],
        "gpu_average_confidence": round(sum(row["gpu_confidence"] for row in good) / len(good), 4),
        "cpu_average_confidence": round(sum(row["cpu_confidence"] for row in good) / len(good), 4),
        "field_mismatch_counts": {name: sum(name in row["field_mismatches"].split(",") for row in good) for name in FIELD_NAMES},
        "largest_differences": [
            {"file": row["file"], "similarity": row["normalized_text_similarity"], "field_mismatches": row["field_mismatches"]}
            for row in ordered[:15]
        ],
    }
    (OUTPUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
