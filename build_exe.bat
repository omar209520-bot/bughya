@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python.exe -m pip install -q -r requirements.txt
)
.venv\Scripts\python.exe -m pip install -q pyinstaller
.venv\Scripts\python.exe -X utf8 namadhij.py || exit /b 1
rem winrt ships an old msvcp140.dll that crashes onnxruntime: bundle the Windows one instead
del /q .venv\Lib\site-packages\winrt\msvcp140.dll 2>nul
.venv\Scripts\pyinstaller.exe --noconfirm --clean --noconsole --onedir --name Bughya --paths app ^
  --hidden-import maktaba --hidden-import bahth --hidden-import nass --hidden-import sura --hidden-import mustalah ^
  --hidden-import tadqiq --hidden-import bawwaba --hidden-import wajiha --hidden-import musawwada --hidden-import tashih --hidden-import raff --hidden-import fawaid --hidden-import murajaa --hidden-import wasla --icon assets\bughya.ico --splash assets\splash.png --version-file assets\version.txt --collect-all webview --hidden-import clr --hidden-import tkinter_dialog --hidden-import ayat --add-data "app\data;data" ^
  --hidden-import readers.pdf --hidden-import readers.office --hidden-import readers.text --hidden-import readers.ocr ^
  --hidden-import readers.layout --hidden-import readers.arabic_pdf --hidden-import readers.parallel --hidden-import readers.waraqa_ocr ^
  --hidden-import readers.waraqa_lib.lines --hidden-import readers.waraqa_lib.text_lines --hidden-import readers.waraqa_lib.bidi ^
  --add-binary "%SystemRoot%\System32\msvcp140.dll;." --add-data "models\waraqa;models\waraqa" --add-data "app\readers\waraqa_lib\LICENSE;models\waraqa" --add-data "app\readers\waraqa_lib\NOTICE;models\waraqa" ^
  --collect-all winrt.windows.media.ocr --collect-all winrt.windows.graphics.imaging --collect-all winrt.windows.globalization ^
  --collect-all winrt.windows.storage.streams --collect-all winrt.windows.foundation --collect-all winrt.runtime ^
  --collect-submodules winrt --collect-submodules openpyxl ^
  Bughya.pyw || exit /b 1
rem Waraqa opens no video: drop the 28 MB video library
del /q dist\Bughya\_internal\cv2\opencv_videoio_ffmpeg*.dll 2>nul
echo Done: dist\Bughya\Bughya.exe
