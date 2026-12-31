@echo off
setlocal
cd /d "%~dp0"
poetry run media-management %*
