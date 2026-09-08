"""TranscriptionVerify: Typed-first Devanagari manuscript verification system.

Human-in-the-loop desktop application to verify typed transcriptions against
manuscript scans with visual ink alignment and fast Accept / Hard-ink / Fix workflow.
"""

__version__ = "0.2.0"
__author__ = "Sahaj S."

from transcription_verify.app_paths import project_root, writable_root, bundle_root
from transcription_verify.core.engine import run_verify

__all__ = [
    "__version__",
    "project_root",
    "writable_root",
    "bundle_root",
    "run_verify",
]
