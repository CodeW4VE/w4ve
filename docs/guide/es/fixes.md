# Arreglos, por código

Cuando W4VE reconoce un problema, no se queda en "health check failing". Le
pone un **código** corto, dice qué está mal *en tu máquina* (con tus rutas y
nombres) y te da el arreglo exacto:

```
✗ [HTTP-PERM] your web server cannot walk into /home/ana, so it answers 403 for /v1/media/
    fix: sudo chmod o+x /home/ana   (lets others pass through, not list: your files stay private)
    why: https://docs.w4ve.xyz/guide/w4ve/fixes.html#http-perm
```

El enlace de `why:` cae en esta página, justo en ese código. Cada sección de
abajo dice qué ves, por qué pasa y cómo se arregla.

**Dónde aparecen los códigos:** `w4ve doctor`, `w4ve http check`, el log y el
`/health` del hub de WaveChat, y dentro del juego: cuando el chat de comunidad
está apagado, los ops reciben el código, el arreglo y el enlace a esta página
al entrar. ¿Vas a pedir ayuda? Pega el código:
dice más que una captura.

**Que lo haga doctor:** `w4ve doctor --fix` aplica los arreglos que se pueden
hacer solos sin riesgo, después de preguntarte. El resto te lo deja a ti, con
el comando listo para copiar.

**¿La máquina donde corres doctor no tiene internet?** `w4ve doctor --offline`
se salta los chequeos que le preguntan a tu dirección pública desde afuera.

## HTTP-PERM

**El servidor web no puede leer las carpetas que W4VE le da.**

*Qué ves:* las fotos, canciones o emotes no cargan, y el servidor web responde
`403 Forbidden`.

*Por qué:* Caddy y nginx corren con su propio usuario (`caddy`, `www-data`).
La mayoría de los Linux, Ubuntu 24.04 entre ellos, dejan cada carpeta home
cerrada (`750`), así que ese usuario no puede entrar a `/home/tu/...` y todo
lo que hay adentro responde 403.

*Arreglo:* lo que imprime `doctor`, normalmente:

```sh
sudo chmod o+x /home/tu
```

`o+x` deja que otros usuarios *pasen* por la carpeta camino a los archivos que
sirve W4VE. No les deja listarla ni leer tus otros archivos. `w4ve doctor
--fix` lo puede hacer por ti.

El hub de WaveChat no lo necesita: sus fotos, canciones y emotes pasan por el
hub, el servidor web nunca los lee del disco. Este código es para piezas que
todavía le piden al servidor web que sirva una carpeta directo.

## HTTP-ROUTE

**Una dirección pública no llega adonde debería.**

*Qué ves:* `w4ve http check` o `w4ve doctor` marcan una ruta como `/v2/chat/`
con ✗, con el código que recibió (404, 502...).

*Por qué:* a la configuración del servidor web le falta una ruta, es más vieja
que las piezas que instalaste, o la cambiaste y no la recargaste. Un `502`
quiere decir que la ruta está pero el servicio de atrás no está corriendo.

*Arreglo:* escribe la configuración otra vez y recarga. Con Caddy:

```sh
w4ve http caddy | sudo tee /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Con nginx: `w4ve http nginx | sudo tee /etc/nginx/snippets/w4ve.conf`, agrega
`include snippets/w4ve.conf;` dentro de tu `server { }` y después
`sudo nginx -t && sudo systemctl reload nginx`.
Si es un 502, mira primero el servicio con `w4ve status`.

## HTTP-UNREACHABLE

**La dirección pública no responde nada.**

*Qué ves:* todas las rutas fallan con "no answer".

*Por qué:* el nombre todavía no apunta a esta máquina, los puertos 80 y 443
están cerrados en un firewall, o el servidor web no está corriendo.

*Arreglo:* revisa esas tres cosas, en orden:

```sh
getent hosts chat.ejemplo.com     # ¿da la IP de esta máquina?
sudo ufw allow 80,443/tcp          # si usas ufw (o el panel de firewall de tu proveedor)
sudo systemctl status caddy        # o nginx
```

Un registro DNS recién creado puede tardar unos minutos en funcionar.

## HTTP-CERT

**La dirección pública no tiene un certificado válido.**

*Qué ves:* las rutas fallan con "certificate not valid".

*Por qué:* el juego rechaza un hub cuyo certificado no puede comprobar. Caddy
saca el certificado solo, pero recién cuando el nombre apunta a esta máquina y
el puerto 80 está abierto (así comprueba Let's Encrypt que el nombre es tuyo).

*Arreglo:* arregla el nombre y el puerto (mira
[HTTP-UNREACHABLE](#http-unreachable)) y dale un minuto a Caddy. Si no pudo
sacarlo, `sudo journalctl -u caddy -n 50` dice por qué.

## HTTPS-NEEDED

**Esto necesita una dirección https://.**

*Qué ves:* el chat de comunidad queda apagado y el log del hub dice
`[HTTPS-NEEDED]`.

*Por qué:* el chat de comunidad y el emparejamiento de servers solo hablan con
un hub por HTTPS, para que la sesión de un jugador nunca cruce internet sin
cifrar. Una dirección `http://` o una IP pelada no alcanzan.

*Arreglo:* dale una dirección https:

```sh
w4ve configure wavechat-server --set public_url=https://chat.ejemplo.com
w4ve restart
```

**¿No tienes dominio?** Si la máquina tiene IP pública, un nombre gratis como
`203-0-113-7.sslip.io` ya apunta a `203.0.113.7` (tu IP, con guiones). `w4ve
configure` te ofrece ese nombre solo cuando ve una IP pública: Enter y listo.
Caddy le saca certificado igual que a cualquier otro nombre.

¿No quieres chat de comunidad? Apágalo:

```sh
w4ve configure wavechat-server --set native_chat=no
```

## ADDRESS-PRIVATE

**La dirección pública apunta a una IP privada.**

*Qué ves:* un aviso de que la dirección es privada.

*Por qué:* los jugadores de fuera de tu red no llegan a direcciones `10.x`,
`172.16-31.x` o `192.168.x`. A ti te funciona en tu casa y a nadie más.

*Arreglo:* usa la IP pública de la máquina, o un nombre que apunte a ella (en
un VPS, `w4ve configure` te sugiere uno).

## PAIRING-STALE

**El hub y el mod del server no están enlazados (todavía).**

*Qué ves:* el chat de comunidad queda apagado y el log del hub dice
`[PAIRING-STALE]`.

*Por qué:* W4VE escribe un archivo de emparejamiento para el hub y otro para el
mod del server cuando la pieza se configura con una dirección https. Ese
archivo falta, o se escribió para otra dirección (cambiaste `public_url`
después).

*Arreglo:*

```sh
w4ve configure wavechat-server
w4ve restart
```

## RESTART-NEEDED

**Un cambio espera a que Minecraft se reinicie.**

*Qué ves:* `w4ve status` o `doctor` dicen que una pieza espera un reinicio, por
ejemplo después de cambiar la dirección pública.

*Por qué:* el mod del server lee algunos ajustes solo cuando Minecraft arranca.
W4VE nunca reinicia por su cuenta, así que te espera.

*Arreglo:* cuando les acomode a tus jugadores:

```sh
w4ve restart
```
