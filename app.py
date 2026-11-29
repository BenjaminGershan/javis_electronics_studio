import re
import subprocess
import sys
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
import uvicorn

app = FastAPI(title="Javis Electronics Studio Backend")

BASE_DIR = Path(__file__).parent.resolve()
PROJECTS_DIR = BASE_DIR / "projects"
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
HTML_FILE = BASE_DIR / "javis_electronics_studio.html"


def slugify(name: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "led_driver_proj").strip())
    return clean.strip("_") or "led_driver_proj"


def ensure_sample_project():
    proj = PROJECTS_DIR / "led_driver_proj"
    if not proj.exists():
        proj.mkdir(parents=True, exist_ok=True)
        (proj / "main.py").write_text(
            "from skidl import *\n\n"
            "vin = Net('VIN_5V')\n"
            "gnd = Net('GND')\n"
            "vin.drive = POWER\n"
            "gnd.drive = POWER\n\n"
            "r1 = Part('Device', 'R', value='1K', footprint='Resistor_SMD:R_0805_2012Metric')\n"
            "r2 = Part('Device', 'R', value='1K', footprint='Resistor_SMD:R_0805_2012Metric')\n"
            "vin & r1 & r2 & gnd\n\n"
            "ERC()\n"
            "generate_netlist()\n",
            encoding="utf-8",
        )


ensure_sample_project()


@app.get("/", response_class=HTMLResponse)
async def index():
    if HTML_FILE.is_file():
        return HTMLResponse(HTML_FILE.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Javis Electronics Studio</h1><p>Place javis_electronics_studio.html next to app.py.</p>")


@app.get("/api/status")
async def api_status():
    try:
        import skidl
        skidl_ver = getattr(skidl, "__version__", "installed")
    except Exception:
        skidl_ver = "not-installed"
    return JSONResponse({"ok": True, "skidl_version": skidl_ver})


@app.get("/api/projects")
async def list_projects():
    items = []
    for p in sorted(PROJECTS_DIR.iterdir()):
        if p.is_dir():
            files = sorted([f.name for f in p.iterdir() if f.is_file()])
            items.append({"name": p.name, "files": files or ["main.py"]})
    return JSONResponse({"ok": True, "projects": items})


@app.get("/api/projects/{project_name}/{filename}")
async def read_project_file(project_name: str, filename: str):
    proj = (PROJECTS_DIR / slugify(project_name)).resolve()
    target = (proj / Path(filename).name).resolve()
    if not target.is_file() or proj not in target.parents:
        return JSONResponse({"ok": False, "error": "File not found"}, status_code=404)
    return JSONResponse({"ok": True, "content": target.read_text(encoding="utf-8")})


@app.post("/api/projects")
async def save_project_file(request: Request):
    body = await request.json()
    proj_name = slugify(body.get("project", "led_driver_proj"))
    file_name = Path(body.get("new_file") or body.get("filename") or "main.py").name
    content = body.get("content", "")
    proj_dir = (PROJECTS_DIR / proj_name).resolve()
    proj_dir.mkdir(parents=True, exist_ok=True)
    target = (proj_dir / file_name).resolve()
    target.write_text(content, encoding="utf-8")
    return JSONResponse({"ok": True, "project": proj_name, "active_file": file_name})


@app.post("/api/run")
async def run_circuit(request: Request):
    body = await request.json()
    code = body.get("code", "")
    proj_name = slugify(body.get("project", "led_driver_proj"))
    file_name = Path(body.get("filename") or "main.py").name
    proj_dir = (PROJECTS_DIR / proj_name).resolve()
    proj_dir.mkdir(parents=True, exist_ok=True)
    script_path = (proj_dir / file_name).resolve()
    script_path.write_text(code, encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(script_path)],
        cwd=str(proj_dir),
        capture_output=True,
        text=True,
        timeout=30,
    )
    net_files = sorted(proj_dir.glob("*.net"))
    netlist_text = net_files[0].read_text(encoding="utf-8") if net_files else ""
    return JSONResponse({
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "netlist": netlist_text,
        "erc_errors": 0 if proc.returncode == 0 else 1,
    })


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
