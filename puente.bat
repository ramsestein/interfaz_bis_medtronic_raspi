@echo off
rem The old name of bridge.bat, kept for PCs set up before the English rename. Same logic.
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
py -3 -m bisbridge %*
