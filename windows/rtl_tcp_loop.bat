@echo off
rem Lanza rtl_tcp y lo vuelve a lanzar si se cierra.
rem Ajusta la ruta, la IP de este PC y el sample rate.
cd /d C:\RADIO\RTL_TCP
:loop
rtl_tcp.exe -a 192.168.1.100 -p 1234 -s 1024000
timeout /t 10 /nobreak >nul
goto loop
