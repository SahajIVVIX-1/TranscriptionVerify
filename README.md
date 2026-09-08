# TranscriptionVerify

**A typed-first, human-in-the-loop manuscript verification desktop application for Devanagari manuscripts — offline, portable, and Windows-native.**

TranscriptionVerify aligns a typed Devanagari transcription against a high-resolution manuscript scan, detects ink boundaries, highlights low-agreement candidate regions ("suspects"), and provides a keyboard-driven review interface for rapid **Accept / Hard-Ink / Fix** workflows.

---

## Key Features

- **Typed-First Alignment**: Rather than guessing full OCR from noise, the system projects the known typed transcription onto detected manuscript baselines and scores ink agreement.
- **Human-in-the-Loop Review**: High-agreement characters pass automatically; ambiguous or low-confidence regions are queued for rapid human verification.
- **Fast Keyboard Workflow**:
  - `N` / `P` — Navigate Next / Previous suspect region
  - `A` — **Accept** typed text as correct
  - `O` — Mark as **Hard Ink** (archaic glyph, ink blot, ligature variation)
  - `F` — Apply **Fix** (edit typed transcription directly in the editor)
  - `U` — **Undo** previous decision
  - `Ctrl + S` — **Save corrections** payload to disk
- **Synchronized Visual Pan & Zoom**: Smooth graphics scene rendering showing original scan, red bounding tags, expected rendering, and side-by-side cropped glyph comparisons.
- **Offline & Portable**: Self-contained Windows `.exe` build with no cloud dependencies or mandatory external OCR servers.

---

## Project Structure

```text
TranscriptionVerify/
├── .gitignore                       # Git ignore specifications
├── README.md                        # Comprehensive system documentation
├── pyproject.toml                   # Standard Python packaging configuration
├── requirements.txt                 # Pinned dependencies
├── main.py                          # Primary Python entrypoint
├── kakko_desktop.py                 # Backward-compatibility launcher shim
├── verify_transcription.py          # Backward-compatibility CLI shim
├── visual_match.py                  # Backward-compatibility comparison shim
├── app_paths.py                     # Backward-compatibility path shim
├── img_ops.py                       # Backward-compatibility image ops shim
├── smoke_test.py                    # Pre-build validation test
├── TranscriptionVerify.spec         # PyInstaller specification for one-dir build
├── run_app.bat                      # Top-level one-click launcher (Windows)
├── run_app.sh                       # Top-level launcher (Linux / macOS)
├── BUILD_EXE.bat                    # One-click PyInstaller build script (Windows)
│
├── src/
│   └── transcription_verify/
│       ├── __init__.py              # Package init & version metadata
│       ├── __main__.py             # Enables `python -m transcription_verify`
│       ├── app_paths.py            # Unified path resolver (dev, src layout, frozen exe)
│       ├── ui/
│       │   ├── __init__.py
│       │   └── desktop_app.py      # PySide6 desktop GUI implementation
│       ├── core/
│       │   ├── __init__.py
│       │   ├── engine.py           # Verification, segmentation & alignment pipeline
│       │   ├── visual_match.py     # Inpainting, rendering & visual comparison
│       │   └── img_ops.py          # Lightweight filters & local maxima search
│       └── utils/
│           ├── __init__.py
│           └── font_loader.py      # Devanagari font discovery and caching
│
├── assets/
│   └── fonts/                      # Bundled TTF fonts (FreeSerif, Lohit, Samyak, nakula, sahadeva)
│
├── samples/                         # Sample datasets for instant evaluation
│   ├── sample_manuscript.jpg       # Sample Devanagari manuscript page
│   └── sample_transcription.txt    # Sample typed transcription text
│
├── tests/
│   ├── __init__.py
│   └── test_smoke.py               # Automated test suite (unittest / pytest)
│
├── scripts/
│   ├── BUILD_WITH_LABX.bat         # Versioned release builder
│   ├── smoke_test.py               # Test runner
│   └── fix_pyside.bat              # PySide repair utility
│
└── Releases/                       # Archived builds & packages (git-ignored)
```

---

## Installation & Setup

### Prerequisites

- **Python 3.10 or 3.11 (64-bit)** (Enable **"Add python.exe to PATH"** during installation)
- Visual C++ 2015–2022 Redistributable (x64) (required by Qt/PySide6 DLLs)

### Quick Setup with Virtual Environment

```bash
# Clone the repository
git clone https://github.com/SahajIVVIX-1/TranscriptionVerify.git
cd TranscriptionVerify

# Create and activate virtual environment
python -m venv venv
# On Windows:
venv\Scripts\activate
# On Linux/macOS:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

---

## Running the Application

### 1. Launching Desktop GUI

You can launch the GUI using any of the following commands:

```bash
# Modern entry point:
python main.py

# Or via package execution:
python -m src.transcription_verify

# Or on Windows via double-click:
run_app.bat
```

### 2. Running Verification from CLI

To execute verification headlessly from the command line:

```bash
python -m src.transcription_verify.core.engine --scan samples/sample_manuscript.jpg --typed samples/sample_transcription.txt --mode thorough
```

Parameters:
- `--scan`: Path to the manuscript image (`.jpg`, `.png`, `.tif`)
- `--typed`: Path to the UTF-8 text file containing the typed transcription
- `--out`: Output directory for analysis data (defaults to `verify_out/`)
- `--mode`: Verification mode (`thorough` for complete akshara verification, `pace` for fast skimming)

### 3. Running Visual Comparison Engine

```bash
python -m src.transcription_verify.core.visual_match
```

This generates:
- `visual_match/blank_page.jpg` — Background paper with ink inpainted out
- `visual_match/rendered_typed.jpg` — Synthetic manuscript reproduction
- `visual_match/heatmap.jpg` — Structural discrepancy heatmap
- `visual_match/match_report.json` — Per-line SSIM analysis

---

## Building the Portable Windows Executable (.exe)

Double-click **`BUILD_EXE.bat`** or run:

```cmd
BUILD_EXE.bat
```

The build script will:
1. Validate 64-bit Python environment.
2. Verify PySide6 Qt DLL integrity.
3. Execute `smoke_test.py` to ensure all modules, fonts, and math routines pass.
4. Run PyInstaller to generate `dist\TranscriptionVerify\TranscriptionVerify.exe`.
5. Bundle fonts, sample files, and runtime resources into the output folder.

The portable distribution will be located at:
```text
dist\TranscriptionVerify\
```

---

## Automated Testing

Run the automated test suite with:

```bash
python -m unittest discover tests
```

or with pytest:

```bash
pytest tests/
```

---

## License

MIT License. Copyright (c) 2026 Sahaj S.
