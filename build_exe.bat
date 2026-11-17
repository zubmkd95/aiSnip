@echo off
pip install -r requirements.txt pyinstaller
pyinstaller --noconsole --onefile --name AISnip ai_snip.py
echo.
echo Done. Your app is dist\AISnip.exe
pause
