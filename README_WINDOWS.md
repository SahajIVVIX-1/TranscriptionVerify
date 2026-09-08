# Transcription Verify - Windows portable build

## Build the .exe (one step)

1. Install **Python 3.10 or 3.11 (64-bit)** from https://www.python.org/downloads/  
   - Enable **Add python.exe to PATH**
2. Double-click **`BUILD_EXE.bat`**
3. Wait until it says **SUCCESS**
4. Run: `dist\TranscriptionVerify\TranscriptionVerify.exe`
5. Copy/ship the **entire** `dist\TranscriptionVerify` folder

`BUILD_EXE.bat` automatically:
- Finds Python
- Tries to install VC++ runtime (via winget if available)
- Clean-reinstalls PySide6 + numpy + opencv + Pillow + PyInstaller
- Runs a smoke test
- Builds the portable onedir `.exe`
- Copies fonts + sample files

Log file: `build_log.txt`

## If build fails on Qt DLL

1. Install https://aka.ms/vs/17/release/vc_redist.x64.exe  
2. Reboot  
3. Run **`BUILD_EXE.bat`** again  

## App usage

Open scan + typed text → **Run verify** → **A/O/F** review → **Save corrections**  
Keys: N/P navigate, A accept, O hard ink, F fix, U undo, Ctrl+S save
