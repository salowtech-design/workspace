import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_slides_pdf_rows_pass_in_node():
    assert shutil.which("node"), "node is required to run the slides pdf rows"
    r = subprocess.run(  # noqa: S603 - fixed argv, repo-owned script
        [shutil.which("node"), str(ROOT / "tests/js/slides_pdf.js")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "17/17 slides pdf rows passed" in r.stdout


def test_slides_find_rows_pass_in_node():
    assert shutil.which("node"), "node is required to run the slides find rows"
    r = subprocess.run(  # noqa: S603 - fixed argv, repo-owned script
        [shutil.which("node"), str(ROOT / "tests/js/slides_find.js")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "36/36 slides find rows passed" in r.stdout


def test_slides_versions_rows_pass_in_node():
    assert shutil.which("node"), "node is required to run the slides versions rows"
    r = subprocess.run(  # noqa: S603 - fixed argv, repo-owned script
        [shutil.which("node"), str(ROOT / "tests/js/slides_versions.js")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "22 rows, 0 failed" in r.stdout


def test_slides_paste_rows_pass_in_node():
    assert shutil.which("node"), "node is required to run the slides paste rows"
    r = subprocess.run(  # noqa: S603 - fixed argv, repo-owned script
        [shutil.which("node"), str(ROOT / "tests/js/slides_paste.js")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "19/19 slides paste rows passed" in r.stdout


def test_slides_align_rows_pass_in_node():
    assert shutil.which("node"), "node is required to run the slides align rows"
    r = subprocess.run(  # noqa: S603 - fixed argv, repo-owned script
        [shutil.which("node"), str(ROOT / "tests/js/slides_align.js")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "17/17 slides align rows passed" in r.stdout


def test_slides_stack_rows_pass_in_node():
    assert shutil.which("node"), "node is required to run the slides stack rows"
    r = subprocess.run(  # noqa: S603 - fixed argv, repo-owned script
        [shutil.which("node"), str(ROOT / "tests/js/slides_stack.js")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "13/13 slides stack rows passed" in r.stdout


def test_slides_table_rows_pass_in_node():
    assert shutil.which("node"), "node is required to run the slides table rows"
    r = subprocess.run(  # noqa: S603
        [shutil.which("node"), str(ROOT / "tests/js/slides_table.js")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "49/49 slides table rows passed" in r.stdout


def test_slides_chart_rows_pass_in_node():
    assert shutil.which("node"), "node is required to run the slides chart rows"
    r = subprocess.run(  # noqa: S603
        [shutil.which("node"), str(ROOT / "tests/js/slides_chart.js")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "72/72 slides chart rows passed" in r.stdout
