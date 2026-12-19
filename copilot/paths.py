import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RESULTS = ROOT / "results"
# Mutable runtime state (active version, review queue, logs). Override for tests/sweeps.
STATE = Path(os.environ.get("FRAUD_STATE_DIR", ROOT / "state"))
