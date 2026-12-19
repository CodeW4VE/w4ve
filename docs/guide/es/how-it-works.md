# Cómo funciona W4VE

Cinco ideas explican todo W4VE. Ninguna necesita código para entenderse.

![El modelo](../img/the-model.svg)

## 1. Todo es una pieza

Una **pieza** es cualquier cosa que le puedes agregar a un server: un mod de
Fabric, un plugin de MCDR, una librería, o algo más grande que un archivo (un
mod más un programa que corre al lado del juego, como el hub de WaveChat).

Cada pieza tiene un **id** (`carpet`, `shapeboard`, `fabric-api`) y W4VE sabe,
de cada una:

- qué archivo bajar para **tu** versión de Minecraft;
- qué más necesita (`requires fabric-api`), y lo trae;
- con qué no se lleva bien, y en qué versiones;
- dónde va (`mods/`, `plugins/`, una carpeta de servicio).

## 2. El catálogo es la vitrina

El **catálogo** es la lista de todas las piezas que conoce W4VE. Es público,
vive en [CodeW4VE/registry](https://github.com/CodeW4VE/registry), y es lo que
recorres en [docs.w4ve.xyz](https://docs.w4ve.xyz/es/pieces/).

```sh
w4ve search map          # buscar piezas
w4ve info bluemap        # todo sobre una
w4ve profiles            # paquetes armados: "survival técnico" en un comando
```

Un **perfil** es una lista del súper. `w4ve install --profile
technical-survival` instala doce piezas pensadas para ir juntas.

## 3. Dos archivos: lo que quieres y lo que tienes

Este es el corazón de todo.

```
w4ve.toml         lo editas tú. Dice lo que el server DEBERÍA tener.
w4ve/state.json   lo escribe W4VE. Dice lo que el server TIENE DE VERDAD.
```

Como una receta y el queque. `w4ve.toml` es la receta. `w4ve sync` hornea:
deja la carpeta igual a la receta, bajando lo que falta y quitando lo que
sacaste de la lista.

```toml
[pieces]
fabric-api = "0.102.0+1.21"   # exactamente esta versión
shapeboard = "1.6.0"
primebackup = "*"             # la más nueva que haya
```

Puedes editar `w4ve.toml` a mano, o dejar que `w4ve install` y `w4ve update`
lo editen por ti. De las dos formas se respetan tus comentarios y el orden:
es un archivo para personas.

**¿Y los mods que agregas a mano?** Tira un jar en `mods/` y corre
`w4ve adopt`: W4VE lee el manifiesto del propio jar (no su nombre, los nombres
de archivo mienten) y lo anota. W4VE nunca borra un archivo que no instaló.

## 4. El guardián cuida el server

`w4ve run` arranca el **guardián**, un programita que:

- arranca Minecraft con el comando de `w4ve.toml`;
- sabe la diferencia entre **vivo** y **listo**: un server generando un mundo
  está vivo pero no listo, y eso no es una caída;
- lo vuelve a levantar cuando se cae, pero se rinde después de tres caídas en
  diez minutos en vez de quedar en un ciclo;
- **guarda antes de apagar**, siempre, y solo fuerza el apagado si el server
  se niega por 90 segundos;
- arranca y vigila los **servicios** que traen las piezas (un mapa web, un
  puente, un hub), y también los levanta si se caen;
- corre los **plugins**: los de W4VE, y los tuyos de MCDReforged.

Dos cosas que promete:

- **Matar al guardián nunca mata el server.** Lo vuelves a arrancar y
  encuentra el server corriendo y lo adopta.
- **Nunca reinicia tu server por su cuenta** porque se instaló algo. Te dice
  que hay un reinicio pendiente y te deja elegir cuándo, así nadie sale
  volando en medio de una raid.

## 5. Las piezas grandes son paquetes

Algunas piezas no caben en un solo jar. El hub de WaveChat es un mod *y* un
servicio web *y* una carpeta de fotos *y* una ruta en tu servidor web. Para
esas existe el **paquete `.w4ve`**: un zip que lleva todas las mitades, y dice
qué es cada una:

| Un paquete puede traer | Ejemplo |
| --- | --- |
| jars, para cada versión de Minecraft | ShapeBoard trae 13 en un paquete; la instalación elige el tuyo |
| un **servicio** (un programa al lado del juego) | el hub de WaveChat; el guardián lo vigila |
| **preguntas** para hacerte | "¿cuál es tu dirección pública?", "¿tu token de Discord?" |
| una **ruta web** | `w4ve http` escribe la config de nginx o Caddy |
| **almacenamiento** con tope | "fotos 7 días, máximo 1 GB" |
| un **temporizador** | "revisar cada minuto", vigilado por el guardián, no por cron |
| los jars que bajan los **jugadores** | con un `latest.json` para que el mod se actualice solo |

**Un paquete no puede correr código al instalarse.** Pone archivos y declara
procesos. "Instala esta pieza" nunca significa "corre el script de un
desconocido".

Cuando una pieza pide un canal de Discord, nunca te pide pegar un ID: le das
el token y te lista tus canales por nombre.

## Varios servers, una comunidad

Con el hub de WaveChat en un server, los demás se unen con un código, como
una invitación de Discord. Los mensajes privados, el álbum y el chat entre
servers funcionan entonces en todos. Mira
[Tareas de todos los días](everyday.md#unir-varios-servers).

## Lo que no es

- **No es un panel de hosting.** Corre en la máquina, con tu usuario. También
  cabe dentro de un contenedor de Pterodactyl (`w4ve run --exit-with-server`).
- **No es un editor de mundos.** Nunca toca los archivos del mundo; los
  respaldos del mundo pasan por PrimeBackup, el motor propio del server.
- **No hace magia con Bukkit.** En Paper arranca y apaga el server bien, pero
  el catálogo es de mods de Fabric y plugins de MCDR.
