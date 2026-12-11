import os
from pathlib import Path
os.environ["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
