@echo off
rem factoryctl.cmd: the Software Factory's deterministic helper, for Windows without bash.
rem Needs only Python 3.11+ (standard library). Override with FACTORY_PYTHON.
setlocal
set "SKILL_DIR=%~dp0.."
set "PY="
if defined FACTORY_PYTHON (
  "%FACTORY_PYTHON%" -c "import sys; sys.exit(sys.version_info < (3, 11))" 2>nul || (
    echo factoryctl: FACTORY_PYTHON must be Python 3.11+ 1>&2
    exit /b 2
  )
  set "PY=%FACTORY_PYTHON%"
  goto run
)
for %%c in (python3 python py) do (
  %%c -c "import sys; sys.exit(sys.version_info < (3, 11))" 2>nul && (
    set "PY=%%c"
    goto run
  )
)
echo factoryctl: Python 3.11+ is required (set FACTORY_PYTHON) 1>&2
exit /b 2

:run
rem -P keeps the current directory off sys.path so a workspace folder cannot shadow the helper.
set "PYTHONPATH=%SKILL_DIR%"
set "PYTHONDONTWRITEBYTECODE=1"
"%PY%" -P -m factoryctl %*
exit /b %ERRORLEVEL%
