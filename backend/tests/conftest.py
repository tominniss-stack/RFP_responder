"""Isolate test upload artifacts from backend/data/uploads automatically."""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

if not os.environ.get("UPLOAD_DIR"):
    _tmp_uploads = tempfile.mkdtemp(prefix="rfp_test_uploads_")
    os.environ["UPLOAD_DIR"] = _tmp_uploads
    atexit.register(shutil.rmtree, _tmp_uploads, True)
    try:
        import app.services.ingestion as _ing
        _ing.UPLOAD_DIR = Path(_tmp_uploads)
    except Exception:
        pass
