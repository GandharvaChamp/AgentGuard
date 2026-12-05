import subprocess
import sys
from pathlib import Path

BACKEND_DIR = str(Path(__file__).resolve().parent.parent / "backend")


def test_app_mounts_assurance_router_when_present(tmp_path):
    pkg = tmp_path / "assurance"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "api.py").write_text(
        "from fastapi import APIRouter\n"
        "router = APIRouter()\n"
        "@router.get('/assurance/runs')\n"
        "def list_runs(): return {'items': []}\n"
    )
    code = (
        f"import sys; sys.path.insert(0, {str(tmp_path)!r}); sys.path.insert(0, {BACKEND_DIR!r}); "
        "from main import app; assert '/assurance/runs' in app.openapi()['paths']"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_app_surfaces_real_import_error_in_assurance_api(tmp_path):
    pkg = tmp_path / "assurance"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "api.py").write_text("import nonexistent_assurance_dep_xyz\n")
    code = (
        f"import sys; sys.path.insert(0, {str(tmp_path)!r}); sys.path.insert(0, {BACKEND_DIR!r}); "
        "import main"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode != 0
    assert "nonexistent_assurance_dep_xyz" in res.stderr
