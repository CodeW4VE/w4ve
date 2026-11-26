"""One small terminal vocabulary for the CLI, bootstrap and guardian.

Standard library only. Decisions use the stream being written, never stdin.
Machine documents bypass layout; NO_COLOR (even empty) disables all escapes.
"""
import os
import re
import shutil
import textwrap
import sys
import threading

ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
WAVE = ((5, 9, 0, 0), (2, 13, 0, 0), (1, 8, 14, 3), (0, 8, 16, 1),
        (0, 8, 0, 0), (0, 9, 0, 0), (0, 11, 17, 2), (1, 18, 0, 0), (2, 16, 0, 0))


class Palette:
    title = '38;5;117'
    ok = '32'
    warn = '33'
    bad = '31'
    dim = '90'
    question = '1;37'
    wave_rgb = ((140, 214, 250), (128, 206, 248), (116, 198, 246),
                (104, 190, 244), (92, 180, 242), (80, 170, 240),
                (68, 160, 236), (58, 150, 232), (50, 140, 228))
    wave_256 = (117, 117, 117, 117, 75, 75, 75, 33, 33)
    wait = '33'
    symbols = {'ok': ('✓', 'ok'), 'warn': ('⚠', '!!'), 'bad': ('✗', 'xx'),
               'step': ('›', '>'), 'next': ('→', '->'), 'wait': ('…', '..')}


def plain(text):
    return ANSI.sub('', str(text)).replace('\x1b', '').replace('\u2014', ',')


