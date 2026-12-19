# Si vienes de MCDReforged

Si hoy tu server corre con [MCDReforged](https://mcdreforged.com), W4VE puede
tomar su lugar **y seguir corriendo tus plugins de MCDR**, sin MCDR
instalado. Y si te arrepientes, puedes volver.

## Lo que se queda igual

- **Tus plugins.** Los plugins `.py`, en carpeta, `.mcdr` y `.pyz` cargan
  bajo W4VE. En MineWave cargan y funcionan 13 de 13: respaldos, `!!help`,
  recargas, eventos entre plugins.
- **Tus permisos.** El `permission.yml` de MCDR se lee tal cual.
- **Tus archivos.** El mundo, las configs y las carpetas de plugins se quedan
  donde están.

**Un plugin que falla bajo MCDR falla igual bajo W4VE.** En la prueba de
MineWave, el único plugin que no cargó dio exactamente el mismo error en los
dos, porque usaba algo que MCDR quitó hace años. Eso no es un paso para
atrás.

## Paso 1: pregunta antes de mover nada

Córrelo **mientras MCDR sigue siendo lo que corre**. No necesita `w4ve.toml`:

```sh
cd tu-server-mcdr
w4ve plugins
```

Lee cada plugin **sin correrlo** y te dice: versiones, el orden que obligan
las dependencias, dos copias del mismo plugin, una dependencia que nadie
instaló, un respaldo que no es plugin, un archivo que no se puede leer.

Encuentra el Python propio del server (`venv/`, `.venv/`) y le pregunta a
*ese* qué tiene instalado, porque MCDR vive en un entorno virtual y
preguntarle al Python del sistema diría que falta todo. Si un plugin
necesita un paquete de pip, imprime la línea exacta de `pip install`. Nunca
instala nada por su cuenta.

## Paso 2: ensaya

```sh
w4ve migrate mcdr inspect --load
```

Esto carga los plugins **de verdad, contra nada**: sin server, sin mundo. Si
algo falla aquí que no falle también bajo MCDR, para y pregunta.

## Paso 3: mira el plan

```sh
w4ve migrate mcdr plan
```

Cada paso de la mudanza, **y el camino de vuelta**, antes de que pase nada.

## Paso 4: muda

1. Haz un respaldo del mundo con lo que ya tengas (`!!qb make antes-de-w4ve`
   o `!!pb make`).
2. Apaga MCDR.
3. Pásale el server a W4VE, arráncalo y revisa que todo llegó:

   ```sh
   w4ve migrate mcdr cutover
   w4ve run
   w4ve migrate mcdr verify
   ```

El guardián arranca Minecraft *y* tus plugins. Los comandos `!!` funcionan
como antes. Déjalo correr unos días: el camino de vuelta sigue abierto todo
ese tiempo, y `w4ve migrate mcdr status` siempre dice en qué va la mudanza.

## ¿Te arrepentiste?

```sh
w4ve stop --guardian
w4ve migrate mcdr rollback
```

Arranca MCDR otra vez. En el ensayo de MineWave, MCDR hasta listó el respaldo
que W4VE había hecho mientras tanto.

## La parte que no es un plugin

Algunos setups de MCDR corren programas extra que importan MCDR sin ser
plugins (el daemon de ChatBridge es el clásico). W4VE trae un paquetito de
compatibilidad para esos, así no tienes que instalar MCDR entero por una sola
clase. Un servicio marcado con `mcdr = true` en `w4ve.toml` lo recibe solo.

## Corriendo dentro de un panel (Pterodactyl)

En un panel, el proceso principal del contenedor tiene que terminar cuando
termina Minecraft, como hace MCDR. Arranca W4VE con:

```sh
w4ve run --exit-with-server
```

Los informes completos de la mudanza real, cada paso como pasó, están en
[cutover-del-mirror.md](../../cutover-del-mirror.md) y
[ensayo-de-cutover.md](../../ensayo-de-cutover.md).
