# Cuando algo falla

**Primero, siempre:** `w4ve doctor`. Casi todo lo de abajo ya te lo dice, con
el comando que lo arregla en la línea después de `Next step:`.

**¿Te salió un código entre corchetes**, como `[HTTP-PERM]` o `[HTTPS-NEEDED]`?
Cada uno tiene su sección en [Arreglos, por código](fixes.md), y la línea
`why:` de abajo enlaza directo ahí. `w4ve doctor --fix` te aplica los que no
tienen riesgo.

**¿Fotos, canciones o el chat de comunidad no andan desde afuera?**
`w4ve http check` le pregunta a cada ruta pública igual que el juego de un
jugador y te dice cuál falla y por qué.

## "there is no server in this folder"

Estás en otra carpeta que la de tu server. W4VE te dice dónde está el tuyo:

```
✗ there is no server in this folder
  Yours is in /home/tu/miserver
```

Haz `cd` ahí, o pon `W4VE_SERVER=/home/tu/miserver`.

## "w4ve: command not found" después de instalar

`~/.local/bin` no está en tu PATH. Agrega esta línea a `~/.bashrc` (o al
archivo de tu shell) y abre una terminal nueva:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

## El server no arranca

1. `w4ve logs` muestra las últimas líneas de la consola. La razón de verdad
   suele estar en el último `ERROR` o en las últimas líneas antes de que se
   detuviera.
2. `w4ve doctor` agarra a los sospechosos de siempre: la versión equivocada
   de Java, un mod para otra versión de Minecraft, una dependencia que falta,
   dos copias de un mod.
3. ¿Sacaste un mod de `mods/` a mano y el server anda bien sin él? Corre
   `w4ve adopt` para que W4VE anote la nueva realidad.

Si se cayó tres veces en diez minutos, el guardián deja de intentar a
propósito: `w4ve logs --journal` muestra las caídas. Arregla la causa y
después `w4ve run` otra vez.

## "waits for restart" no se quita nunca

Las piezas nuevas se cargan cuando arranca Minecraft. W4VE no reinicia solo
(solo a la hora de tu `[schedule]`, si no hay nadie), así que te esperan:
`w4ve restart` cuando le convenga a tus jugadores.

## Java está mal o no está

`doctor` compara el Java de tu PATH con el de `w4ve.toml`. Minecraft 1.21
necesita Java 21; 26.x necesita Java 25. Instala el correcto, o apunta `start`
en `w4ve.toml` hacia él:

```toml
start = "/usr/lib/jvm/java-21/bin/java -Xmx8G -jar fabric-server-launch.jar nogui"
```

## Una instalación se cortó

Se fue la luz, se cayó el SSH, Ctrl-C en el peor momento: `doctor` lo avisa,
y

```sh
w4ve repair
```

deja exactamente lo que había antes de que empezara la instalación.

## Un archivo "cambió a espaldas de W4VE"

Alguien (quizás tú) cambió un jar a mano. W4VE lo notó porque la huella ya no
coincide con la que anotó. Si el cambio fue a propósito, `w4ve adopt` lo
acepta. Si no, `w4ve sync` vuelve a poner lo que dice `w4ve.toml`.

## Un servicio (como el hub de WaveChat) no arranca

```sh
w4ve doctor          # paquetes de Python que faltan, preguntas sin contestar
w4ve status          # si el servicio está arriba, y desde cuándo
w4ve logs --journal  # lo que vio el guardián al arrancarlo
```

Un servicio con un secreto sin contestar (un token) no se arranca, a
propósito: `w4ve configure <pieza>` lo contesta.

## Un plugin de MCDR no carga

`w4ve plugins` te dice por qué sin cargar nada. Dos tipos de falla se dicen
distinto, porque son problemas distintos:

- **Un nombre que W4VE todavía no trae**: es un hueco de W4VE, y te dice cuál
  nombre. Repórtalo.
- **Un paquete de pip que el plugin necesita**: también faltaría bajo MCDR.
  `w4ve plugins` imprime la línea exacta de `pip install`.

## El mundo no se guardó

`w4ve stop` le pide a Minecraft que guarde y espera hasta 90 segundos antes
de forzar nada. Si ves un apagado forzado en `w4ve logs --journal`, el server
estaba congelado. Revisa en `w4ve logs` qué estaba haciendo, y usa
PrimeBackup (`w4ve backup now --world`) antes de probar cosas riesgosas.

## Ver el error completo

Un error inesperado se guarda en `w4ve/logs/`. Para ver el detalle en
pantalla:

```sh
W4VE_DEBUG=1 w4ve <el comando que falló>
```

## Dónde preguntar

Primero arma un reporte: te ahorra el ida y vuelta de "mándame tu doctor,
ahora tus logs, ahora tu config".

```sh
w4ve doctor --report
```

Escribe un solo archivo (`w4ve-report-<server>-<fecha>.txt`) con lo que dicen
doctor y status, tu `w4ve.toml`, la versión de Java y las últimas líneas de
cada log. Los tokens y secretos, las IPs de tus jugadores y lo que dijeron en el
chat van tapados, `secrets.json` nunca entra, y no se manda nada a ningún lado.
Léelo y después adjúntalo.

- Preguntas: el [Discord de MineWave](https://discord.gg/keyy8As).
- Bugs: [issues en CodeW4VE/w4ve](https://github.com/CodeW4VE/w4ve/issues),
  con el reporte de `w4ve doctor --report` y la salida con `W4VE_DEBUG=1`.
