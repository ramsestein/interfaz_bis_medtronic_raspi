@echo off
rem The BIS bridge on Windows: bridge setup ^| test ^| start ^| show ^| request
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
py -3 -m bisbridge %*
