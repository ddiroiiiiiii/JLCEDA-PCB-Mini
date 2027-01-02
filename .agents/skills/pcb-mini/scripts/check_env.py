"""Preflight environment check for the pcb-mini workspace skill."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def find_repo_root(start: Path) -> Path:
    for parent in [start, *start.parents]:
        if (parent / "pcb_mini.py").is_file() and (parent / "src").is_dir():
            return parent
    raise FileNotFoundError("未找到包含 pcb_mini.py 的 PCB-Mini 仓库根目录")


def find_venv_python(repo_root: Path) -> Path | None:
    candidates = [
        repo_root / ".venv" / "Scripts" / "python.exe",
        repo_root / ".venv" / "bin" / "python",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def find_eda_executable() -> str | None:
    env_eda = os.environ.get("LCEDA_PRO_EXE") or os.environ.get("JLCEDA_PRO_EXE")
    if env_eda and Path(env_eda).is_file():
        return env_eda
    on_path = shutil.which("lceda-pro") or shutil.which("lceda-pro.exe")
    if on_path:
        return on_path
    common = [
        Path(r"D:\嘉立创\lceda-pro\lceda-pro.exe"),
        Path(r"C:\Program Files\JLCEDA-Pro\lceda-pro.exe"),
        Path(r"C:\Program Files (x86)\JLCEDA-Pro\lceda-pro.exe"),
        Path("/opt/lceda-pro/lceda-pro"),
    ]
    for path in common:
        if path.is_file():
            return str(path)
    return None


def check_shapely(python_exe: Path) -> bool:
    if python_exe.resolve() == Path(sys.executable).resolve():
        return importlib.util.find_spec("shapely") is not None
    proc = subprocess.run(
        [str(python_exe), "-c", "import shapely; print(shapely.__version__)"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return proc.returncode == 0


def main() -> int:
    repo_root = find_repo_root(Path(__file__).resolve())
    venv_py = find_venv_python(repo_root)
    active_py = venv_py or Path(sys.executable)
    shapely_ok = check_shapely(active_py)
    eda_exe = find_eda_executable()

    report = {
        "repoRoot": str(repo_root),
        "cliEntry": str(repo_root / "pcb_mini.py"),
        "python": str(active_py),
        "usingRepoVenv": venv_py is not None,
        "shapelyReady": shapely_ok,
        "edaExecutable": eda_exe,
        "offlineReady": shapely_ok,
        "liveEdaReady": bool(shapely_ok and eda_exe),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if shapely_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
