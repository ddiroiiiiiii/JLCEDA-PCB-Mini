"""Local zero-dependency HTTP server for the PCB Mini interactive Shrink Studio."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import threading
import webbrowser
from zipfile import BadZipFile

from src.project.advisor import analyze_board, discover_projects, evaluate_plan, execute_plan


ROOT = Path(__file__).resolve().parents[2]
HTML_PATH = Path(__file__).resolve().with_name("ui_app.html")
DEFAULT_EDA_CANDIDATES = (
    r"D:\嘉立创\lceda-pro\lceda-pro.exe",
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
    "lceda-pro",
)


def _detect_eda(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    for candidate in DEFAULT_EDA_CANDIDATES:
        p = Path(candidate)
        if p.is_file():
            return str(p)
        found = shutil.which(candidate)
        if found:
            return found
    return ""


def _resolve_source(raw: str, workspace: Path) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("请先选择或输入源工程路径（.epro2 / .eprj3 / .epru）")
    p = Path(raw.strip())
    if not p.is_absolute():
        p = (workspace / p).resolve()
    else:
        p = p.resolve()
    if not p.exists():
        raise ValueError(f"找不到源工程：{raw}")
    return p


def _resolve_out_dir(raw: str, workspace: Path) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("请指定新的输出目录（不能覆盖已有目录）")
    p = Path(raw.strip())
    return p.resolve() if p.is_absolute() else (workspace / p).resolve()


def make_handler(workspace: Path, default_eda: str = ""):
    workspace = Path(workspace).resolve()

    class StudioHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send_bytes(self, status: int, content_type: str, body: bytes):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: dict):
            data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", data)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > 4 * 1024 * 1024:
                raise ValueError("请求体过大")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("请求体必须为 JSON 对象")
            return data

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            try:
                if path in ("/", "/index.html"):
                    html = HTML_PATH.read_bytes()
                    self._send_bytes(200, "text/html; charset=utf-8", html)
                elif path == "/api/health":
                    self._send_json(200, {
                        "ok": True,
                        "workspace": str(workspace),
                        "defaultEda": default_eda,
                    })
                elif path == "/api/projects":
                    projects = discover_projects(workspace)
                    self._send_json(200, {
                        "ok": True,
                        "workspace": str(workspace),
                        "defaultEda": default_eda,
                        "projects": projects,
                    })
                else:
                    self._send_json(404, {"ok": False, "error": f"未知接口: {path}"})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                body = self._read_json()
                if path == "/api/analyze":
                    source = _resolve_source(body.get("source", ""), workspace)
                    result = analyze_board(source, board=body.get("board") or None)
                    self._send_json(200, {"ok": True, "data": result})
                elif path == "/api/evaluate":
                    source = _resolve_source(body.get("source", ""), workspace)
                    result = evaluate_plan(source, body)
                    self._send_json(200, {"ok": True, "data": result})
                elif path == "/api/execute":
                    source = _resolve_source(body.get("source", ""), workspace)
                    req = dict(body)
                    req["outDir"] = str(_resolve_out_dir(body.get("outDir", ""), workspace))
                    if req.get("runEda") and not req.get("eda"):
                        req["eda"] = default_eda or None
                    result = execute_plan(source, req)
                    self._send_json(200, {"ok": bool(result.get("ok")), "data": result})
                else:
                    self._send_json(404, {"ok": False, "error": f"未知接口: {path}"})
            except (ValueError, KeyError, TypeError, FileExistsError, FileNotFoundError, OSError, BadZipFile) as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

    return StudioHandler


def create_server(host: str = "127.0.0.1", port: int = 8765,
                  workspace: Path | None = None, eda: str | None = None) -> ThreadingHTTPServer:
    root = Path(workspace).resolve() if workspace else ROOT
    handler = make_handler(root, _detect_eda(eda))
    return ThreadingHTTPServer((host, port), handler)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="pcb_mini.py ui",
        description="启动 PCB Mini 本地可视化缩板选型工作台（零外部前端依赖）",
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765，传 0 自动分配）")
    parser.add_argument("--root", type=Path, default=ROOT, help="扫描工程的根目录")
    parser.add_argument("--eda", help="可选嘉立创专业版可执行文件路径")
    parser.add_argument("--no-open", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args(argv)
    server = create_server(args.host, args.port, args.root, args.eda)
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}/"
    print(f"PCB Mini 缩板选型工作台已启动：{url}", flush=True)
    print(f"工作目录：{Path(args.root).resolve()}  |  按 Ctrl+C 停止服务", flush=True)
    if not args.no_open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        server.server_close()
    return 0
