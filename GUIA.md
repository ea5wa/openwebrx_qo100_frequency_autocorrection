# Guía de instalación desde cero

**Receptor web para QO-100 con corrección automática de la deriva del LNB**

**Guía de instalación paso a paso, desde cero.** Al terminar tendrás un receptor de QO-100 que cualquiera puede abrir en el navegador, con la baliza siempre en su sitio aunque el LNB se desafine con el frío o el calor.

Puedes ver uno funcionando en [sdr.ea5wa.com](https://sdr.ea5wa.com). Todo el software es libre, y el código de la corrección automática está en GitHub: [github.com/ea5wa/openwebrx_qo100_frequency_autocorrection](https://github.com/ea5wa/openwebrx_qo100_frequency_autocorrection).

### Qué vas a necesitar

- Antena para QO-100 con su LNB (oscilador local de 9750 MHz) y su alimentación (inyector o bias-T). Yo he utilizado el LNB Bullseye.
- Un RTL-SDR v3 o v4 conectado a la bajada del LNB. Sirve también uno genérico.
- Un PC con Windows donde enchufar el RTL-SDR y que pueda quedarse encendido. Con 8 GB de RAM va sobrado.
- Conexión a internet en ese PC.
- Unas dos horas, la mayor parte esperando a que se instalen cosas.

### Cómo funciona, en pocas palabras

1. **La antena recibe el satélite.** La parábola con el LNB capta las señales de QO-100 y las baja a una frecuencia más manejable, en torno a 739 MHz.
2. **Un pequeño receptor USB las convierte en datos.** El RTL-SDR, un «pincho» USB muy económico, va enchufado al PC con Windows y convierte la señal de radio en datos digitales.
3. **Un programa reparte esos datos por la red local.** En ese PC funciona *rtl_tcp*, que ofrece los datos del pincho a otros programas, como un grifo al que cualquiera puede conectar una manguera. Arranca solo al encender el PC.
4. **Un «ordenador dentro del ordenador» monta la web.** En el mismo PC hay una máquina virtual con Ubuntu Linux, que es como tener un segundo ordenador independiente dentro del primero. Allí funciona *OpenWebRX+*, que convierte esos datos en la cascada y el audio que ves y oyes en el navegador.
5. **Un vigilante corrige la deriva.** Entre *rtl_tcp* y *OpenWebRX+*, un pequeño programa se fija cada 30 segundos en la baliza central de 10489,750 MHz, una señal de referencia que emite el propio satélite, y corrige la frecuencia para que todo quede siempre en su sitio.
6. **Un túnel lo saca a internet.** Un servicio de Cloudflare publica la web (en mi caso, sdr.ea5wa.com) sin abrir puertos en el router, lo que es más sencillo y más seguro.
7. **Todo arranca y se recupera solo.** Si se va la luz o algo se cuelga, el sistema vuelve a ponerse en marcha sin tocar nada.

**Resultado:** cualquiera puede abrir el receptor en el navegador y escuchar QO-100, sin instalar nada.

![Esquema del sistema: el RTL-SDR en Windows, y OpenWebRX con la corrección automática en la máquina virtual.](docs/arquitectura_es.svg)

## Paso 1. Preparar el RTL-SDR en Windows

### 1.1 Instalar el driver

1. Enchufa el RTL-SDR al PC.
1. Descarga **Zadig** desde [zadig.akeo.ie](https://zadig.akeo.ie) y ábrelo.
1. Menú *Options → List All Devices*.
1. En la lista elige **Bulk-In, Interface (Interface 0)** (a veces aparece como *RTL2838UHIDIR*).
1. Comprueba que a la derecha de la flecha pone **WinUSB** y pulsa *Replace Driver* o *Install Driver*.

Si ya usas el RTL-SDR con SDR#, SDR Console o similar, este paso ya lo hiciste.

### 1.2 Descargar rtl_tcp

1. Entra en [github.com/rtlsdrblog/rtl-sdr-blog/releases](https://github.com/rtlsdrblog/rtl-sdr-blog/releases) y descarga el **Release.zip** de la última versión.
1. Descomprímelo y copia el contenido de la carpeta *x64* en **C:\SDR\rtl_tcp**.

### 1.3 Averiguar la IP del PC

Abre **PowerShell como administrador** (Inicio → escribe *PowerShell* → clic derecho → *Ejecutar como administrador*) y escribe:

```powershell
ipconfig | findstr IPv4
```

Apunta la IP de tu red local, por ejemplo **192.168.1.100**. En el resto de la guía, **cambia 192.168.1.100 por la tuya** en todos los comandos.

### 1.4 Probar rtl_tcp

```powershell
cd C:\SDR\rtl_tcp
.\rtl_tcp.exe -a 192.168.1.100 -p 1234 -s 1024000
```

Debe terminar con la palabra **listening...**. Las líneas *PLL not locked* o *direct sampling* del arranque son normales. Ciérralo con **Ctrl+C**.

### 1.5 Abrir el puerto en el firewall

Solo para tu red local, no para internet:

```powershell
New-NetFirewallRule -DisplayName "rtl_tcp 1234 (LAN)" -Direction Inbound -Protocol TCP -LocalPort 1234 -RemoteAddress LocalSubnet -Action Allow
```

### 1.6 Que rtl_tcp arranque solo con Windows

Primero, un pequeño archivo que lanza rtl_tcp y lo vuelve a lanzar si se cierra:

```powershell
@'
@echo off
cd /d C:\SDR\rtl_tcp
:loop
rtl_tcp.exe -a 192.168.1.100 -p 1234 -s 1024000
timeout /t 10 /nobreak >nul
goto loop
'@ | Set-Content C:\SDR\rtl_tcp\rtl_tcp_loop.bat -Encoding ASCII
```

Y una tarea programada que lo ejecuta al encender el PC, aunque nadie inicie sesión:

```powershell
$a = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c C:\SDR\rtl_tcp\rtl_tcp_loop.bat"
$t = New-ScheduledTaskTrigger -AtStartup
$t.Delay = "PT60S"
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "rtl_tcp QO-100" -Action $a -Trigger $t -Settings $s -User "SYSTEM" -RunLevel Highest -Force
Start-ScheduledTask "rtl_tcp QO-100"
netstat -ano | findstr :1234
```

La última línea debe mostrar **192.168.1.100:1234 … LISTENING**. A partir de ahora rtl_tcp funciona en segundo plano: no verás ninguna ventana.

## Paso 2. Crear la máquina virtual con Ubuntu

1. Instala **VirtualBox** desde [virtualbox.org](https://www.virtualbox.org).
1. Descarga **Ubuntu Server 24.04 LTS** desde [releases.ubuntu.com/24.04](https://releases.ubuntu.com/24.04/) (el archivo *live-server-amd64.iso*) y guárdalo en **C:\ISO**.
1. En PowerShell como administrador, crea la máquina virtual. Cambia el nombre del ISO por el que hayas descargado:

```powershell
$VBM = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
$ISO = "C:\ISO\ubuntu-24.04.3-live-server-amd64.iso"
& $VBM createvm --name OpenWebRX --ostype Ubuntu_64 --basefolder C:\ --register
& $VBM modifyvm OpenWebRX --memory 1536 --cpus 2 --nic1 nat --graphicscontroller vmsvga
& $VBM createmedium disk --filename C:\OpenWebRX\OpenWebRX.vdi --size 20480
& $VBM storagectl OpenWebRX --name SATA --add sata --controller IntelAhci --portcount 2
& $VBM storageattach OpenWebRX --storagectl SATA --port 0 --device 0 --type hdd --medium C:\OpenWebRX\OpenWebRX.vdi
& $VBM storageattach OpenWebRX --storagectl SATA --port 1 --device 0 --type dvddrive --medium $ISO
& $VBM modifyvm OpenWebRX --natpf1 "owrx,tcp,,8074,,8073" --natpf1 "ssh,tcp,,2223,,22"
& $VBM startvm OpenWebRX
```

Se abre una ventana con el instalador de Ubuntu. Ve aceptando las opciones por defecto, con estas excepciones:

- **Idioma y teclado:** español.
- **Usuario:** el que quieras (en la guía lo llamamos *usuario*) y una contraseña que recuerdes.
- **Marca "Install OpenSSH server".** Es importante.
- No selecciones ningún paquete adicional (snaps).

Cuando termine y aparezca *Reboot Now*, no pulses nada: apaga la máquina, quita el ISO y arráncala en segundo plano:

```powershell
& $VBM controlvm OpenWebRX poweroff
& $VBM storageattach OpenWebRX --storagectl SATA --port 1 --device 0 --type dvddrive --medium emptydrive
& $VBM startvm OpenWebRX --type headless
```

El primer arranque puede tardar hasta 10 minutos. Después, conéctate a ella. Puedes usar PowerShell o **PuTTY** (servidor *localhost*, puerto *2223*):

```bash
ssh usuario@localhost -p 2223
```

A partir de aquí, los comandos de los pasos 3 y 4 se escriben **dentro de la máquina virtual**, en esta conexión SSH. En PuTTY se pega con el botón derecho del ratón.

## Paso 3. Instalar OpenWebRX+

Se instala desde el repositorio de OpenWebRX+ para Ubuntu 24.04. **No añadas el repositorio original de OpenWebRX**: es para Ubuntu 22.04 y provoca conflictos.

```bash
curl -s https://luarvique.github.io/ppa/openwebrx-plus.gpg | sudo gpg --yes --dearmor -o /etc/apt/trusted.gpg.d/openwebrx-plus.gpg
echo "deb [signed-by=/etc/apt/trusted.gpg.d/openwebrx-plus.gpg] https://luarvique.github.io/ppa/noble ./" | sudo tee /etc/apt/sources.list.d/openwebrx-plus.list
sudo apt update
sudo apt install -y openwebrx git
sudo openwebrx admin adduser admin
```

El último comando crea el usuario **admin** de OpenWebRX y te pide su contraseña. Elige una buena, porque si publicas el receptor en internet el panel de ajustes será accesible.

Comprueba que funciona abriendo en el navegador del PC **http://localhost:8074**. Desde otro equipo de tu red: **http://IP-del-PC:8074** (puede que tengas que abrir también el puerto 8074 en el firewall de Windows, igual que hiciste con el 1234).

## Paso 4. Instalar la corrección automática de deriva

```bash
git clone https://github.com/ea5wa/openwebrx_qo100_frequency_autocorrection.git
cd openwebrx_qo100_frequency_autocorrection
sudo bash install.sh 192.168.1.100:1234
```

Al final debe aparecer el servicio **qo100-lock** como *active (running)*. Ese programa se coloca entre rtl_tcp y OpenWebRX, en la dirección **127.0.0.1:1235** de la máquina virtual.

## Paso 5. Configurar OpenWebRX

Entra en **http://localhost:8074/settings** con el usuario *admin*.

### 5.1 Datos del receptor

En *General settings*, pon tu indicativo, ubicación y locator. En la sección *Waterfall settings* puedes subir el *FFT size* a 8192 para ver más detalle.

### 5.2 Calibrar el dongle una vez (importante)

La corrección automática busca la baliza en un margen de ±12 kHz. Un RTL-SDR genérico suele estar desviado bastante más (en mi caso, 34 kHz), así que primero hay que hacer una calibración gruesa a mano:

1. En *SDR devices and profiles*, crea un dispositivo de tipo **RTL-SDR device (via rtl_tcp)** con *Remote IP and Port* = **192.168.1.100:1234**. ⚠️ **Es temporal:** conecta directo a rtl_tcp, sin la corrección, solo para calibrar. En el paso 5.3 lo cambiarás.
1. Crea un perfil con *Center frequency* **10,4898 GHz**, *Sample rate* **960 kS/s** y, en las opciones adicionales, *Oscillator offset* **−9,75 GHz**.
1. Abre el receptor, busca la baliza central (dos lóbulos con un hueco en medio, cerca de 10489,750) y haz clic en el hueco. Apunta la frecuencia que marca.
1. Calcula la corrección: **ppm = −(frecuencia medida − 10489,750 MHz) ÷ 739,75 MHz × 1.000.000**. Ejemplo: si la ves en 10489,784, la diferencia es +0,034 MHz y salen **−46 ppm**.
1. Pon ese valor en *Frequency correction* del dispositivo y comprueba que la baliza queda a menos de 1–2 kHz de 10489,750. Si se aleja en vez de acercarse, cambia el signo.

### 5.3 Activar la corrección automática

1. En el dispositivo, cambia *Remote IP and Port* a **127.0.0.1:1235**. ✅ **Es el valor definitivo y así debe quedar.** Si se queda en el 1234, OpenWebRX funciona pero **sin corrección automática**.
1. Comprueba que el *Oscillator offset* es **exactamente −9,75 GHz**, sin ajustes finos: de eso se encarga ahora el programa. Revisa **tanto el dispositivo como el perfil**, porque el valor del perfil manda sobre el del dispositivo.
1. Pulsa *Apply and save*.

Y comprueba en la máquina virtual que la corrección trabaja:

```bash
journalctl -u qo100-lock -f
```

Con el receptor abierto en el navegador, en un minuto deben aparecer líneas como *Deriva +361 Hz … corrección total +361 Hz* y, después, cada 30 segundos, **Baliza OK: error +0 Hz**. Para salir pulsa Ctrl+C.

## Paso 6. Que todo arranque y se recupere solo

Estos comandos se escriben de nuevo en **Windows**, en PowerShell como administrador.

### 6.1 Arrancar la máquina virtual al encender el PC

```powershell
$VBM = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
$a = New-ScheduledTaskAction -Execute $VBM -Argument "startvm OpenWebRX --type headless"
$t = New-ScheduledTaskTrigger -AtStartup
$t.Delay = "PT90S"
$p = New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\$env:USERNAME" -LogonType S4U -RunLevel Highest
$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
Register-ScheduledTask -TaskName "VM OpenWebRX" -Action $a -Trigger $t -Principal $p -Settings $s -Force
```

Hazlo con el mismo usuario de Windows con el que creaste la máquina virtual. Una máquina arrancada así funciona aunque nadie inicie sesión, pero puede aparecer como "apagada" en el gestor de VirtualBox: es normal.

### 6.2 Vigilante de rtl_tcp

A veces el RTL-SDR se queda colgado, por ejemplo con un microcorte al dar alimentación al LNB: rtl_tcp sigue vivo pero deja de enviar datos. La corrección automática aguanta mientras tanto enviando silencio, pero alguien tiene que reiniciar rtl_tcp. Este vigilante lo hace solo:

1. Descarga **instalar_vigilante_rtltcp.ps1** de la carpeta *windows* del repositorio de GitHub y guárdalo en **C:\SDR**.
1. Con el receptor abierto en el navegador, ejecuta:

```powershell
powershell -ExecutionPolicy Bypass -File C:\SDR\instalar_vigilante_rtltcp.ps1 -Dir C:\SDR -TaskName "rtl_tcp QO-100"
```

Al final muestra el tráfico de rtl_tcp: debe rondar los **2.000.000 B/s**. Si sale cerca de 0, no sigas y revisa que el receptor esté abierto.

### 6.3 Prueba final

Reinicia el PC y no inicies sesión. A los 4–5 minutos, el receptor debe estar funcionando en **http://IP-del-PC:8074**, con la baliza en su sitio.

## Paso 7 (opcional). Publicarlo en internet

La forma más sencilla y segura, sin abrir puertos en el router, es un **túnel de Cloudflare**. Necesitas un dominio gestionado en Cloudflare.

1. En el panel de Cloudflare: *Zero Trust → Networks → Tunnels → Crear un túnel*, tipo *Cloudflared*. Créalo en la misma cuenta donde está tu dominio.
1. Elige *Debian, 64-bit* y copia los comandos que te muestra, incluido el que lleva tu token (*sudo cloudflared service install …*). Pégalos en la máquina virtual.
1. Cuando el túnel aparezca como conectado, añade una ruta de tipo **Aplicación publicada**: el subdominio que quieras (por ejemplo *sdr*) y como URL del servicio **http://localhost:8073**.
1. Antes de anunciarlo: contraseña de *admin* robusta y, en *General settings*, un número máximo de oyentes acorde con tu conexión.

Un aviso si estás en España: los días de partidos de LaLiga se bloquean muchas IPs de Cloudflare, y el receptor puede dejar de verse desde internet durante esas horas. En tu red local sigue funcionando.

## Problemas frecuentes

- **Cascada con ruido pero sin señales:** revisa la frecuencia central (es fácil escribir 793 en vez de 739) y que el *Oscillator offset* sea negativo. Con +9,75 GHz el dongle recibe órdenes imposibles.
- **La baliza aparece desplazada aunque el log diga "Baliza OK":** el *Oscillator offset* no es exactamente −9,75 GHz. Revisa el del perfil, que manda sobre el del dispositivo.
- **"No SDR Devices available":** OpenWebRX dejó de intentarlo tras varios fallos. Reinícialo en la máquina virtual con *sudo systemctl restart openwebrx*.
- **Cortes de audio:** no uses un sample rate inferior a 900 kS/s. El RTL-SDR no admite valores entre 300 y 900 kS/s.
- **"Baliza no detectada" en el log:** lluvia fuerte, antena desapuntada o LNB sin alimentación. La corrección se mantiene en el último valor bueno.

## Usar el RTL-SDR en local con otro programa

rtl_tcp tiene el dongle ocupado. Para usarlo con SDR Console o SDR# en el propio PC, para el servicio en la máquina virtual y rtl_tcp en Windows, y al terminar arráncalos en orden inverso.

```bash
# En la máquina virtual
sudo systemctl stop openwebrx qo100-lock
```

```powershell
# En Windows (PowerShell como administrador)
Stop-ScheduledTask "rtl_tcp QO-100"; Stop-Process -Name rtl_tcp -Force -ErrorAction SilentlyContinue
```

Al terminar, primero rtl_tcp y después el resto:

```powershell
# En Windows
Start-ScheduledTask "rtl_tcp QO-100"
```

```bash
# En la máquina virtual
sudo systemctl start qo100-lock openwebrx
```

Si tienes dudas o mejoras, puedes abrir un *issue* en el repositorio de GitHub.

**73 de EA5WA**
