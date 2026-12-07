"""RText: the text objects MCDR plugins build their output with.

Every plugin measured uses these, and they are the reason a plugin's output is
clickable and hoverable rather than a string. Minecraft's own format is a JSON
tree; RText is a small builder on top of it, and this is that builder
reimplemented from its documented behaviour.

Never copied. MCDR is LGPL-3.0, and code taken from it would pull that licence
onto W4VE. What is reproduced here is the shape of the API, which is what
compatibility means.

The one rule worth stating: a plugin may hold an RText and mutate it later, and
`RText.h()` and `.c()` return the same object rather than a copy, because
plugins chain them and then keep the result.
"""

import json


class RColor:
    """The sixteen names Minecraft has, as MCDR spells them."""

    black = "black"
    dark_blue = "dark_blue"
    dark_green = "dark_green"
    dark_aqua = "dark_aqua"
    dark_red = "dark_red"
    dark_purple = "dark_purple"
    gold = "gold"
    gray = "gray"
    dark_gray = "dark_gray"
    blue = "blue"
    green = "green"
    aqua = "aqua"
    red = "red"
    light_purple = "light_purple"
    yellow = "yellow"
    white = "white"
    reset = "reset"


class RStyle:
    bold = "bold"
    italic = "italic"
    underlined = "underlined"
    strikethrough = "strikethrough"
    obfuscated = "obfuscated"


class RAction:
    """What a click does. The names are Minecraft's own."""

    suggest_command = "suggest_command"
    run_command = "run_command"
    open_url = "open_url"
    open_file = "open_file"
    copy_to_clipboard = "copy_to_clipboard"


class RTextBase:
    """Anything that can end up as a chat component."""

    def to_json_object(self):
        raise NotImplementedError

    def to_json_str(self):
        return json.dumps(self.to_json_object(), ensure_ascii=False)

    def to_plain_text(self):
        raise NotImplementedError

    def __str__(self):
        return self.to_plain_text()

    def __add__(self, other):
        return RTextList(self, other)

    def __radd__(self, other):
        return RTextList(other, self)

    @staticmethod
    def from_any(value):
        return value if isinstance(value, RTextBase) else RText(value)

    @staticmethod
    def join(divider, items):
        """`RTextBase.join('\n', [...])`, which keeps every piece's styling.

        `'\n'.join(...)` would flatten each element to plain text and lose the
        colours and the clicks. Task builds its whole `!!task` screen this way
        and died with `type object 'RTextBase' has no attribute 'join'`.
        """
        result = RTextList()
        for index, item in enumerate(items):
            if index > 0:
                result.append(divider)
            result.append(item)
        return result

    @staticmethod
    def format(template, *args, **kwargs):
        """`'{} -> {}'.format(...)` where the arguments are text objects.

        A plain `str.format` would flatten an RText into its plain text and
        throw away the colour, the hover and the click. This keeps them: the
        template is split around its placeholders and the pieces are stitched
        back together as a list.

        Here uses it for the nether coordinate conversion, which is how it
        surfaced: without this, the arrow between two dimensions loses the
        hover that says what it converts.
        """
        placeholders = []

        class Slot:
            def __init__(self, value):
                self.value = value

            def __format__(self, spec):
                placeholders.append(self.value)
                return "\0%d\0" % (len(placeholders) - 1)

        marked = str(template).format(*[Slot(a) for a in args],
                                      **{k: Slot(v) for k, v in kwargs.items()})
        result = RTextList()
        for part in marked.split("\0"):
            if part.isdigit() and int(part) < len(placeholders):
                result.append(placeholders[int(part)])
            elif part:
                result.append(RText(part))
        return result


def _base_to_colored_text(self):
    """Console colours are the guardian's job; plugins asking get plain text."""
    return self.to_plain_text()


def _base_to_legacy_text(self):
    return self.to_plain_text()


def _base_from_json_object(data):
    """Enough of MCDR's: a string, a {"text": ...} object or a list of them."""
    if isinstance(data, str):
        return RText(data)
    if isinstance(data, list):
        return RTextList(*[_base_from_json_object(x) for x in data])
    if isinstance(data, dict):
        text = RText(data.get("text", ""), data.get("color"))
        for extra in data.get("extra", []) or []:
            text = RTextList(text, _base_from_json_object(extra))
        return text
    return RText(str(data))


RTextBase.to_colored_text = _base_to_colored_text
RTextBase.to_legacy_text = _base_to_legacy_text
RTextBase.from_json_object = staticmethod(_base_from_json_object)


