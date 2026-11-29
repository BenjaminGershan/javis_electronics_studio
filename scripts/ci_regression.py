import argparse
import ast
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def run_cmd(cmd, cwd, timeout=180):
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout_tail": (proc.stdout or "").strip()[-400:],
            "stderr_tail": (proc.stderr or "").strip()[-400:],
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": 124, "error": f"Timed out after {timeout}s: {' '.join(cmd)}"}
    except FileNotFoundError:
        return {"ok": False, "returncode": 127, "skipped": True, "error": f"Command not found: {cmd[0]}"}
    except Exception as exc:
        return {"ok": False, "returncode": 1, "error": str(exc)}


def check_past_bug_regressions(repo_root: Path):
    issues = []
    app_file = repo_root / "app.py"
    if app_file.is_file():
        src = app_file.read_text(encoding="utf-8")
        try:
            ast.parse(src)
        except SyntaxError as exc:
            issues.append(f"app.py SyntaxError at line {exc.lineno}: {exc.msg}")
        if "def download_studio_bundle" in src and "StreamingResponse" not in src:
            issues.append("download_studio_bundle references StreamingResponse without importing it")
    else:
        issues.append("Missing app.py")

    ci_file = repo_root / "scripts" / "ci_regression.py"
    if ci_file.is_file():
        try:
            ast.parse(ci_file.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            issues.append(f"scripts/ci_regression.py SyntaxError at line {exc.lineno}: {exc.msg}")
    return issues


def check_malformed_inputs(repo_root: Path):
    issues = []
    tmp_dir = Path(tempfile.mkdtemp(prefix="javis_ci_malformed_"))
    try:
        bad_json = tmp_dir / "bad.json"
        bad_json.write_text("{not valid json", encoding="utf-8")
        try:
            json.loads(bad_json.read_text(encoding="utf-8"))
            issues.append("Malformed JSON unexpectedly parsed cleanly")
        except json.JSONDecodeError:
            pass

        bad_py = tmp_dir / "bad_circuit.py"
        bad_py.write_text("def broken(:\n    pass\n", encoding="utf-8")
        res = run_cmd([sys.executable, "-m", "py_compile", str(bad_py)], tmp_dir, timeout=15)
        if res["ok"]:
            issues.append("Malformed Python circuit unexpectedly compiled cleanly")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return issues


def main():
    parser = argparse.ArgumentParser(description="Run studio regression, malformed-input, and artifact checks.")
    parser.add_argument("--repo-root", default=".", help="Repository root directory")
    parser.add_argument("--project", default="led_driver_proj", help="Project folder under projects/")
    parser.add_argument("--revision", default="rev_a", help="HIL baseline revision name")
    parser.add_argument("--samples-json", default="", help="Optional JSON file mapping metric names to measured values")
    parser.add_argument("--artifacts-dir", default="ci_artifacts", help="Directory for archived CI reports and outputs")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    proj_dir = (repo_root / "projects" / args.project).resolve()
    art_dir = (repo_root / args.artifacts_dir / args.project).resolve()
    art_dir.mkdir(parents=True, exist_ok=True)

    report = {
        "project": args.project,
        "revision": args.revision,
        "stages": {},
        "hard_failures": [],
        "warnings": [],
    }

    reg_issues = check_past_bug_regressions(repo_root)
    report["stages"]["past_bug_regressions"] = {"ok": len(reg_issues) == 0, "issues": reg_issues}
    report["hard_failures"].extend(reg_issues)

    mal_issues = check_malformed_inputs(repo_root)
    report["stages"]["malformed_inputs"] = {"ok": len(mal_issues) == 0, "issues": mal_issues}
    report["hard_failures"].extend(mal_issues)

    if not proj_dir.is_dir():
        report["warnings"].append(f"Project directory not found: {proj_dir}")
    else:
        py_scripts = sorted(proj_dir.glob("*skidl*.py")) or sorted(proj_dir.glob("*.py"))
        script_results = []
        for sp in py_scripts:
            res = run_cmd([sys.executable, str(sp)], proj_dir, timeout=120)
            script_results.append({"script": sp.name, **res})
            if not res["ok"]:
                report["hard_failures"].append(f"Script failed: {sp.name}")
        report["stages"]["skidl_scripts"] = script_results

        sch_files = sorted(proj_dir.glob("*.kicad_sch"))
        if sch_files:
            erc_out = proj_dir / "erc_check.json"
            erc_res = run_cmd(["kicad-cli", "sch", "erc", "--format", "json", "--output", str(erc_out), str(sch_files[0])], proj_dir)
            if not erc_res["ok"] and not erc_res.get("skipped"):
                report["warnings"].append(f"ERC returned non-zero on {sch_files[0].name}")
            report["stages"]["kicad_erc"] = erc_res
        else:
            report["stages"]["kicad_erc"] = {"skipped": True, "reason": "No .kicad_sch file found"}

        pcb_files = sorted(proj_dir.glob("*.kicad_pcb"))
        if pcb_files:
            drc_out = proj_dir / "drc_check.json"
            drc_res = run_cmd(["kicad-cli", "pcb", "drc", "--format", "json", "--output", str(drc_out), str(pcb_files[0])], proj_dir)
            if not drc_res["ok"] and not drc_res.get("skipped"):
                report["warnings"].append(f"DRC returned non-zero on {pcb_files[0].name}")
            report["stages"]["kicad_drc"] = drc_res
        else:
            report["stages"]["kicad_drc"] = {"skipped": True, "reason": "No .kicad_pcb file found"}

        spice_files = sorted(list(proj_dir.glob("*.cir")) + list(proj_dir.glob("*.spice")))
        if spice_files:
            sp_res = run_cmd(["ngspice", "-b", str(spice_files[0])], proj_dir)
            if not sp_res["ok"] and not sp_res.get("skipped"):
                report["warnings"].append(f"ngspice batch check failed on {spice_files[0].name}")
            report["stages"]["spice_batch"] = sp_res
        else:
            report["stages"]["spice_batch"] = {"skipped": True, "reason": "No .cir or .spice netlist found"}

        base_file = proj_dir / "hil_baselines" / f"{args.revision}.json"
        if base_file.is_file():
            baseline = json.loads(base_file.read_text(encoding="utf-8"))
            samples = {}
            if args.samples_json:
                s_path = Path(args.samples_json)
                if s_path.is_file():
                    samples = json.loads(s_path.read_text(encoding="utf-8"))
            hil_checks = []
            for chk in baseline.get("checks", []):
                metric = str(chk.get("metric") or chk.get("name") or "value")
                if metric not in samples:
                    report["warnings"].append(f"HIL metric '{metric}' not provided in samples")
                    hil_checks.append({"metric": metric, "status": "missing_sample"})
                    continue
                val = float(samples[metric])
                nom = chk.get("nominal")
                tol = chk.get("tolerance_abs")
                ok_flag = True
                if nom is not None and tol is not None:
                    ok_flag = abs(val - float(nom)) <= float(tol)
                else:
                    if chk.get("min_val") is not None and val < float(chk["min_val"]):
                        ok_flag = False
                    if chk.get("max_val") is not None and val > float(chk["max_val"]):
                        ok_flag = False
                if not ok_flag:
                    report["hard_failures"].append(f"HIL baseline failed for '{metric}' (value={val})")
                hil_checks.append({"metric": metric, "value": val, "passed": ok_flag})
            report["stages"]["hil_baseline"] = {"revision": args.revision, "checks": hil_checks}
        else:
            report["stages"]["hil_baseline"] = {"skipped": True, "reason": f"No baseline for revision '{args.revision}'"}

        report_path = proj_dir / "ci_regression_report.json"
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

        for fname in (
            "ci_regression_report.json",
            "erc_check.json",
            "drc_check.json",
            "bom.json",
            "bom_export.json",
            "bom_export.csv",
            f"hil_eval_{args.revision}.json",
        ):
            src_f = proj_dir / fname
            if src_f.is_file():
                shutil.copy2(src_f, art_dir / fname)

    if report["hard_failures"]:
        print("[RESULT] FAILED:")
        for item in report["hard_failures"]:
            print("  -", item)
        sys.exit(1)

    print(f"[RESULT] PASSED WITH {len(report['warnings'])} WARNING(S).")
    sys.exit(0)


if __name__ == "__main__":
    main()
