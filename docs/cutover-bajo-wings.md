# W4VE bajo wings: el ensayo con el server `plugins` de MineWave

**Fecha:** 7 de diciembre de 2026
**Cómo:** una COPIA del server `plugins` de producción (Paper 1.20.1 + MCDR, 1,3 GB) en el banco del panel nuevo de
Luxius (`luxius-panel2`): wings 1.12.3 real, sin root, con podman. Imagen `luxius/w4ve:dev` (Python 3.12 + Temurin 21 +
las dependencias que trae MCDR, **sin** el paquete `mcdreforged`) y un egg «W4VE» cuyo arranque es
`w4ve init` (la primera vez, adopta la carpeta de MCDR) + `exec w4ve run --here`.
**Para:** lo único que agosto no había probado ([cutover-del-mirror](cutover-del-mirror.md)): wings. TTY, la señal de
apagado, la consola del panel.

## El resultado

| | |
| --- | --- |
| Paper con sus plugins (Axiom, FAWE, VoxelSniper, spark) | arranca en 10 s |
| Prender y apagar desde el panel | apaga en **1–2 s**, guarda el mundo ("All dimensions are saved"), sale con código 0 |
| `!!help`, `!!pb …` escritos en la **consola del panel** | los atienden los plugins |
| **PrimeBackup 1.13.1** | `!!pb make` (backup real, 1,2 s, +10 MiB), `!!pb list` con páginas, `!!pb show`; sus 5 tareas programadas registradas |
| MultiRconAPI 2.0.1, ChatBridge, joinMOTD++, Online, Translate | cargan |
| Here.py, SimpleOP.py | fallan con `add_help_message`: **igual que bajo MCDR** (API que MCDR quitó). No es regresión |

## Lo que se rompió, y qué lo destapó

Cada línea, un plugin real negándose. Todo arreglado y con su prueba (`tests/test_rcon_internals.py`,
`tests/test_logger_logging_surface.py`): 880 → 896 pruebas en verde.

| Qué faltaba | Quién lo destapó |
| --- | --- |
| `w4ve run` se iba a segundo plano: wings le da TTY al contenedor | el contenedor salía y wings lo daba por caído → `--here` en el egg |
| «Run it now?» al terminar `run`, esperando una tecla para siempre | apagar desde el panel dejaba el contenedor vivo → `run` en `NOT_OFFERED` |
| La consola de `run` mandaba `!!x` a Minecraft | `!!pb` desde el panel: "Unknown command" → misma regla que el `send` del socket |
| `RconConnection.command_lock` y `.socket` | MultiRconAPI 2.0.1 (agosto midió la 1.0.0) |
| `server.logger` sin `setLevel`/`isEnabledFor`/handlers | PrimeBackup 1.13.1 (agosto midió la 1.9.5) |
| Campos `Duration` (subclase de `str`) no se construían | el scheduler de PrimeBackup: `'str' has no attribute 'value'` |
| `Optional[X]` no se coercionaba | `interval: Optional[Duration]` |
| `requires(lambda: …)` sin argumentos recibía uno | todo `!!pb`: TypeError |
| `SimpleCommandBuilder.arg()` devolvía el builder | `.suggests(...)` encadenado → `NodeDefinition` |
| Nodos sin `get_children`/`has_children`/`precondition` | PrimeBackup recorre su árbol |
| `List[re.Pattern]` quedaba como lista de textos | `saved_world_regex`: `pattern.fullmatch` sobre un str |
| `RTextMCDRTranslation.translation_key` | `!!pb list/show` |
| `RTextList` sin header (`set_color` de toda la lista) | `!!pb list` |

## Lo que hay que saber antes de hacerlo en producción

- ⚠️ **El banco alcanza 172.18.0.1.** La copia se conectó al hub de ChatBridge REAL con las credenciales del `plugins`
  real y mandó "plugins has started up" al puente (5 veces). Antes de prender una copia: desactivar ChatBridge y todo
  lo que se conecte a algo. En producción no aplica (ES el server real), pero el ensayo sí.
- La imagen tiene que traer lo que MCDR trae de fábrica (`parse`, `requests`, `ruamel.yaml`…): hay plugins que lo usan
  sin declararlo (Online pide `parse`; Translate y joinMOTD++, `requests`).
- `PYTHON_PACKAGES` del server se sigue instalando al arrancar, como en la imagen MCDR.
- `w4ve init` copia el `start_command` de MCDR tal cual: la mitigación de Java4Shell (`-XX:-UseBASE64Intrinsics`)
  sobrevive sola.
- Volver atrás sigue siendo arrancar MCDR otra vez (egg MCDR + imagen MCDR): W4VE no movió ningún archivo suyo.

## 8-dic: repetido con el `plugins` de ese día (`mw_perm_sync`)

El 8-dic el `plugins` real sumó `mw_perm_sync.py` (sube a helper a los Monkeys de Discord y baja a quien dejó de
serlo). En la copia, con su `members.json` y su `permission.yml` reales:

| | |
| --- | --- |
| `mw_perm_sync` | **fallaba**: `server._mcdr_server.permission_manager.get_permission_group_list` es una interna privada de MCDR (no hay API pública para listar un nivel). Subía y nunca bajaba, con traceback cada 30 s. Arreglado en `281176f` (`_mcdr_server.permission_manager` imitado, el resto del núcleo de MCDR no). Probado: `PruebaBanco -> helper, AugmentMendo -> user` escrito en `permission.yml` |
| `!!pb make` con los niveles nuevos de PB (make 1, back 2, delete 3) | backup #15 en 1,4 s |
| `command_lock` de MultiRconAPI | ya arreglado el 7-dic; el traceback que queda en `w4ve/logs/guardian.log` es de las 15:55 del 7-dic, no de hoy |

Imágenes reconstruidas con `281176f`: banco (podman) y `luxius/w4ve:mcdr` del docker de producción; las anteriores
quedan como `*-antes-281176f`.
