@echo off
title Editor de PDF
rem Abre o editor no navegador. Feche esta janela para encerrar.
python "%~dp0editor_pdf.py"
if errorlevel 1 (
  echo.
  echo Nao foi possivel iniciar. Confira se o Python e o PyMuPDF estao instalados:
  echo    pip install pymupdf
  pause
)
