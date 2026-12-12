@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Gera a narracao da Biblia inteira. Pode fechar e abrir de novo: o que ja esta pronto e pulado.
set PY=..\.venv\Scripts\python.exe
if not exist "%PY%" set PY=python
if "%ELEVENLABS_VOICE_ID%"=="" set /p ELEVENLABS_VOICE_ID=Cole o ID da voz (o mesmo que esta em /ademir/ia):
if "%ELEVENLABS_MODEL%"=="" set ELEVENLABS_MODEL=eleven_v4
echo.
echo 1 = so os 66 livros (sem deuterocanonicos)    2 = tudo (81 livros)
set /p ESC=Escolha 1 ou 2:
set EXTRA=
if "%ESC%"=="1" set EXTRA=--canon
echo.
%PY% tools\gerar_biblia_audio.py %EXTRA% --dry-run
echo.
echo Confira o custo acima. Para parar quando gastar certo valor, edite --teto abaixo (em dolares). Feche a janela para cancelar.
pause
%PY% tools\gerar_biblia_audio.py %EXTRA% --workers 3
pause
