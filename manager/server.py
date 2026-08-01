import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlparse

DOCKER_SOCKET = "/var/run/docker.sock"
API_VERSION = "v1.52"
CONTROL_TOKEN = os.environ["CONTROL_TOKEN"]
MODELS = {
    "ocr": {"label": "PP-OCRv6 medium", "start": ["pp-ocr-api"], "stop": ["pp-ocr-api"]},
    "ocr_small": {"label": "PP-OCRv6 small", "start": ["pp-ocr-small-api"], "stop": ["pp-ocr-small-api"]},
    "ocr_small_cpu": {"label": "PP-OCRv6 small CPU", "start": ["pp-ocr-small-cpu-api"], "stop": ["pp-ocr-small-cpu-api"]},
}
MODEL_LOCK = threading.Lock()
MODEL_TASKS = {}
MODEL_ERRORS = {}
TASK_LOCK = threading.Lock()


def dechunk(body):
    output = bytearray()
    while body:
        line, _, body = body.partition(b"\r\n")
        size = int(line.split(b";", 1)[0], 16)
        if size == 0:
            break
        output.extend(body[:size])
        body = body[size + 2 :]
    return bytes(output)


def docker_request(method, path):
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(40)
    try:
        client.connect(DOCKER_SOCKET)
        request = (
            f"{method} /{API_VERSION}{path} HTTP/1.1\r\n"
            "Host: docker\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
        )
        client.sendall(request.encode("ascii"))
        chunks = []
        while True:
            chunk = client.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        client.close()
    head, _, body = b"".join(chunks).partition(b"\r\n\r\n")
    status_line = head.split(b"\r\n", 1)[0].decode("ascii", "replace")
    status = int(status_line.split()[1])
    headers = {}
    for line in head.split(b"\r\n")[1:]:
        key, _, value = line.partition(b":")
        headers[key.decode().lower()] = value.decode().strip()
    if headers.get("transfer-encoding") == "chunked":
        body = dechunk(body)
    if status >= 400:
        raise RuntimeError(body.decode("utf-8", "replace") or status_line)
    return status, body


def inspect_container(name):
    try:
        _, body = docker_request("GET", f"/containers/{quote(name, safe='')}/json")
        state = json.loads(body).get("State", {})
        return {
            "name": name,
            "running": bool(state.get("Running")),
            "status": state.get("Status", "unknown"),
            "health": (state.get("Health") or {}).get("Status"),
        }
    except Exception as exc:
        return {"name": name, "running": False, "status": "missing", "health": None, "error": str(exc)}


def model_status(key):
    config = MODELS[key]
    containers = [inspect_container(name) for name in config["start"]]
    running = all(item["running"] for item in containers)
    ready = running and all(item["health"] in (None, "healthy") for item in containers)
    with TASK_LOCK:
        task_loading = bool(MODEL_TASKS.get(key))
        task_error = MODEL_ERRORS.get(key)
    return {
        "key": key,
        "label": config["label"],
        "running": running,
        "ready": ready,
        "loading": task_loading or (running and not ready),
        "error": task_error,
        "containers": containers,
    }


def wait_ready(name, timeout=420):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = inspect_container(name)
        if not state["running"]:
            raise RuntimeError(f"{name} stopped while loading")
        if state["health"] in (None, "healthy"):
            return
        if state["health"] == "unhealthy":
            raise RuntimeError(f"{name} is unhealthy")
        time.sleep(2)
    raise TimeoutError(f"Timed out waiting for {name}")


def load_model(key):
    with MODEL_LOCK:
        for name in MODELS[key]["start"]:
            if not inspect_container(name)["running"]:
                docker_request("POST", f"/containers/{quote(name, safe='')}/start")
            wait_ready(name)
    return model_status(key)


def load_model_task(key):
    try:
        load_model(key)
    except Exception as exc:
        with TASK_LOCK:
            MODEL_ERRORS[key] = str(exc)
    finally:
        with TASK_LOCK:
            MODEL_TASKS.pop(key, None)


def start_load_model(key):
    with TASK_LOCK:
        already_loading = key in MODEL_TASKS
        if not already_loading:
            MODEL_ERRORS.pop(key, None)
            task = threading.Thread(target=load_model_task, args=(key,), daemon=True)
            MODEL_TASKS[key] = True
            task.start()
    return model_status(key)


def unload_model(key):
    with MODEL_LOCK:
        for name in MODELS[key]["stop"]:
            if inspect_container(name)["running"]:
                docker_request("POST", f"/containers/{quote(name, safe='')}/stop?t=30")
    return model_status(key)


class Handler(BaseHTTPRequestHandler):
    server_version = "PaddleOCRModelManager/1.0"

    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            return self.send_json(200, {"status": "healthy"})
        if path == "/models":
            return self.send_json(200, {"models": {key: model_status(key) for key in MODELS}})
        return self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        if self.headers.get("X-Control-Token") != CONTROL_TOKEN:
            return self.send_json(401, {"error": "管理密码错误"})
        parts = [part for part in urlparse(self.path).path.split("/") if part]
        if len(parts) != 3 or parts[0] != "models" or parts[1] not in MODELS or parts[2] not in ("load", "unload"):
            return self.send_json(404, {"error": "Unknown model action"})
        key, action = parts[1], parts[2]
        try:
            if action == "load":
                return self.send_json(202, start_load_model(key))
            return self.send_json(200, unload_model(key))
        except Exception as exc:
            return self.send_json(500, {"error": str(exc), "model": model_status(key)})

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} - {fmt % args}", flush=True)


ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