class RText(RTextBase):
    """One piece of text with a colour, some styles and maybe an action."""

    def __init__(self, text, color=None, styles=None):
        self.text = text if isinstance(text, str) else str(text)
        self.color = color
        if styles is None:
            self.styles = []
        elif isinstance(styles, str):
            self.styles = [styles]
        else:
            self.styles = list(styles)
        self.click_action = None
        self.click_value = None
        self.hover_text = None

    # ------------------------------------------------------------- building

    def set_color(self, color):
        self.color = color
        return self

    def set_styles(self, styles):
        self.styles = [styles] if isinstance(styles, str) else list(styles)
        return self

    def set_click_event(self, action, value):
        self.click_action, self.click_value = action, value
        return self

    def set_hover_text(self, *args):
        self.hover_text = (RTextList(*args) if len(args) > 1
                           else RTextBase.from_any(args[0]))
        return self

    # The short names plugins actually type. Here uses `coord.h(...).c(...)`.
    c = set_click_event
    h = set_hover_text

    def copy(self):
        clone = type(self)(*self._copy_args())
        self._copy_into(clone)
        return clone

    def _copy_args(self):
        return (self.text, self.color, list(self.styles))

    def _copy_into(self, clone):
        clone.color = self.color
        clone.styles = list(self.styles)
        clone.click_action, clone.click_value = self.click_action, self.click_value
        clone.hover_text = self.hover_text
        return clone

    # -------------------------------------------------------------- output

    def to_json_object(self):
        data = {"text": self.text}
        if self.color:
            data["color"] = self.color
        for style in self.styles:
            data[style] = True
        if self.click_action:
            data["clickEvent"] = {"action": self.click_action,
                                  "value": self.click_value}
        if self.hover_text is not None:
            data["hoverEvent"] = {"action": "show_text",
                                  "contents": self.hover_text.to_json_object()}
        return data

    def to_plain_text(self):
        # ⚠️ Whatever a plugin put in there, a string comes out. `RText(...)`
        # takes any object, and plugins do pass text objects to it: Task
        # builds one line of `!!task` that way, and the RTextList around it
        # then failed with "expected str instance, RTextList found".
        if isinstance(self.text, RTextBase):
            return self.text.to_plain_text()
        return self.text if isinstance(self.text, str) else str(self.text)


class RTextList(RTextBase):
    """Several pieces in a row. Plugins build most of their output this way.

    Like MCDR's, it has a header: an empty `RText` that carries the colour,
    styles and events of the whole list and goes first in the JSON.
    PrimeBackup's `!!pb list` does `RTextList(...).set_color(RColor.dark_aqua)`
    (found under wings, 7-dic).
    """

    def __init__(self, *children):
        self.children = []
        self.header = RText("")
        self.header_empty = True
        for child in children:
            self.append(child)

    def _styled(self):
        self.header_empty = False
        return self

    def set_color(self, color):
        self.header.set_color(color)
        return self._styled()

    def set_styles(self, styles):
        self.header.set_styles(styles)
        return self._styled()

    def set_click_event(self, action, value):
        self.header.set_click_event(action, value)
        return self._styled()

    def set_hover_text(self, *args):
        self.header.set_hover_text(*args)
        return self._styled()

    c = set_click_event
    h = set_hover_text

    def set_header_text(self, header_text):
        self.header = header_text
        return self._styled()

    def copy(self):
        clone = RTextList()
        clone.children = list(self.children)
        clone.header = self.header.copy() if hasattr(self.header, "copy") else self.header
        clone.header_empty = self.header_empty
        return clone

    def append(self, *children):
        for child in children:
            if isinstance(child, RTextList) and child.header_empty:
                # Flatten: a nested list renders the same and reads better in
                # the JSON a server ends up sending.
                self.children.extend(child.children)
            else:
                self.children.append(RTextBase.from_any(child))
        return self

    def is_empty(self):
        return not self.children

    def to_json_object(self):
        # An empty first element is the standard trick to stop Minecraft
        # inheriting the first child's formatting for the whole list.
        head = "" if self.header_empty else self.header.to_json_object()
        return [head] + [child.to_json_object() for child in self.children]

    def to_plain_text(self):
        return "".join(child.to_plain_text() for child in self.children)


class RTextTranslation(RText):
    """A key the client translates, used by plugins that ship languages."""

    def __init__(self, key, color=None, styles=None):
        RText.__init__(self, key, color, styles)
        self.key = key

    def to_json_object(self):
        data = RText.to_json_object(self)
        data.pop("text", None)
        data["translate"] = self.key
        return data


class RTextMCDRTranslation(RText):
    """MCDR's own translation object, which resolves against the host.

    PrimeBackup builds most of its output from these. Without a language file
    loaded, the honest thing is to show the key rather than a blank line.
    """

    def __init__(self, key, *args, **kwargs):
        RText.__init__(self, key)
        self.key = key
        self.args = args
        self.kwargs = kwargs
        self._translator = None

    @property
    def translation_key(self):
        """MCDR's name for it. PrimeBackup reads it to ask `has_translation` (7-dic)."""
        return self.key

    def set_translator(self, translator):
        self._translator = translator
        return self

    def to_plain_text(self):
        if self._translator is None:
            return self.key
        translated = self._translator(self.key, *self.args, **self.kwargs)
        # ⚠️ Always a string, whatever the translator hands back. A
        # translation is allowed to resolve to a text object rather than a
        # line: Task's `!!task` screen has one, and an RTextList that carried
        # it blew up on the way out with "sequence item 6: expected str
        # instance, RTextList found".
        if isinstance(translated, RTextBase):
            return translated.to_plain_text()
        return translated if isinstance(translated, str) else str(translated)

    def to_json_object(self):
        data = RText.to_json_object(self)
        data["text"] = self.to_plain_text()
        return data

    def _copy_args(self):
        return (self.key,) + tuple(self.args)

    def copy(self):
        """⚠️ A copy of a translation has to still be a translation.

        Inherited straight from RText, this returned a plain RText holding the
        key, and the translation was lost for good. It looks like nothing
        until you meet a plugin that copies before styling: QuickBackupM's
        `command_run()` does exactly that, so its whole help screen came out
        as `quick_backup_multi.register.summory_help` on a server where the
        language file was loaded and correct.
        """
        clone = RTextMCDRTranslation(self.key, *self.args, **self.kwargs)
        self._copy_into(clone)
        return clone.set_translator(self._translator)
