@echo off
setlocal
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" goto missing
for /f "usebackq tokens=*" %%v in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSROOT=%%v"
if not defined VSROOT goto missing
call "%VSROOT%\VC\Auxiliary\Build\vcvars32.bat" || exit /b 1
set "SRC=%~dp0vendor\lua-5.3.6\src"
set "OUT=%~dp0.build\lua53-x86"
if not exist "%OUT%" mkdir "%OUT%"
pushd "%OUT%" || exit /b 1
(for %%f in ("%SRC%\*.c") do if /i not "%%~nxf"=="luac.c" echo "%%~ff")>sources.rsp
cl /nologo /O2 /MT /MP4 /D_CRT_SECURE_NO_WARNINGS /DLUA_COMPAT_5_2 /Fe:lua-x86.exe @sources.rsp
if errorlevel 1 goto failed
lua-x86.exe -e "assert(string.byte(string.dump(function() end),14)==4)" || goto failed
copy /y lua-x86.exe "%SRC%\lua-x86.exe" >nul || goto failed
popd
exit /b 0
:failed
popd
exit /b 1
:missing
echo Visual Studio C++ x86 build tools are required.
exit /b 1
