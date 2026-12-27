"""Backend unit and integration tests."""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

# Ensure backend root is always on sys.path for both pytest and unittest runners
backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

# Point the app at a throwaway database and uploads folder, and drop provider keys, before any test
# imports it. A test that forgets its own setup then can't read real data or call a live AI provider.
_scratch = tempfile.mkdtemp(prefix="rfp-tests-")
atexit.register(shutil.rmtree, _scratch, ignore_errors=True)
os.environ["DATABASE_PATH"] = str(Path(_scratch) / "test.db")
os.environ["UPLOAD_DIR"] = str(Path(_scratch) / "uploads")
for _name in (
    "CLAUDE_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY",
    "LOCAL_API_KEY", "LOCAL_BASE_URL", "HUBSPOT_API_KEY",
):
    os.environ.pop(_name, None)

from app.database import init_db  # noqa: E402

init_db()
