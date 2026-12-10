# Puente BIS → Masimo y VitalRecorder (Raspberry Pi)

Una Raspberry Pi con tres adaptadores USB-RS232 hace de traductor entre el BIS
(el modelo nuevo de Medtronic) y lo que hoy se conecta a él:

| Puerto | Hacia | Qué hace |
| :--- | :--- | :--- |
| 1 (`bis`) | El BIS, con su salida serie en **binario** | Lee el binario (EEG y valores) a 57600 8N1. Si el BIS calla, le envía la petición de arranque, igual que VitalRecorder. No le envía nada más |
| 2 (`masimo`) | Masimo | Una línea ASCII cada 5 s a 9600 8N1, igual que el BIS en modo ASCII, con los últimos valores. Nada mientras el BIS calla |
| 3 (`pc`) | El PC de investigación con VitalRecorder | Reenvía el binario tal cual llega, así que VitalRecorder ve un BIS y graba el EEG como siempre |

Así Masimo recibe lo de siempre y el PC de investigación graba el EEG, con el
BIS en binario. Masimo nunca depende del PC de investigación.

Solo necesita Python 3 y `pyserial`. El mismo código funciona en Windows.

## Qué hace falta

- Una Raspberry Pi (probado en una 3B con Raspberry Pi OS) y acceso por SSH.
- Tres adaptadores USB-RS232. Mejor FTDI: tienen número de serie y se reconocen
  en cualquier toma USB. Los que no lo tienen (muchos Prolific o CH340) se
  reconocen por la toma USB, así que **cada uno tiene que ir siempre en la misma
  toma**.
- Cables. Un adaptador USB-RS232 (macho, como el puerto de un PC) se enchufa
  directo al puerto serie del BIS y funciona: el puerto del BIS es hembra y
  transmite por la patilla 2. Por eso:
  - BIS: el adaptador directo al BIS (o con el cable que se use hoy del BIS al PC).
  - Masimo: el cable de Masimo que iba al BIS, con un **null-modem
    hembra-hembra** entre él y el adaptador de la Pi. La punta de ese cable es
    macho y espera los datos por la patilla 2, como un adaptador, y el adaptador
    transmite por la 3.
  - PC de investigación: un **null-modem hembra-hembra** entre el adaptador de la
    Pi y un adaptador USB-RS232 en el PC.

  El null-modem cruza las patillas 2 y 3 y une la 5. Si el que tienes es
  hembra-macho, añade un cambiador de género hembra-hembra.

## Instalar (una vez)

En la Pi:

```bash
git clone https://github.com/ramsestein/interfaz_bis_medtronic_raspi.git
```

```bash
cd interfaz_bis_medtronic_raspi && ./install.sh
```

`install.sh` crea `venv/` con `pyserial`, instala `tmux` si falta y añade el
usuario al grupo `dialout` (para abrir los puertos serie). Si lo añade, hay que
salir del SSH y volver a entrar.

## Configurar: un cable cada vez

```bash
./puente configurar
```

Pide los tres puertos por orden. Para cada uno:

1. Conectas su cable a lo que toque (dice qué) y enchufas su adaptador a la Pi.
2. Pulsas Enter: el adaptador que acaba de aparecer queda asignado a ese puerto.
   También vale escribir el número de uno ya enchufado, `s` para saltar ese puerto
   o `q` para salir. Se guarda en `puente.json` después de cada puerto.
3. Se prueba su cable:

| Puerto | Qué conectar | La prueba | Bien si |
| :--- | :--- | :--- | :--- |
| `bis` | El BIS encendido, con la salida serie en binario | Escucha 3 s a 57600. Si el BIS calla y ya hay petición de arranque, se la envía y vuelve a escuchar. Si nada, escucha a 9600 por si está en ASCII | Llegan tramas del BIS; muestra BIS, SQI y EMG |
| `masimo` | Masimo, con el null-modem y su cable. Sin Masimo: un adaptador en un PC, también con null-modem, y un terminal a 9600 8N1 (PuTTY), o un tapón de lazo en el adaptador (patillas 2 y 3 unidas) | Envía 3 líneas ASCII, una cada 5 s, con los valores del BIS (o a 0.0 si el BIS no da valores) | Tú confirmas que llegan a la otra punta. Con tapón de lazo vuelve el eco y no pregunta |
| `pc` | El null-modem al adaptador del PC, con VitalRecorder abierto | 1) Espera hasta 60 s la petición de arranque de VitalRecorder: en VitalRecorder, conecta el BIS en el puerto COM de ese adaptador (si ya estaba, quítalo y vuelve a añadirlo). 2) Reenvía el BIS al PC 15 s | Llega la petición (del PC a la Pi) y tú confirmas que VitalRecorder muestra el EEG (de la Pi al PC) |

Cada prueba acaba en **BIEN**, **MAL** (con qué mirar) o **SIN CONFIRMAR**. Si
no sale bien, ofrece repetirla. Al final enseña el resumen y ofrece arrancar el
puente.

Para reasignar un solo puerto (por ejemplo, si se cambia un adaptador):
`./puente configurar masimo`. Un adaptador que ya es otro puerto sale aparte en
la lista; si lo eliges, pregunta antes de pasarlo, y el otro puerto queda sin
asignar.

### La petición de arranque

Tras encenderlo o cambiar de modo, el BIS no envía nada hasta que un programa le
manda la petición de arranque (VitalRecorder lo hace al conectarse). El puente
hace lo mismo, pero necesita tener esa petición. **La prueba del cable `pc` la
aprende de VitalRecorder** y la guarda en `puente.json`; después, si la prueba del
BIS no salió bien, la repite sola. También se puede dar a mano:

