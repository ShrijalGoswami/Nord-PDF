@echo off
rem Builds dist\NordPDF.exe - ONE self-contained file (only needed after changing the source code)
rem   1. PyInstaller bundles Python + all libraries into an app folder   (build\app\NordPDF)
rem   2. pack_single_exe.py appends that folder (zipped) to a tiny launcher -> dist\NordPDF.exe
cd /d "%~dp0.."
if not exist .venv\Scripts\python.exe (
  python -m venv .venv || goto :error
  .venv\Scripts\python -m pip install -r requirements.txt || goto :error
)
.venv\Scripts\python packaging\make_icon.py || goto :error
.venv\Scripts\python -m PyInstaller --noconfirm --clean --distpath build\app --workpath build\work packaging\nordpdf.spec || goto :error
.venv\Scripts\python packaging\pack_single_exe.py build\app\NordPDF dist\NordPDF.exe || goto :error
echo.
echo Built: %cd%\dist\NordPDF.exe
goto :eof
:error
echo Build failed.
exit /b 1
