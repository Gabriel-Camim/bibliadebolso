@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Gera as notas por versiculo com um modelo aberto no seu PC (Ollama). Sem API paga.
rem Para trocar o modelo: edite a linha abaixo (qwen3:8b serve para placas de 8 GB; qwen3:14b para 12-16 GB; qwen3:32b para 24 GB).
set MODELO=qwen3:8b
set PY=..\.venv\Scripts\python.exe

where ollama >nul 2>nul
if errorlevel 1 (
  echo O Ollama nao esta instalado. Baixe em https://ollama.com/download, instale, e rode este arquivo de novo.
  start https://ollama.com/download
  pause
  exit /b 1
)

echo Baixando o modelo %MODELO% (so na primeira vez, alguns GB)...
ollama pull %MODELO%
if errorlevel 1 (echo Falha ao baixar o modelo. & pause & exit /b 1)

echo.
echo === 20 notas de amostra: leia e avalie a qualidade ===
%PY% tools\gerar_contexto_local.py amostra --n 20 --modelo %MODELO% --paralelo 2 > amostra-notas.txt
type amostra-notas.txt
echo.
echo As notas tambem ficaram em amostra-notas.txt. Se gostou, rode notas-2-gerar-tudo.bat.
pause