# The person's language, from the system (LANG=es_CR.UTF-8 -> Spanish) or
# W4VE_LANG=en|es. The catalog maps the English text, as the code writes it,
# to Spanish; `{}` stands for whatever the code put there (a path, a version).
# Anything missing stays in English, so a new message is never broken, only
# untranslated. Commands (`w4ve run`) are never translated. Plain technical
# Spanish with t\u00fa, like docs.w4ve.xyz.
SPANISH = {
    # installer
    'What do you want to do?': '\u00bfQu\u00e9 quieres hacer?',
    '  1) Create a new server': '  1) Crear un server nuevo',
    '     A Fabric server ready to play. I ask for the version and the folder.':
        '     Un server Fabric listo para jugar. Te pregunto la versi\u00f3n y la carpeta.',
    '  2) Use a server I already have': '  2) Usar un server que ya tengo',
    '     I look at the folder you give me and show the plan. Nothing changes without your yes.':
        '     Miro la carpeta que me digas y te muestro el plan. Nada cambia sin tu s\u00ed.',
    '  3) Nothing for now': '  3) Nada por ahora',
    '     Later: {}': '     Despu\u00e9s: {}',
    # the same menu, next to the wave (4-nov)
    '1) Create a new server': '1) Crear un server nuevo',
    '   A Fabric server ready to play. I ask for the version and the folder.':
        '   Un server Fabric listo para jugar. Te pregunto la versi\u00f3n y la carpeta.',
    '2) Use a server I already have': '2) Usar un server que ya tengo',
    '   I look at the folder you give me and show the plan. Nothing changes without your yes.':
        '   Miro la carpeta que me digas y te muestro el plan. Nada cambia sin tu s\u00ed.',
    '3) Nothing for now': '3) Nada por ahora',
    '   Later: {}': '   Despu\u00e9s: {}',
    'New terminals find `w4ve` by themselves. To use it in this one too:':
        'Las terminales nuevas ya encuentran `w4ve`. Para usarlo tambi\u00e9n en esta:',
    'Run it now?': '¿Lo corro ahora?',
    'Enter runs the next step · / lists commands · Tab completes · /btw leaves a note · Esc or Ctrl+D leaves':
        'Enter corre el siguiente paso · / lista los comandos · Tab completa · /btw deja una nota · Esc o Ctrl+D sale',
    'bye': 'chao',
    'Notes': 'Notas',
    'answer them now?': '¿las contestamos ahora?',
    '  (/btw in the console adds one)': '  (/btw en la consola agrega una)',
    '{} noted in w4ve/notes.md': '{} anotado en w4ve/notes.md',
    '  Everything is running; nothing to do. `/` lists what you can do.':
        '  Todo está andando; no hay nada pendiente. `/` muestra lo que puedes hacer.',
    'required': 'obligatoria',
    'optional, Enter skips it': 'opcional, Enter la salta',
    'Getting the Discord token (two minutes, once)': 'Cómo sacar el token de Discord (dos minutos, una vez)',
    '  1. https://discord.com/developers/applications  ->  New Application':
        '  1. https://discord.com/developers/applications  ->  New Application',
    '  2. Bot tab  ->  Reset Token  ->  copy it': '  2. Pestaña Bot  ->  Reset Token  ->  cópialo',
    '  3. Bot tab  ->  Message Content Intent  ->  ON': '  3. Pestaña Bot  ->  Message Content Intent  ->  ON',
    '     (without that last one the bridge sees empty messages)': '     (sin eso último el puente ve los mensajes vacíos)',
    '  4. paste it here when asked': '  4. pégalo aquí cuando te lo pida',
    '  e.g. {}': '  p. ej. {}',
    '  {} and {} more': '  {} y {} más',
    'Everything is running.': 'Todo está andando.',
    '  Players connect to {}': '  Los jugadores se conectan a {}',
    # 4-nov, noche: lo nuevo del camino, las teclas y el instalador
    "  Players connect to this machine's public address, port {} (the one mapped to this container).":
        '  Los jugadores se conectan a la dirección pública de esta máquina, puerto {} (el que apunta a este contenedor).',
    '  Another server in the same chat: `w4ve community invite <name>` here, then `w4ve join` there.':
        '  ¿Otro server en el mismo chat? `w4ve community invite <nombre>` aquí y `w4ve join` allá.',
    'Minecraft is ready on port {}.': 'Minecraft está listo en el puerto {}.',
    "  It runs in a container: players use this machine's public address and the port mapped to it.":
        '  Corre en un contenedor: los jugadores usan la dirección pública de esta máquina y el puerto que apunta aquí.',
    '  That address works on this network; from the internet, players use your public address.':
        '  Esa dirección sirve en esta red; desde internet, los jugadores usan tu dirección pública.',
    'Nothing installed yet. `w4ve search <text>` finds a piece, `w4ve install <piece>` adds it.':
        'Todavía no hay nada instalado. `w4ve search <texto>` busca una pieza y `w4ve install <pieza>` la agrega.',
    'there is no server in this folder': 'en esta carpeta no hay un server',
    '  Yours is in {}': '  El tuyo está en {}',
    '  Yours are in: {}': '  Los tuyos están en: {}',
    'port {} is already in use, maybe by another server on this machine; change server-port in server.properties or stop the other one':
        'el puerto {} ya está en uso, quizás por otro server en esta máquina; cambia server-port en server.properties o apaga el otro',
    '{} could not be prepared: {}': 'no se pudo preparar {}: {}',
    '  Nothing was changed; the service keeps the environment it had.':
        '  No se cambió nada; el servicio sigue con el entorno que tenía.',
    '{} needs its own Python environment: a few packages, about a minute.':
        '{} necesita su propio entorno de Python: unos pocos paquetes, como un minuto.',
    'Prepare it now?': '¿Lo preparo ahora?',
    'Prepare them now?': '¿Los preparo ahora?',
    '    nothing changed': '    no se cambió nada',
    '{} {}: its Python environment is ready': '{} {}: su entorno de Python está listo',
    '{} The {} mod on this server and its service are linked; it takes effect the next time Minecraft starts.':
        '{} El mod de {} de este server y su servicio quedaron enlazados; se activa la próxima vez que arranque Minecraft.',
    'Stopped. Nothing else was changed.': 'Me detuve aquí. No se cambió nada más.',
    '  (back)': '  (atrás)',
    'Enter answers · Tab completes · ↑↓ go through the options · Esc goes back':
        'Enter responde · Tab completa · ↑↓ recorren las opciones · Esc vuelve atrás',
    'Waiting for everything to finish starting': 'Esperando a que todo termine de arrancar',
    'Saving and stopping Minecraft': 'Guardando y apagando Minecraft',
    '{} {} started': '{} {} arrancó',
    'the catalog is unreachable right now; carrying on without it':
        'el catálogo no responde ahora; sigo sin él',
    '  Every file and route: add --dry-run': '  Cada archivo y ruta: agrega --dry-run',
    'waiting for a Minecraft restart': 'espera un reinicio de Minecraft',
    'running, health check failing': 'corriendo, pero su chequeo falla',
    'W4VE is installed; nothing else was changed. `w4ve init` starts from here.':
        'W4VE quedó instalado; no se cambió nada más. `w4ve init` sigue desde aquí.',
    'W4VE is not running here yet': 'W4VE todavía no está corriendo aquí',
    'Choose 1, 2 or 3; that option does not exist.': 'Elige 1, 2 o 3; esa opci\u00f3n no existe.',
    'Server folder': 'Carpeta del server',
    'Any path; it is created if it does not exist.': 'Cualquier ruta; si no existe, la creo.',
    'Running: {}': 'Ejecutando: {}',
    'W4VE installed': 'W4VE instalado',
    'W4VE installed: {}': 'W4VE instalado: {}',
    'Installing W4VE': 'Instalando W4VE',
    'Activating the command': 'Activando el comando',
    'PATH saved for future shells. For this shell, run: {}':
        'PATH guardado para las terminales nuevas. En esta, ejecuta: {}',
    'Available immediately by its full path: {}': 'Ya se puede usar con la ruta completa: {}',
    # shared vocabulary
    'Next step:': 'Siguiente paso:',
    'empty': 'vac\u00edo',
    'yes': 's\u00ed',
    '1) Yes   2) No': '1) S\u00ed   2) No',
    'choose 1 (yes) or 2 (no); this answer was not understood':
        'elige 1 (s\u00ed) o 2 (no); no entend\u00ed esa respuesta',
    'interrupted': 'interrumpido',
    'Status': 'Estado',
    'running': 'corriendo',
    'stopped': 'apagado',
    # plain `w4ve`
    'No server here yet.': 'Todav\u00eda no hay un server aqu\u00ed.',
    'a new Fabric server, step by step': 'un server Fabric nuevo, paso a paso',
    'use a server you already have; shows the plan first': 'usar un server que ya tienes; primero muestra el plan',
    'every command': 'todos los comandos',
    'Once it exists, `w4ve run` starts it and `w4ve` shows how it is doing.':
        'Cuando exista, `w4ve run` lo arranca y `w4ve` muestra c\u00f3mo va.',
    # init
    'Looking at {}': 'Revisando {}',
    '  no Minecraft server here yet': '  todav\u00eda no hay un server de Minecraft aqu\u00ed',
    'Make a new Fabric server here?': '\u00bfCreo un server Fabric nuevo aqu\u00ed?',
    '1) Minecraft 1.21.1 (recommended)': '1) Minecraft 1.21.1 (recomendado)',
    'Minecraft version or number': 'Versi\u00f3n de Minecraft o n\u00famero',
    'choose 1, 2, or write a version such as 1.21.1': 'elige 1, 2 o escribe una versi\u00f3n como 1.21.1',
    'Plan': 'Plan',
    '  write w4ve.toml: Minecraft {}, game in {}': '  escribir w4ve.toml: Minecraft {}, juego en {}',
    '  download the Fabric server launcher for Minecraft {} into {}':
        '  bajar el lanzador del server Fabric para Minecraft {} en {}',
    '  start it with {} GB of memory (--memory changes it)':
        '  arrancarlo con {} GB de memoria (--memory lo cambia)',
    '  write eula.txt, only if you accept the Minecraft EULA':
        '  escribir eula.txt, solo si aceptas el EULA de Minecraft',
    '  nothing is moved or deleted': '  no se mueve ni se borra nada',
    'Go ahead?': '\u00bfSigo?',
    'nothing was written': 'no se escribi\u00f3 nada',
    'Minecraft needs you to accept its EULA: {}': 'Minecraft necesita que aceptes su EULA: {}',
    'Do you accept the Minecraft EULA? Type yes or no': '\u00bfAceptas el EULA de Minecraft? Escribe s\u00ed o no',
    'An explicit yes is needed to create your server.': 'Para crear el server hace falta un s\u00ed expl\u00edcito.',
    'EULA not accepted. Enter does not accept it; type yes to accept or no to cancel.':
        'EULA no aceptado. Enter no lo acepta; escribe s\u00ed para aceptar o no para cancelar.',
    'Finding Fabric for Minecraft {}': 'Buscando Fabric para Minecraft {}',
    'Downloading Fabric for Minecraft {}': 'Bajando Fabric para Minecraft {}',
    'Saving server configuration': 'Guardando la configuraci\u00f3n del server',
    '{} Fabric loader {} for Minecraft {}, in {}': '{} Fabric loader {} para Minecraft {}, en {}',
    '{} wrote {}': '{} escrito {}',
    'Server configuration saved': 'Configuraci\u00f3n del server guardada',
    # run
    'Starting the guardian in the background': 'Arrancando el guardi\u00e1n en segundo plano',
    'Starting the guardian': 'Arrancando el guardi\u00e1n',
    'Starting Minecraft': 'Arrancando Minecraft',
    'Minecraft is ready. Connect to {}': 'Minecraft est\u00e1 listo. Con\u00e9ctate a {}',
    'For a container or remote server, use the host/public address and its mapped port.':
        'En un contenedor o un server remoto, usa la direcci\u00f3n p\u00fablica del host y su puerto mapeado.',
    'Ctrl+C saves and stops the server.': 'Ctrl+C guarda y apaga el server.',
    'Minecraft is ready for players': 'Minecraft est\u00e1 listo para jugar',
    '`w4ve console` opens the console; `w4ve stop --guardian` turns everything off. Guardian output: {}':
        '`w4ve console` abre la consola; `w4ve stop --guardian` apaga todo. Salida del guardi\u00e1n: {}',
    'Stopped waiting; Minecraft keeps starting in the background.':
        'Dej\u00e9 de esperar; Minecraft sigue arrancando en segundo plano.',
    'Minecraft stopped while starting': 'Minecraft se apag\u00f3 mientras arrancaba',
    '{} W4VE is already watching this server.': '{} W4VE ya est\u00e1 cuidando este server.',
    'Saving and stopping everything': 'Guardando y apagando todo',
    '{} Server and guardian stopped': '{} Server y guardi\u00e1n apagados',
    'Guardian stopped': 'Guardi\u00e1n apagado',
    '  Full detail: {}': '  Detalle completo: {}',
    'w4ve hit an unexpected error: {}': 'w4ve tuvo un error inesperado: {}',
    # configure
    '  (required)': '  (obligatoria)',
    '  (optional, Enter skips it)': '  (opcional, Enter la salta)',
    '{} optional settings already have defaults that work': '{} opciones ya tienen valores que funcionan',
    '{} optional setting already have defaults that work': '{} opci\u00f3n ya tiene un valor que funciona',
    'Go through the optional ones now?': '\u00bfLas repasamos ahora?',
    '    later: {}': '    despu\u00e9s: {}',
    'this value is required; enter it to continue': 'este valor es obligatorio; escr\u00edbelo para seguir',
    'That looks like a command or a path, not the value itself.':
        'Eso parece un comando o una ruta, no el valor.',
    'Read it from the file {}?': '\u00bfLo leo del archivo {}?',
    '{} has no DNS record yet. Create an A record for {} pointing at this machine\'s public IP; '
    'players cannot connect until it exists. You can keep this address and add the record later.':
        '{} todav\u00eda no tiene registro DNS. Crea un registro A para {} que apunte a la IP p\u00fablica '
        'de esta m\u00e1quina; los jugadores no pueden conectarse hasta que exista. Puedes dejar esta '
        'direcci\u00f3n y crear el registro despu\u00e9s.',
    # the server's name in the shared chat (decided 26-nov: ask it, folder as default)
    'What do players call this server? It shows as [{}] in the shared chat and in Discord':
        '\u00bfC\u00f3mo le dicen los jugadores a este server? Sale como [{}] en el chat compartido y en Discord',
    'Lowercase letters, digits, - or _ (up to 24). Enter keeps {}.':
        'Min\u00fasculas, n\u00fameros, - o _ (hasta 24). Enter deja {}.',
    'another server of the community is already called {}; choose another name':
        'otro server de la comunidad ya se llama {}; elige otro nombre',
    'In the shared chat this server shows as [{}].': 'En el chat compartido este server sale como [{}].',
    '  In the shared chat this server shows as [{}]. A name players recognise: `w4ve community label {} <name>`':
        '  En el chat compartido este server sale como [{}]. Un nombre que reconozcan los jugadores: '
        '`w4ve community label {} <nombre>`',
}
_TEMPLATES = []


