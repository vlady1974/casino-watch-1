name: Build CasinoWatchUA EXE

on:
  push:
    branches: [ main ]
  workflow_dispatch:

jobs:
  build:
    runs-on: windows-latest

    steps:
      - uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          pip install customtkinter playwright pyinstaller

      - name: Install Chromium inside project folder
        env:
          PLAYWRIGHT_BROWSERS_PATH: 0
        run: |
          playwright install chromium

      - name: Build EXE with PyInstaller
        env:
          PLAYWRIGHT_BROWSERS_PATH: 0
        run: |
          python -c "import os, playwright; p = os.path.join(os.path.dirname(playwright.__file__), 'driver', 'package', '.local-browsers'); print(p)" > browser_path.txt
          set /p BROWSER_DIR=<browser_path.txt
          pyinstaller --noconfirm --onefile --windowed --name "CasinoWatchUA" `
            --collect-all customtkinter `
            --collect-all playwright `
            --add-data "%BROWSER_DIR%;playwright\driver\package\.local-browsers" `
            casino_watch_ua.py

      - name: Upload EXE artifact
        uses: actions/upload-artifact@v4
        with:
          name: CasinoWatchUA-Windows11
          path: dist/CasinoWatchUA.exe


   
       
