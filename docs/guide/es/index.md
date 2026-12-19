# Guía de W4VE

**W4VE** (Ware 4 Vanilla Experience) instala, corre y cuida un server de
Minecraft con Fabric por ti.

Piénsalo como dos cosas en una:

- **Una tienda de apps para tu server.** `w4ve install carpet` baja Carpet,
  elige el jar de tu versión de Minecraft, trae Fabric API porque Carpet lo
  necesita, y pone todo en `mods/`.
- **Un cuidador.** `w4ve run` arranca el server, lo vigila, lo vuelve a
  levantar si se cae, guarda antes de apagar, y corre los programas extra que
  algunos mods necesitan al lado del juego (un mapa web, un puente con
  Discord, el hub de WaveChat).

Tu mundo, tus jars y tus configs siguen siendo **archivos normales**. Si
mañana dejas de usar W4VE, el server igual arranca con Java a secas.

## ¿Es para mí?

| Tú... | W4VE |
| --- | --- |
| tienes un server Fabric en un VPS o en tu propia máquina Linux | sí, es exactamente para eso |
| usas MCDReforged hoy | sí: tus plugins de MCDR siguen funcionando, sin MCDR |
| juegas en un hosting compartido (Aternos, Shockbyte...) | no: esos no dejan correr programas |
| usas Paper/Spigot con plugins de Bukkit | a medias: corre el server, pero el catálogo es de Fabric |
| estás en Windows | dentro de WSL, una VM con Linux o un contenedor |

## Tres comandos

```sh
curl -fsSL https://github.com/CodeW4VE/w4ve/releases/latest/download/get.sh | sh
cd mi-server          # un server que ya tienes, o una carpeta vacía
w4ve init             # primero mira, te muestra el plan, y después lo arma
w4ve run              # arranca el server y lo cuida
```

`w4ve init` nunca mueve ni borra un archivo. Te dice qué encontró y qué va a
hacer *antes* de hacerlo.

## Las páginas

1. [Tu primer server](first-server.md): un tutorial, de una carpeta vacía a
   un server corriendo con mods, con lo que vas a ver en cada paso.
2. [Cómo funciona](how-it-works.md): las ideas detrás, con dibujos: piezas,
   el catálogo, los dos archivos, el guardián.
3. [Tareas de todos los días](everyday.md): instalar, actualizar, respaldar,
   reiniciar, leer la consola, arreglar cosas.
4. [Si vienes de MCDReforged](from-mcdr.md): mudar un server de MCDR, y
   volver si te arrepientes.
5. [Referencia](../reference.md) (en inglés): cada comando, `w4ve.toml`,
   variables, y las reglas que W4VE promete cumplir.
6. [Cuando algo falla](troubleshooting.md): los problemas según lo que ves.

¿Quieres hacer tu propia pieza? Mira
[Hacer una pieza](../../hacer-una-pieza.md).
