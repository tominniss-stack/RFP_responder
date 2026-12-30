"""Reads one uploaded PDF or Word file for app.services.ingestion, in a process of its own.

The file arrives on standard input. Its text, or the reason it couldn't be read, leaves as
JSON on standard output. The limits are set before the file is read, so a file built to
unpack into gigabytes ends this process and nothing else.

Usage: python -I document_reader.py <pdf|docx> <memory MB> <seconds>
"""

import json
import sys
from pathlib import Path


def _limit(memory_mb: int, seconds: int) -> None:
    try:
        import resource
    except ImportError:  # no such limits on this system: the app's own time limit still applies
        return
    for name, value in (("RLIMIT_AS", memory_mb * 1024 * 1024), ("RLIMIT_CPU", seconds)):
        try:
            resource.setrlimit(getattr(resource, name), (value, value))
        except (AttributeError, ValueError, OSError):
            pass  # macOS can't cap memory this way; the time limit still applies
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")  # if memory runs short anyway, this process goes first, not the app
    except OSError:
        pass


def _reached_cap(memory_mb: int) -> bool:
    """True when reading came near the memory cap. The PDF library quietly skips parts that
    fail, out of memory included, so the text alone can't tell us."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmPeak:"):
                    return int(line.split()[1]) >= memory_mb * 1024 * 0.9
    except (OSError, ValueError):
        pass
    return False


def main() -> None:
    kind, memory_mb, seconds = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    _limit(memory_mb, seconds)
    data = sys.stdin.buffer.read()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from app.services.ingestion import TOO_COMPLEX, extract_from_docx, extract_from_pdf

    read = extract_from_pdf if kind == "pdf" else extract_from_docx
    try:
        reply = {"text": read(data)}
    except MemoryError:
        reply = {"error": TOO_COMPLEX}
    except ValueError as exc:
        reply = {"error": str(exc)}
    if _reached_cap(memory_mb):  # what came back may be missing parts, or a wrong reason
        reply = {"error": TOO_COMPLEX}
    sys.stdout.write(json.dumps(reply))


if __name__ == "__main__":
    main()
