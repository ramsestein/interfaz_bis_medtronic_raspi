@echo off
rem El puente BIS en Windows: puente configurar ^| probar ^| arrancar ^| ver ^| peticion
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
py -3 -m bisbridge %*
