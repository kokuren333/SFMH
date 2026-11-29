@echo off
rem SFMHWORKER task action (WP-M2-07). Runs the SFMH worker on the real data directory:
rem   .venv\Scripts\python.exe -I -m harness worker --until-idle
rem Each run processes jobs until the queue is idle (up to [jobs].max_parallel at once).
rem After an idle run it waits and checks again, so jobs that are retried later or resumed
rem after a clarification answer are picked up; it ends after 3 idle runs in a row.
rem A scheduled task is used because child processes of an SSH session from the VM die
rem with the session (same reason as SFSHWORKER). Started by the entry action start_worker.
setlocal
cd /d "%~dp0..\.."
if not exist data\entry mkdir data\entry
set LOG=data\entry\worker.log
echo WORKER_TASK_START %DATE% %TIME% >> %LOG%
set /a N=0
set /a IDLE=0
:again
set /a N+=1
echo WORKER_RUN_%N% %DATE% %TIME% >> %LOG%
.venv\Scripts\python.exe -I -m harness worker --until-idle --json > data\entry\worker_last.json 2>> %LOG%
set RC=%ERRORLEVEL%
type data\entry\worker_last.json >> %LOG%
echo. >> %LOG%
echo WORKER_EXIT_%RC% >> %LOG%
if not "%RC%"=="0" goto done
findstr /C:"\"processed\": 0" data\entry\worker_last.json >nul
if %ERRORLEVEL%==0 (set /a IDLE+=1) else (set /a IDLE=0)
if %IDLE% GEQ 3 goto done
if %N% GEQ 500 goto done
timeout /t 20 /nobreak >nul
goto again
:done
echo WORKER_TASK_END %DATE% %TIME% >> %LOG%
endlocal
