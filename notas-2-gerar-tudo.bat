@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Gera TODAS as notas (as mais visiveis primeiro). Pode fechar e abrir de novo: continua de onde parou.
set MODELO=qwen3:8b
set PY=..\.venv\Scripts\python.exe
echo Modelo: %MODELO%. Deixe o computador ligado e sem suspender. Ctrl+C para pausar.
%PY% tools\gerar_contexto_local.py gerar --modelo %MODELO% --paralelo 4
%PY% tools\gerar_contexto_local.py status
pause
