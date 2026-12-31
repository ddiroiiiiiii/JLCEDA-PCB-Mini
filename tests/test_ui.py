"""Tests for the local PCB Mini Shrink Studio HTTP server."""
import json
from pathlib import Path
import shutil
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

from src.views.ui_server import create_server
from tests.test_advisor import synthetic


def _scratch(case):
    base = Path(__file__).resolve().parents[1] / "temp" / f"test_ui_{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True, exist_ok=True)
    case.addCleanup(lambda: shutil.rmtree(base, ignore_errors=True))
    return base


class UiServerTest(unittest.TestCase):
    def setUp(self):
        self.root = _scratch(self)
        self.proj = synthetic(self.root / "hardware" / "sample_board")
        self.server = create_server("127.0.0.1", 0, workspace=self.root, eda="")
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()

    def _get(self, path):
        with urlopen(f"http://127.0.0.1:{self.port}{path}") as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()

    def _post(self, path, payload):
        req = Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(req) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_index_and_health_and_projects(self):
        status, ctype, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn("PCB Mini · 缩板选型工作台", body.decode("utf-8"))

        status, _, raw = self._get("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw.decode("utf-8"))["ok"])

        status, _, raw = self._get("/api/projects")
        self.assertEqual(status, 200)
        data = json.loads(raw.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertTrue(any(p["name"] == "sample" for p in data["projects"]))

    def test_analyze_evaluate_and_execute_flow(self):
        status, res = self._post("/api/analyze", {"source": str(self.proj)})
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["data"]["componentCount"], 4)

        status, ev = self._post("/api/evaluate", {
            "source": str(self.proj),
            "targetSize": [20, 18],
            "infer": False,
            "routeMode": "none",
            "sweepNearby": False,
        })
        self.assertEqual(status, 200)
        self.assertTrue(ev["ok"])
        self.assertIn("metrics", ev["data"])
        self.assertIn("<svg", ev["data"]["previewSvg"] or "")

        out_dir = self.root / "ui_out_1"
        status, ex = self._post("/api/execute", {
            "source": str(self.proj),
            "outDir": str(out_dir),
            "config": ev["data"]["config"],
            "runBuild": False,
        })
        self.assertEqual(status, 200)
        self.assertTrue(ex["ok"])
        self.assertTrue((out_dir / "summary.json").is_file())

        # Reject existing output dir
        status, err = self._post("/api/execute", {
            "source": str(self.proj),
            "outDir": str(out_dir),
            "config": ev["data"]["config"],
        })
        self.assertEqual(status, 400)
        self.assertFalse(err["ok"])

    def test_missing_source_returns_400(self):
        status, err = self._post("/api/analyze", {"source": "does_not_exist.epro2"})
        self.assertEqual(status, 400)
        self.assertFalse(err["ok"])


if __name__ == "__main__":
    unittest.main()
