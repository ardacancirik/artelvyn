@echo off
"%~dp0runtime\python.exe" -B -m artelvyn %*
exit /b %ERRORLEVEL%
