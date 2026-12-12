@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Gera 6 capitulos de teste (Joao 1, Salmo 23, Genesis 1, Salmo 117, Judas, 1 Corintios 13) com a voz da ElevenLabs. Custa cerca de 1 dolar.
set PY=..\.venv\Scripts\python.exe
if not exist "%PY%" set PY=python
if "%ELEVENLABS_VOICE_ID%"=="" set /p ELEVENLABS_VOICE_ID=Cole o ID da voz (o mesmo que esta em /ademir/ia):
if "%ELEVENLABS_MODEL%"=="" set ELEVENLABS_MODEL=eleven_v4
echo.
%PY% tools\gerar_biblia_audio.py --pilot --dry-run
echo.
echo Vai gerar os 6 capitulos em biblia-audio\  (modelo %ELEVENLABS_MODEL%). Feche a janela para cancelar.
pause
%PY% tools\gerar_biblia_audio.py --pilot
echo.
echo Ouca os arquivos em biblia-audio\ (por exemplo biblia-audio\JHN\001.mp3). Se gostou, rode narracao-2-gerar-tudo.bat.
echo Para ver no site local: coloque a pasta biblia-audio dentro de instance\ (instance\biblia-audio) e abra o site.
pause
