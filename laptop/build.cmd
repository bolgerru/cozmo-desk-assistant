@echo off
rem Builds Jarvis for a Windows laptop with an ARM processor: dist\Jarvis\Jarvis.exe. Needs Rust and Python. Microsoft's C library for ARM isn't needed, as Zig brings its own.
cd /d "%~dp0"
if not exist .build\Scripts\cargo-zigbuild.exe (
  py -3 -m venv .build || exit /b 1
  .build\Scripts\python.exe -m pip install -q ziglang==0.17.1 cargo-zigbuild || exit /b 1
)
set TARGET=%1
if "%TARGET%"=="" set TARGET=aarch64-pc-windows-gnullvm
rustup target add %TARGET% >nul 2>nul
set CARGO_ZIGBUILD_ZIG_PATH=%~dp0.build\Lib\site-packages\ziglang\zig.exe
set PATH=%~dp0.build\Scripts;%PATH%
cargo zigbuild --release --target %TARGET% || exit /b 1
if not exist dist\Jarvis mkdir dist\Jarvis
if "%TARGET%"=="aarch64-pc-windows-gnullvm" copy /y target\%TARGET%\release\jarvis.exe dist\Jarvis\Jarvis.exe >nul
