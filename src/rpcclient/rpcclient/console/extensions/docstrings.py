from typing import Any

from IPython.core.interactiveshell import InteractiveShell
from pygments import format as pygments_format
from pygments.formatters import Terminal256Formatter
from pygments.lexers import MarkdownLexer


DOCSTRING_FIELDS = ("docstring", "init_docstring", "class_docstring", "call_docstring")
# IPython 8 (the newest for Python 3.10) has no themes; these are the pygments styles it pairs with its colors.
LEGACY_STYLES = {"linux": "monokai", "lightbg": "pastie"}


def highlight(text: str, colors: str) -> str:
    """Color a Markdown docstring (fenced examples, inline code) for the terminal, using IPython's `colors`."""
    colors = colors.lower()
    if colors == "nocolor":
        return text
    # A closing fence is only one when a newline follows it, so lend the text one.
    tokens = MarkdownLexer(stripnl=False, ensurenl=False).get_tokens(text + "\n")
    try:
        from IPython.utils.PyColorize import theme_table
    except ImportError:
        colored = pygments_format(tokens, Terminal256Formatter(style=LEGACY_STYLES.get(colors, "default")))
    else:
        colored = theme_table[colors].format(tokens)
    return colored.removesuffix("\n")


def load_ipython_extension(ipython: InteractiveShell) -> None:
    """Make `obj?` show highlighted docstrings."""
    info = ipython.inspector.info

    def highlighted_info(*args: Any, **kwargs: Any) -> dict[str, Any]:
        out = info(*args, **kwargs)
        for field in DOCSTRING_FIELDS:
            if out.get(field):
                out[field] = highlight(out[field], ipython.colors)
        return out

    ipython.inspector.info = highlighted_info