```bash
./puente peticion "ba ab 00 00 0d 00 ..."
```

o con el fichero `_H2D.bin` de una captura de VitalRecorder arrancando al BIS.
`./puente peticion` enseña la guardada.

## Arrancar

Dentro de `tmux`, para que siga funcionando al cerrar el SSH:

```bash
tmux new -A -s puente ./puente arrancar
```

Ctrl+B y luego D lo deja en marcha; el mismo comando vuelve a entrar. Desde el
PC, en un solo paso (`-t` porque `tmux` necesita terminal):

```bash
ssh -t USUARIO@IP_DE_LA_PI 'cd interfaz_bis_medtronic_raspi && tmux new -A -s puente ./puente arrancar'
```

Cada 5 s escribe una línea de estado:

```
10:15:02  BIS 45.2  SQI 98.0  EMG 30.1  SEF 15.3 | entra 862 B/s, EEG 8.0/s, valores 1.0/s, malas 0 | puerto 2 abierto: 12 líneas, 0 sin datos | puerto 3 abierto: 540 enviadas, 0 sin enviar
```

- Lo normal: unos 862 B/s, EEG 8/s, valores 1/s y `malas 0`.
- Si un adaptador se desenchufa, lo sigue buscando cada 2 s y lo reabre al
  volver, aunque vuelva con otro `/dev/ttyUSBn`. Los puertos 2 y 3 nunca paran
  la lectura del BIS.
- Con `--grabar` guarda las tramas del BIS en `grabaciones/`.

## Que arranque solo al encender la Pi

Una vez configurado:

```bash
./install.sh --servicio
```

Instala el servicio `bis-puente`, que arranca el puente con la configuración
guardada cada vez que se enciende la Pi y lo rearranca si se cae.

| Para | Orden |
| :--- | :--- |
| Ver qué hace | `journalctl -u bis-puente -f` |
| Pararlo (antes de `configurar` o `probar`, que necesitan los puertos) | `sudo systemctl stop bis-puente` |
| Arrancarlo | `sudo systemctl start bis-puente` |
| Quitarlo | `./install.sh --quitar-servicio` |

## Otras órdenes

| Orden | Qué hace |
| :--- | :--- |
| `./puente ver` | Qué adaptador es cada puerto, dónde está ahora, la última prueba de cada cable y si hay petición de arranque |
| `./puente probar` | Repite las pruebas de todos los cables (o `./puente probar pc`, uno) |
| `./puente probar bis --puerto /dev/ttyUSB0` | Prueba un puerto concreto, sin tocar la configuración |
| `--solo-escuchar` | En `configurar`, `probar` y `arrancar`: no enviar nada al BIS, ni la petición de arranque |

Las órdenes también valen en inglés: `setup`, `test`, `start`, `show`, `request`.

## Actualizar

```bash
git pull
```

`puente.json` no se toca. Con el servicio instalado, después:
`sudo systemctl restart bis-puente`.

## Windows

Con Python 3 instalado: `py -m pip install pyserial`, y desde la carpeta del
repositorio `puente configurar`, `puente arrancar`... (`puente.bat`). Los puertos
son `COM3`, `COM4`...

## Si algo falla

| Mensaje o síntoma | Qué mirar |
| :--- | :--- |
| `está abierto por otro programa` | El servicio está en marcha (`sudo systemctl stop bis-puente`), o en Windows VitalRecorder u otra ventana tiene el puerto |
| `sin permiso para abrir` | El usuario no está en `dialout`: `./install.sh` y volver a entrar por SSH |
| `el BIS está enviando ASCII` | Poner la salida serie del BIS en binario |
| El BIS no manda nada | Encendido, en binario y el cable. Si aún no hay petición de arranque, `./puente probar pc` la aprende |
| Masimo no recibe | El null-modem hembra-hembra entre el adaptador y el cable de Masimo. Un tapón de lazo prueba solo el adaptador |
| VitalRecorder no muestra nada | El null-modem entre los dos adaptadores, y en VitalRecorder el puerto COM del adaptador del PC |

## Pendiente

- La petición de arranque completa dentro del código (hoy la aprende la prueba
  del cable `pc`).
- La cabecera de la línea ASCII va fija, con los valores de nuestro monitor; SR,
  BISBIT y banderas de artefacto salen del binario sin confirmar. La
  **impedancia sale siempre 0**, y el BIS real escribe 3 a 8: en el binario no
  está donde creíamos.
- La hora de cada línea ASCII es la de la Pi. La Pi 3B no tiene reloj propio: sin
  internet no sabe la hora exacta.
- Que Masimo acepte el ASCII emulado. En la primera prueba no lo aceptó, y la
  línea tiene la misma forma que la del BIS real (misma longitud, final,
  campos y cadencia). Los puertos 2 y 3 llevan ahora DTR y RTS apagados,
  porque el BIS no activa ninguna línea de control. Falta repetir la prueba con
  Masimo.

El protocolo del BIS se describe en `bisbridge/protocol.py` y
`bisbridge/ascii_out.py`. Las capturas y el análisis que llevaron a él están en
[gwi_ma](https://github.com/ramsestein/gwi_ma).

## Tests

```bash
venv/bin/python -m unittest
```

Usan pseudoterminales en lugar de puertos reales (Linux o macOS).

Este repositorio es público: nunca subir capturas, ficheros `.vital`, datos de
pacientes, direcciones IP ni nombres de hospitales. `puente.json` y
`grabaciones/` no se suben.