def language():
    chosen = os.environ.get('W4VE_LANG') or ''
    if not chosen:
        for name in ('LC_ALL', 'LC_MESSAGES', 'LANG'):
            if os.environ.get(name):
                chosen = os.environ[name]
                break
    return 'es' if chosen.lower().startswith('es') else 'en'


def tr(text):
    """`text` in the person's language, or as it is."""
    if Style.machine or not isinstance(text, str) or language() != 'es' or not text.strip():
        return text
    found = SPANISH.get(text)
    if found is not None:
        return found
    if not _TEMPLATES:
        for english, spanish in SPANISH.items():
            if '{}' in english:
                pattern = '(.*?)'.join(re.escape(part) for part in english.split('{}'))
                _TEMPLATES.append((re.compile(pattern + r'\Z', re.S), spanish))
    for pattern, spanish in _TEMPLATES:
        match = pattern.match(text)
        if match:
            return spanish.format(*match.groups())
    return text


def wave_lines():
    rows = []
    for indent, run, column, tail in WAVE:
        row = ' ' * indent + '4' * run
        rows.append(row.ljust(column) + '4' * tail if tail else row)
    return rows


class Style:
    enabled = True
    machine = False

    @classmethod
    def paint(cls, text, code, stream=None):
        output = Output(stream)
        text = tr(text)
        return f'\033[{code}m{text}\033[0m' if output.color else plain(text)

    @classmethod
    def sym(cls, kind):
        """Just the coloured symbol, for lines that used to start with "ok" or "FAIL"."""
        return cls.paint(Output().symbol(kind), getattr(Palette, kind))

    @classmethod
    def ok(cls, text):
        return cls.paint(Output().symbol('ok') + ' ' + str(text), Palette.ok)

    @classmethod
    def warn(cls, text):
        return cls.paint(Output().symbol('warn') + ' ' + str(text), Palette.warn)

    @classmethod
    def bad(cls, text):
        return cls.paint(Output().symbol('bad') + ' ' + str(text), Palette.bad)

    @classmethod
    def dim(cls, text):
        return cls.paint(text, Palette.dim)

    @classmethod
    def bold(cls, text):
        # Historical CLI name, titles now use the logo's blue without bold.
        return cls.paint(text, Palette.title)


