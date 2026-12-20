# Tu primer server

Al terminar esta página vas a tener un server Fabric para Minecraft 1.21, con
dos mods, corriendo y cuidado por W4VE. Toma unos diez minutos. Lo que sale
en cada paso es lo que W4VE imprime de verdad (en inglés, o en español si tu
sistema está en español).

**Necesitas:** una máquina Linux (un VPS, o WSL en Windows), Python 3.11 o
más nuevo, y Java 21 para Minecraft 1.21.

```sh
python3 --version     # Python 3.11.x o más nuevo
java -version         # openjdk version "21..."
```

¿No tienes Java 21? En Ubuntu o Debian:

```sh
sudo apt install openjdk-21-jre-headless
```

`headless` es la versión sin ventanas, que es todo lo que necesita un
server. En otros sistemas sirve cualquier Java 21, por ejemplo
[Adoptium Temurin](https://adoptium.net/temurin/releases/?version=21).

## 1. Instala W4VE

```sh
curl -fsSL https://github.com/CodeW4VE/w4ve/releases/latest/download/get.sh | sh
```

Se instala en `~/.local`, solo para tu usuario, sin root. Revisa la huella de
lo que baja antes de instalar. Si te dice que `~/.local/bin` no está en tu
PATH, agrega la línea que te muestra a tu `~/.bashrc`.

```sh
w4ve --version
```
```
w4ve 1.1.0
```

## 2. Arma el server

```sh
mkdir miserver && cd miserver
w4ve init --create --mc 1.21 --accept-eula
```

`--accept-eula` significa que *tú* aceptas el
[EULA de Minecraft](https://www.minecraft.net/eula). W4VE nunca lo acepta por
ti. Primero te muestra el plan:

```
Looking at /home/tu/miserver
  no Minecraft server here yet
  Minecraft 1.21

Plan
  write w4ve.toml: Minecraft 1.21, game in ./
  download the Fabric server launcher for Minecraft 1.21 into
    fabric-server-launch.jar
  start it with 8.0 GB of memory (--memory changes it)
  write eula.txt, only if you accept the Minecraft EULA
  nothing is moved or deleted
```

Después lo hace:

```
✓ Fabric loader 0.20.1 for Minecraft 1.21, in fabric-server-launch.jar
✓ wrote /home/tu/miserver/w4ve.toml

Next step:
→ w4ve run
```

¿8 GB es mucho para tu máquina? Agrega `--memory 4` (en GB).

**¿Ya tienes un server?** Corre `w4ve init` (sin `--create`) dentro de su
carpeta. Encuentra la versión de Minecraft, Java, tus mods y MCDR si lo usas,
y anota lo que hay sin tocarlo.

## 3. Agrega mods

```sh
w4ve install gooderrails
```
```
also needs: fabric-api
✓ gooderrails  1.0.1  (waits for restart)
✓ fabric-api  0.102.0+1.21  (waits for restart)

2 pieces waiting for a restart: gooderrails, fabric-api
```

Pediste un mod y te llegaron dos: Gooder Rails necesita Fabric API, así que
W4VE lo trajo. Eligió solo los jars hechos para 1.21.

¿No sabes qué instalar? `w4ve search rails`, `w4ve info shapeboard`, o un
paquete armado de una vez con `w4ve profiles`.

## 4. Revisa antes de arrancar

```sh
w4ve doctor
```
```
⚠ waiting for a restart: gooderrails, fabric-api

0 problems, 2 warnings
```

`doctor` busca lo que rompería el server *antes* de que el server se entere:
dependencias que faltan, dos copias del mismo mod, el Java equivocado,
archivos cambiados a espaldas de W4VE. **0 problems** es la meta. Las
advertencias de aquí están bien: los mods todavía no se cargaron, nada más.

Cuando encuentra algo que conoce, te lo dice con un código, la causa en tu
máquina y el arreglo exacto:

```
✗ [HTTPS-NEEDED] the public address http://203.0.113.7 is not https, so community chat and pairing stay off
    fix: w4ve configure wavechat-server --set public_url=https://...
    why: https://docs.w4ve.xyz/guide/w4ve/fixes.html#https-needed
```

`w4ve doctor --fix` aplica solo los arreglos que puede hacer sin riesgo,
después de preguntarte. Cada código está explicado en
[Arreglos, por código](fixes.md).

## 5. Arráncalo

```sh
w4ve run
```

El server arranca y ves pasar su consola. La primera vez tarda un minuto:
Minecraft se baja a sí mismo y crea un mundo nuevo. Después:

```
✓ Minecraft is ready on port 25565.
Status
  ✓ Guardian   running
  ✓ Minecraft  running
```

En una terminal, W4VE te devuelve el prompt y sigue vigilando por detrás. Si
el server se cae, lo vuelve a arrancar (y deja de intentar después de tres
caídas en diez minutos, para que un mod roto no quede dando vueltas para
siempre).

¿Te quieres quedar mirando? `w4ve run --here`, y Ctrl-C guarda y apaga todo:

```
  'ServerLevel[world]'/minecraft:overworld
  'ServerLevel[world]'/minecraft:the_end
  'ServerLevel[world]'/minecraft:the_nether
  are saved
guardian stopped
```

## 6. Míralo

```sh
w4ve status
```

Muestra el guardián, Minecraft, y cada pieza instalada con su versión. El
`waits for restart` de antes ya no está, porque los mods ya se cargaron:

```
Installed pieces
  ✓ fabric-api   0.102.0+1.21
  ✓ gooderrails  1.0.1
```

Entra desde Minecraft a la dirección de tu máquina. Listo: tienes un server.

## Qué acaba de pasar

Ahora tienes una carpeta de server Fabric normal, más dos cosas que agregó
W4VE:

```
miserver/
  fabric-server-launch.jar   el server, como lo entrega Fabric
  mods/                      los jars, donde Fabric los espera
  eula.txt                   porque lo aceptaste
  w4ve.toml                  lo que este server debería tener (tuyo para editar)
  w4ve/                      el estado y los logs de W4VE
```

`w4ve.toml` es corto y se entiende:

```toml
[server]
kind     = "server"
mc       = "1.21"
java     = "21"
game_dir = "."
start    = "java -Xms512M -Xmx8192M -jar fabric-server-launch.jar nogui"
restart_policy = "on-failure"

[pieces]
gooderrails = "1.0.1"
fabric-api  = "0.102.0+1.21"
```

## Lo que sigue

- [Cómo funciona](how-it-works.md), para entender lo que acabas de hacer.
- [Tareas de todos los días](everyday.md): actualizar, respaldos, la consola.
