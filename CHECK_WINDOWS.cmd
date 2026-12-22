@echo off
setlocal
title DocIntel - backend checks
cd /d "%~dp0backend" || goto missing
set "PY=%CD%\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%USERPROFILE%\Downloads\docintel\docintel\backend\.venv\Scripts\python.exe"
if not exist "%PY%" goto missing
set "PATH=%ProgramFiles%\Tesseract-OCR;%PATH%"
set "ANTHROPIC_API_KEY="
set "DATABASE_URL="
set "EXTRACTION_MODE=rules"
set "EMBEDDING_BACKEND=hashing"
set "PYTHONPATH="
set "PYTHONUTF8=1"
echo Testing the reviewed backend with isolated test databases.
echo No installation or live model is required on an already configured PC.
where tesseract.exe >nul 2>nul
if errorlevel 1 echo OCR unavailable. Some tests may be skipped.
"%PY%" -B -m pytest -p no:cacheprovider -q --tb=short -ra
set "RESULT=%ERRORLEVEL%"
echo.
echo Expected on a configured PC: 83 passed. Check above for failures or skips.
pause
exit /b %RESULT%
:missing
echo Python environment not found. Follow the Windows setup in README.md.
pause
exit /b 1
