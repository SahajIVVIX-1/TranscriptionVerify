"""Core processing and verification algorithms for manuscript alignment."""

from transcription_verify.core import img_ops, visual_match
from transcription_verify.core.engine import (
    apply_session_to_verify_files,
    build_regions,
    flag_suspects,
    get_image_base_name,
    materialize_region_assets,
    render_isolated_region,
    render_isolated_region_image,
    run_verify,
    save_corrections_payload,
    write_verify_js,
)

__all__ = [
    "img_ops",
    "visual_match",
    "apply_session_to_verify_files",
    "build_regions",
    "flag_suspects",
    "get_image_base_name",
    "materialize_region_assets",
    "render_isolated_region",
    "render_isolated_region_image",
    "run_verify",
    "save_corrections_payload",
    "write_verify_js",
]
