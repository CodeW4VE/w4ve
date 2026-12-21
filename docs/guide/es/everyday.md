# Tareas de todos los días

Recetas cortas. Todas empiezan desde la carpeta de tu server.

Cada comando que cambia algo acepta **`-n`** para mostrar qué haría sin
hacerlo, y **`-y`** para contestar que sí a todo (para scripts).

## Agregar un mod o plugin

```sh
w4ve search worldedit        # encontrar su id
w4ve install worldedit       # bajarlo, con lo que necesite
```

Queda en `mods/` y espera al próximo reinicio. Una versión específica:
`w4ve install worldedit@7.3.6`.

## Actualizar

```sh
w4ve update -n               # qué cambiaría
w4ve update                  # todo a su versión más nueva
w4ve update carpet           # solo uno
w4ve self-update             # el propio W4VE (la versión vieja queda instalada)
```

W4VE se niega a hacer una actualización que junte dos piezas que se sabe que
no funcionan juntas en esas versiones, y te dice cuál pareja y por qué.

## Quitar algo

```sh
w4ve remove gooderrails
```
```
would delete mods/gooderrails-1.0.1.jar
✓ removed gooderrails
```

Borra exactamente lo que instaló. Si la pieza guardaba datos (fotos,
canciones), eso **nunca** se borra: W4VE te dice dónde quedó.

## Reiniciar para cargar lo pendiente

```sh
w4ve status                  # muestra "waits for restart" al lado de las piezas nuevas
w4ve restart                 # guarda, apaga y vuelve a arrancar
```

W4VE no reinicia por su cuenta salvo que se lo pidas. ¿Quieres avisarle a los
jugadores antes? Dilo por la consola y después reinicia.

### Todos los días, cuando no hay nadie

```toml
# w4ve.toml
[schedule]
restart = "05:00"            # o ["05:00", "17:00"]; con la hora de esta máquina
```

A esa hora, si el server está vacío, W4VE lo reinicia. Si hay alguien (un bot
de Carpet cuenta: es la granja de alguien), deja pasar ese día: sin avisos, sin
cuenta regresiva, sin echar a nadie. El próximo reinicio es al día siguiente, o
el que hagas tú. Si W4VE no puede saber quién está (sin RCON, y el server lo
tomó de otro guardián), no adivina: se lo salta.

```sh
w4ve schedule                # las horas, la próxima y qué pasó la última vez
```

## Ver la consola

```sh
w4ve console                 # engancharte a la consola en vivo; soltarla no apaga nada
w4ve logs                    # las últimas líneas de la consola
w4ve logs -f                 # seguirla
w4ve logs --journal          # lo que hizo el guardián: arranques, caídas, reinicios
```

## Apagar

```sh
w4ve stop                    # guarda y apaga Minecraft; el guardián se queda
w4ve stop --guardian         # apaga todo
```

## Respaldar

```sh
w4ve backup                  # qué está cubierto ahora mismo
w4ve backup now --note "antes de 1.21.4"   # foto de todas las configs
w4ve backup now --world      # también el mundo, con PrimeBackup
w4ve backup list
w4ve backup verify           # revisa la huella de cada archivo
w4ve backup restore <id>
```

La foto de las configs es de W4VE. El mundo pasa por
[PrimeBackup](https://docs.w4ve.xyz/es/pieces/primebackup.html), porque el
server tiene que guardar de forma segura mientras se copia; W4VE se lo pide,
no copia el mundo por su cuenta.

## Revisar qué está mal

```sh
w4ve doctor
```

Encuentra dependencias que faltan, dos copias del mismo jar, el Java
equivocado, archivos cambiados a espaldas de W4VE, servicios a los que les
faltan paquetes de Python, e instalaciones que quedaron a medias. **0
problems** es la meta.

Si una instalación se cortó a la mitad (se fue la luz, Ctrl-C en el peor
momento), `w4ve repair` deja todo como estaba antes de empezar. Cada paso se
anota en un diario en disco *antes* de hacerse, por eso se puede.

## Dejarte una nota para el futuro

```sh
w4ve btw "bajé la distancia de visión, lag por la granja en -2000"
```

`w4ve status` muestra la última nota. Una bitácora del server.

## Contestar lo que una pieza necesita

Algunas piezas necesitan saber cosas: una dirección pública, un token de
Discord.

```sh
w4ve configure wavechat-server            # solo lo que falta
w4ve configure wavechat-server --all      # repasar todo otra vez
w4ve configure wavechat-server --show     # qué está puesto; los secretos nunca se muestran
```

Las respuestas van a `w4ve.toml`, con la explicación de la propia pieza como
comentario encima de cada línea. Los secretos van a `w4ve/secrets.json`, que
solo puedes leer tú, y a ningún otro lado.

## Poner en línea la parte web de una pieza

Con Caddy, W4VE escribe el sitio entero:

```sh
w4ve http caddy | sudo tee /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Con nginx escribe los bloques `location`, que van dentro del `server { }` de tu
dirección https:

```sh
w4ve http nginx | sudo tee /etc/nginx/snippets/w4ve.conf >/dev/null
# en ese server { }, agrega la línea:  include snippets/w4ve.conf;
sudo nginx -t && sudo systemctl reload nginx
```

En `conf.d/` no: nginx lee esa carpeta fuera de todo `server { }` y `nginx -t`
rechaza un `location` ahí. W4VE escribe la config; recargar el servidor web
como root es decisión tuya.

## Ver lo que guardan las piezas en disco

```sh
w4ve storage                 # qué tan llena está cada carpeta, contra su tope
w4ve storage --purge         # hacer espacio ya
```

## Unir varios servers

En el server que corre el hub de WaveChat:

```sh
w4ve community invite creativo      # un código, sirve una vez, por 30 minutos
```

En el otro server:

```sh
w4ve join https://chat.example.com W4-7K2P-9QXM
```

Nadie copia a mano un ID, un secreto o una dirección. `w4ve community` lista
los servers y cómo se ven sus líneas en el chat; `w4ve community color
creativo red` cambia el color de la etiqueta `[creativo]`.

## Actualizar W4VE sin apagar el mundo

```sh
w4ve self-update
w4ve run --take-over
```

El guardián nuevo le quita al viejo el server corriendo, con consola y todo.
El proceso del server nunca cambia; los jugadores ni se enteran. `w4ve restart`
no es lo mismo: reinicia Minecraft y se queda con el guardián que tenía.

Las piezas que corren su propio servicio al lado de Minecraft (el hub de
WaveChat, por ejemplo) también pasan, cada una con su consola y sin reiniciar.
Solo un guardián de W4VE 1.0.0 no puede traspasar más de un proceso: lo dice y
no cambia nada. Esa única vez, `w4ve stop --guardian` (con `w4ve stop` solo, el
guardián viejo se queda esperando) y después `w4ve run`: un minuto sin mundo.
