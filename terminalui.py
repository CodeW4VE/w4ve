"""One small terminal vocabulary for the CLI, bootstrap and guardian.

Standard library only. Decisions use the stream being written, never stdin.
Machine documents bypass layout; NO_COLOR (even empty) disables all escapes.
"""
import os
import re
import shutil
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
    symbols = {'ok': ('✓', 'ok'), 'warn': ('⚠', '!!'), 'bad': ('✗', 'xx'),
               'step': ('›', '>'), 'next': ('→', '->')}


def plain(text):
    return ANSI.sub('', str(text)).replace('\x1b', '').replace('\u2014', ',')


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
            self.stream.write(self.wrap(text) + '\n')
            self.stream.flush()

    def mark(self, kind, text):
        return Style.paint(self.symbol(kind) + ' ' + str(text), getattr(Palette, kind, Palette.title), self.stream)

    def next(self, command):
        type(self).nexts += 1
        type(self).last_next = command
        self.write(Style.paint(self.symbol('next') + ' ' + command, Palette.title, self.stream))

    def then(self, command):
        """The last lines of a command that only shows something: what to do next."""
        type(self).cards += 1
        self.write()
        self.write(Style.paint('Next step:', Palette.dim, self.stream))
        self.next(command)

    def card(self, done, command, kind='ok'):
        type(self).cards += 1
        self.write()
        self.write(self.mark(kind, done))
        self.write(Style.paint('Next step:', Palette.dim, self.stream))
        self.next(command)

    def prompt(self, title, default=None, help_text=None):
        if title:
            self.write(Style.paint(title, Palette.question, self.stream))
        if help_text:
            self.write(Style.paint(help_text, Palette.dim, self.stream))
        shown = 'empty' if default is None or default == '' else str(default)
        return Style.paint(f'[{shown}] {self.symbol("step")} ', Palette.question, self.stream)

    def banner(self, version):
        self.write()
        truecolor = os.environ.get('COLORTERM', '').lower() in ('truecolor', '24bit')
        for i, row in enumerate(wave_lines()):
            code = ('38;2;%d;%d;%d' % Palette.wave_rgb[i]) if truecolor else f'38;5;{Palette.wave_256[i]}'
            self.write(Style.paint('  ' + row, code, self.stream))
        self.write(Style.paint('  W4VE ' + version, Palette.title, self.stream))
        self.write(Style.paint('  docs.w4ve.xyz', Palette.dim, self.stream))
        self.write()

    def table(self, rows):
        width = min(max((len(plain(row['name'])) for row in rows), default=0), self.width // 2 - 2)
        shown = set()
        for row in rows:
            name = row['name']
            if len(plain(name)) > width:
                self.write('  ' + Style.paint(name, Palette.title, self.stream))
                name = ''
            kind = row.get('kind') or ('ok' if row['ok'] else 'bad')
            mark = Style.paint(self.symbol(kind), getattr(Palette, kind), self.stream)
            detail = Style.paint(row['detail'], Palette.dim, self.stream)
            self.write('  ' + mark + ' ' + name.ljust(width) + '  ' + detail)
            if row.get('repair') and row['repair'] not in shown:
                shown.add(row['repair'])
                # Under its own detail, so it reads as "this row's fix".
                self.write(' ' * (width + 6) + Style.paint(
                    self.symbol('next') + ' ' + row['repair'], Palette.title, self.stream))


class Progress:
    def __init__(self, label, step=1, total=1, output=None):
        self.output = output or Output()
        self.label = f'[{step}/{total}] {self.output.symbol("step")} {label}'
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
