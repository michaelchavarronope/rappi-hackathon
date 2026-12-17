"""Ejecuta transform y, si DATABASE_URL es real, load.  Uso: python etl/run_all.py"""
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
for script in ("transform.py", "load.py"):
    r = subprocess.run([sys.executable, str(here / script)])
    if r.returncode:
        sys.exit(r.returncode)