class Output:
    lock = threading.RLock()
    active = {}
    cards = 0
    nexts = 0
    last_next = ''
    hint_shown = False

    def __init__(self, stream=None, width=None):
        self.stream = stream if stream is not None else sys.stdout
        self._width = width

    @property
    def color(self):
        return (Style.enabled and not Style.machine and 'NO_COLOR' not in os.environ
                and os.environ.get('TERM') != 'dumb' and self.stream.isatty())

    @property
    def width(self):
        return self._width or max(20, shutil.get_terminal_size((80, 24)).columns)

    def symbol(self, name):
        encoding = getattr(self.stream, 'encoding', None) or 'utf-8'
        utf8 = encoding.lower().replace('_', '-').replace('utf8', 'utf-8') == 'utf-8'
        return Palette.symbols[name][0 if utf8 else 1]

    def wrap(self, text):
        text = str(text).replace('\u2014', ',')
        if not self.color:
            text = plain(text)
        lines = []
        for source in text.split('\n'):
            indent = re.match(r' *', plain(source)).group()
            continuation = indent + ('  ' if len(indent) < self.width - 10 else '')
            line, pending = '', ''
            for token in re.findall(r'\s+|\S+', source):
                if token.isspace():
                    pending += token
                    continue
                if plain(line).strip() and len(plain(line + pending + token)) > self.width:
                    lines.append(line.rstrip())
                    line = continuation + token
                else:
                    line += pending + token
                pending = ''
            lines.append(line.rstrip())
        return '\n'.join(lines)

    def write(self, text=''):
        with self.lock:
            progress = self.active.get(id(self.stream))
            if progress:
                progress.finish()
            self.stream.write(self.wrap(tr(text)) + '\n')
            self.stream.flush()

    def mark(self, kind, text):
        return Style.paint(self.symbol(kind) + ' ' + str(tr(text)), getattr(Palette, kind, Palette.title), self.stream)

    # Every arrow goes through this before it is printed, so it can be pasted
    # as is from where the person is standing (w4ve.py sets it: `cd` into the
    # server, full path while the shell has no PATH yet). Found 4-nov: `run`
    # said "w4ve status" to a shell that answered "command not found".
    runnable = staticmethod(lambda command: command)

    def next(self, command):
        command = type(self).runnable(command)
        type(self).nexts += 1
        type(self).last_next = command
        # Never wrapped: a command broken over two lines is copied broken
        # (4-nov, the apt + prepare arrow was cut at 100 columns). The
        # terminal soft-wraps it, and copying a soft-wrapped line keeps it whole.
        with self.lock:
            progress = self.active.get(id(self.stream))
            if progress:
                progress.finish()
            self.stream.write(Style.paint(self.symbol('next') + ' ' + command, Palette.title, self.stream) + '\n')
            self.stream.flush()

    def then(self, command):
        """The last lines of a command that only shows something: what to do next.

        No command means there is nothing left to do, which is said by saying
        nothing: an arrow back to `status` is how the 4-nov test went in circles.
        """
        type(self).cards += 1
        if not command:
            return
        self.write()
        self.write(Style.paint('Next step:', Palette.dim, self.stream))
        self.next(command)

    def card(self, done, command, kind='ok'):
        type(self).cards += 1
        self.write()
        if done:
            self.write(self.mark(kind, done))
        if not command:
            return
        self.write(Style.paint('Next step:', Palette.dim, self.stream))
        self.next(command)

    def prompt(self, title, default=None, help_text=None):
        if title:
            self.write(Style.paint(title, Palette.question, self.stream))
        if help_text:
            self.write(Style.paint(help_text, Palette.dim, self.stream))
        if default is None or default == '':
            # "[empty]" read as "you can leave it empty" on a required question
            # that then refused the empty answer twice (4-nov). No default, no brackets.
            return Style.paint(f'{self.symbol("step")} ', Palette.question, self.stream)
        return Style.paint(f'[{tr(str(default))}] {self.symbol("step")} ', Palette.question, self.stream)

    def banner(self, version, beside=()):
        """The wave, and optionally text next to it (the installer's menu).

        `beside` is a list of (text, palette code or None). Side by side when
        the terminal is wide enough for the wave plus 40 columns of text, the
        text wrapped to fit; otherwise below, as before. Asked for on 4-nov:
        the menu next to the logo instead of a screen further down.
        """
        truecolor = os.environ.get('COLORTERM', '').lower() in ('truecolor', '24bit')
        logo = []
        for i, row in enumerate(wave_lines()):
            code = ('38;2;%d;%d;%d' % Palette.wave_rgb[i]) if truecolor else f'38;5;{Palette.wave_256[i]}'
            logo.append(('  ' + row, code))
        logo.append(('  W4VE ' + version, Palette.title))
        logo.append(('  docs.w4ve.xyz', Palette.dim))
        column = max(len(text) for text, _ in logo) + 4
        room = self.width - column - 1
        self.write()
        if not beside or room < 40:
            for text, code in logo:
                self.write(Style.paint(text, code, self.stream))
            self.write()
            for text, code in beside:
                self.write(Style.paint(text, code, self.stream) if code else text)
            return
        lines = []
        for text, code in beside:
            text = str(tr(text))
            indent = re.match(r' *', text).group()
            pieces = textwrap.wrap(text, room, subsequent_indent=indent, break_on_hyphens=False) or ['']
            lines.extend((piece, code) for piece in pieces)
        top = max(0, (len(logo) - len(lines)) // 2) if len(lines) < len(logo) else 0
        rows = max(len(logo), top + len(lines))
        with self.lock:
            for i in range(rows):
                left, lcode = logo[i] if i < len(logo) else ('', None)
                right, rcode = lines[i - top] if 0 <= i - top < len(lines) else ('', None)
                shown = (Style.paint(left, lcode, self.stream) if lcode else left)
                shown += ' ' * (column - len(left))
                shown += Style.paint(right, rcode, self.stream) if rcode else right
                self.stream.write(shown.rstrip() + '\n')
            self.stream.flush()

    def table(self, rows):
        width = min(max((len(plain(row['name'])) for row in rows), default=0), self.width // 2 - 2)
        shown = set()
        for row in rows:
            name = row['name']
            if len(plain(name)) > width:
                self.write('  ' + Style.paint(name, Palette.title, self.stream))
                name = ''
            kind = row.get('kind') or ('ok' if row['ok'] else 'bad')
            if kind not in Palette.symbols:
                kind = 'ok' if row['ok'] else 'bad'
            mark = Style.paint(self.symbol(kind), getattr(Palette, kind), self.stream)
            detail = Style.paint(row['detail'], Palette.dim, self.stream)
            self.write('  ' + mark + ' ' + name.ljust(width) + '  ' + detail)
            if row.get('repair') and row['repair'] not in shown:
                shown.add(row['repair'])
                # Under its own detail, so it reads as "this row's fix".
                self.write(' ' * (width + 6) + Style.paint(
                    self.symbol('next') + ' ' + row['repair'], Palette.title, self.stream))


class GoBack(Exception):
    """Esc at a question: the person wants the previous one (or out, at the first)."""


KEYS_HINT = 'Enter answers · Tab completes · ↑↓ go through the options · Esc goes back'


def _complete_path(text):
    """Tab on a folder question: complete the path like a shell would."""
    import glob
    expanded = os.path.expanduser(text or '')
    matches = sorted(glob.glob(glob.escape(expanded) + '*'))
    if not matches:
        return text
    common = os.path.commonprefix(matches)
    if len(matches) == 1 and os.path.isdir(common):
        common += os.sep
    if text.startswith('~') and common.startswith(os.path.expanduser('~')):
        common = '~' + common[len(os.path.expanduser('~')):]
    return common if len(common) >= len(text) else text


def read_line(prompt, *, default=None, options=(), paths=False, stream=None, infile=None):
    """One answer, read key by key at a real terminal; `input()` anywhere else.

    Asked for on 4-nov ("what happens with Tab, Esc, a letter and Enter, a
    typo, going back"): with plain input() Esc and the arrows arrive as junk
    inside the answer. Here:
      Enter answers; Backspace, ←/→, Home/End and Ctrl+U edit;
      Tab completes (the default, a matching option, or a path);
      ↑/↓ go through `options`; Esc raises GoBack;
      Ctrl+C raises KeyboardInterrupt and Ctrl+D on an empty line EOFError.
    """
    stream = stream or sys.stdout
    infile = infile or sys.stdin
    try:
        interactive = (os.name == 'posix' and infile.isatty() and stream.isatty()
                       and not os.environ.get('W4VE_PLAIN_INPUT'))
    except (AttributeError, ValueError):
        interactive = False
    if not interactive:
        if infile is sys.stdin:
            return input(prompt)
        stream.write(prompt)
        stream.flush()
        line = infile.readline()
        if not line:
            raise EOFError
        return line.rstrip('\n')
    import codecs
    import select
    import termios
    fd = infile.fileno()
    saved = termios.tcgetattr(fd)
    mode = termios.tcgetattr(fd)
    mode[0] &= ~(termios.ICRNL | termios.IXON)                      # Enter as \r, Ctrl+S/Q as keys
    mode[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG | termios.IEXTEN)
    mode[6][termios.VMIN], mode[6][termios.VTIME] = 1, 0
    decoder = codecs.getincrementaldecoder('utf-8')('replace')
    options = [str(o) for o in options]
    buf, pos, pick = [], 0, -1

    def draw():
        width = shutil.get_terminal_size((80, 24)).columns
        room = max(8, width - len(plain(prompt)) - 1)
        start = max(0, pos - room + 1)
        view = ''.join(buf[start:start + room])
        stream.write('\r' + prompt + view + '\x1b[K')
        behind = len(view) - (pos - start)
        if behind > 0:
            stream.write(f'\x1b[{behind}D')
        stream.flush()

    def byte(timeout=None):
        if timeout is not None and not select.select([fd], [], [], timeout)[0]:
            return None
        return os.read(fd, 1)

    def put(text):
        nonlocal buf, pos
        buf = list(text)
        pos = len(buf)

    if not Output.hint_shown:
        Output.hint_shown = True
        stream.write(Style.paint(KEYS_HINT, Palette.dim, stream) + '\n')
    stream.write(prompt)
    stream.flush()
    try:
        termios.tcsetattr(fd, termios.TCSADRAIN, mode)
        while True:
            got = byte()
            if not got:
                raise EOFError
            c = got[0]
            if c in (13, 10):
                stream.write('\r\n')
                return ''.join(buf)
            if c == 3:
                stream.write('^C\r\n')
                raise KeyboardInterrupt
            if c == 4:
                if not buf:
                    # At a real terminal Ctrl+D on an empty line means "leave",
                    # like in a shell; only a pipe that ends means "the default".
                    stream.write('\r\n')
                    raise KeyboardInterrupt
                if pos < len(buf):
                    del buf[pos]
            elif c in (127, 8):
                if pos:
                    del buf[pos - 1]
                    pos -= 1
            elif c == 9:
                text = ''.join(buf)
                if paths:
                    put(_complete_path(text or (default or '')))
                elif not text and default:
                    put(str(default))
                else:
                    found = [o for o in options if o.lower().startswith(text.lower())]
                    if len(found) == 1:
                        put(found[0])
                    elif found:
                        common = os.path.commonprefix(found)
                        if len(common) > len(text):
                            put(common)
                        else:
                            # Nothing more in common: show the choices, like a shell.
                            stream.write('\r\n' + Style.paint('  '.join(found), Palette.dim, stream) + '\r\n')
            elif c == 21:
                buf, pos = [], 0
            elif c == 1:
                pos = 0
            elif c == 5:
                pos = len(buf)
            elif c == 27:
                follow = byte(0.05)
                if follow is None:
                    stream.write('\r\n')
                    raise GoBack()
                if follow in (b'[', b'O'):
                    seq = b''
                    while True:
                        more = byte(0.05)
                        if more is None:
                            break
                        seq += more
                        if 0x40 <= more[0] <= 0x7e:
                            break
                    key = seq[-1:] if seq else b''
                    if key == b'D' and pos:
                        pos -= 1
                    elif key == b'C' and pos < len(buf):
                        pos += 1
                    elif key in (b'H',) or seq == b'1~':
                        pos = 0
                    elif key in (b'F',) or seq == b'4~':
                        pos = len(buf)
                    elif seq == b'3~' and pos < len(buf):
                        del buf[pos]
                    elif key in (b'A', b'B') and options:
                        pick = (pick + (1 if key == b'B' else -1)) % len(options) if pick >= 0 else (
                            0 if key == b'B' else len(options) - 1)
                        put(options[pick])
                # Alt+key and anything else unknown: ignored, never typed in
            elif c >= 32:
                text = decoder.decode(got)
                for ch in text:
                    if ch.isprintable():
                        buf.insert(pos, ch)
                        pos += 1
            draw()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


class Progress:
    def __init__(self, label, step=1, total=1, output=None):
        self.output = output or Output()
        self.label = f'[{step}/{total}] {self.output.symbol("step")} {tr(label)}'
        self.previous = None
        self.columns = 0

    def update(self, percent=None, detail=None):
        suffix = f' {min(100, max(0, percent)):3.0f}%' if percent is not None else (f' {detail}' if detail else '')
        text = self.label + suffix
        if text == self.previous:
            return
        # Interactive layout never truncates a word. Narrow terminals use
        # normal wrapped lines rather than trying to redraw multiple rows.
        redraw = self.output.color and len(plain(text)) <= self.output.width
        with self.output.lock:
            if redraw:
                other = self.output.active.get(id(self.output.stream))
                if other and other is not self:
                    other.finish()
                self.output.stream.write('\r' + Style.paint(text.ljust(self.columns), Palette.title, self.output.stream))
                self.output.stream.flush()
                self.columns = len(text)
                self.output.active[id(self.output.stream)] = self
            elif self.previous is None or percent == 100:
                self.output.write(text)
        self.previous = text

    def finish(self):
        with self.output.lock:
            if self.columns:
                self.output.stream.write('\n')
                self.output.stream.flush()
                self.columns = 0
            if self.output.active.get(id(self.output.stream)) is self:
                self.output.active.pop(id(self.output.stream), None)
