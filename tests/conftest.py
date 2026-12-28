"""Isolate test upload artifacts from backend/data/uploads automatically."""

import atexit
import os
import shutil
import tempfile

if not os.environ.get("UPLOAD_DIR"):
    _tmp_uploads = tempfile.mkdtemp(prefix="rfp_root_test_uploads_")
    os.environ["UPLOAD_DIR"] = _tmp_uploads
    atexit.register(shutil.rmtree, _tmp_uploads, True)
