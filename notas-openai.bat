@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Menu para gerar as notas por versiculo pela API da OpenAI (usa a chave OPENAI_API_KEY do seu .env; ela nunca e mostrada).
set PY=..\.venv\Scripts\python.exe
:menu
echo.
echo ===== Notas por versiculo (OpenAI) =====
echo  1 - Estimar o custo (nao gasta nada)
echo  2 - Gerar 20 de amostra agora (centavos) e mostrar na tela
echo  3 - ENVIAR TUDO para a OpenAI (cobra do seu credito)
echo  4 - Ver o andamento dos lotes
echo  5 - Baixar o que ja terminou e gravar no site
echo  0 - Sair
set OP=
set /p OP=Escolha: 
if "%OP%"=="1" %PY% tools\gerar_contexto.py estimar
if "%OP%"=="2" %PY% tools\gerar_contexto.py rapido --n 20
if "%OP%"=="3" goto enviar
if "%OP%"=="4" %PY% tools\gerar_contexto.py status
if "%OP%"=="5" %PY% tools\gerar_contexto.py baixar
if "%OP%"=="0" exit /b 0
goto menu
:enviar
set OK=
set /p OK=Isso cobra do seu credito da OpenAI. Digite SIM para enviar todos: 
if /i "%OK%"=="SIM" %PY% tools\gerar_contexto.py enviar
goto menu
