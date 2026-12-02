"""
services/modpacks/config_formats.py - Entender los archivos de configuración de
los mods para editarlos con un formulario sin estropearlos.

Formatos: TOML (Forge/NeoForge, NightConfig), .cfg de Forge 1.12 y derivados
(«B:clave=true», bloques «nombre { }», listas «< >»), JSON / JSON5 / JSONC,
SNBT (los mods de FTB), .properties e .ini. El resto (YAML, .txt...) solo se
edita como texto.

- parse_document(): los campos editables de un archivo, con su tipo, valor,
  valor por defecto, rango y valores permitidos (sacados de los comentarios
  que escriben los propios mods: «Default:», «Range:», «Allowed Values:»...).
- apply_changes(): cambia solo el trozo de texto de cada valor tocado. Lo demás
  (comentarios, orden, espacios) queda igual que estaba.
- validate_change(): antes de guardar, comprueba que el texto nuevo sigue
  siendo válido con el comprobador más estricto que acepte el original (un
  .json con comentarios no se puede exigir como JSON estricto, pero sí que
  siga siendo JSON con comentarios).

Cada campo guarda internamente dónde empieza y acaba su valor en el texto;
los ids que ve el panel son su posición en la lista, y apply_changes vuelve a
leer el texto, así que un id siempre se refiere al mismo archivo que se leyó.
"""
from __future__ import annotations

import bisect
import json
import re

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover - Python 3.10
    tomllib = None

MAX_FORM_FIELDS = 3000

FORMAT_LABELS = {
    "toml": "TOML", "forgecfg": "Forge .cfg", "json": "JSON", "json5": "JSON5",
    "snbt": "SNBT", "properties": ".properties", "ini": "INI",
}


class ConfigSyntaxError(Exception):
    def __init__(self, message: str, line: int | None = None, technical: str = ""):
        super().__init__(message)
        self.message = message
        self.line = line
        self.technical = technical


class ChangeError(Exception):
    """Algún valor del formulario no es válido: errors = [{id, message}]."""
    def __init__(self, errors: list):
        super().__init__("Hay valores no válidos")
        self.errors = errors


_line_index: tuple = ("", [])


def _line_of(text: str, pos: int) -> int:
    """Número de línea de pos. Con el índice de saltos del último texto
    guardado: contar desde el principio en cada campo era cuadrático y un JSON
    grande tardaba segundos."""
    global _line_index
    if _line_index[0] is not text:
        _line_index = (text, [m.start() for m in re.finditer("\n", text)])
    return bisect.bisect_left(_line_index[1], pos) + 1


# ── Metadatos de los comentarios ────────────────────────────────────────────────

_NUM = r"[+-]?(?:\d[\d_]*\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?|Infinity|inf)"
_RANGE_BETWEEN = re.compile(r"\[?\s*(" + _NUM + r")\s*(?:~|\.\.|to|(?<=\s)-(?=\s))\s*(" + _NUM + r")\s*\]?", re.I)
_RANGE_CMP = re.compile(r"(>=|<=|>|<)\s*(" + _NUM + r")")
_RANGE_WORDS = [
    (re.compile(r"greater than or equal to\s*(" + _NUM + r")", re.I), "min", False),
    (re.compile(r"less than or equal to\s*(" + _NUM + r")", re.I), "max", False),
    (re.compile(r"greater than\s*(" + _NUM + r")", re.I), "min", True),
    (re.compile(r"less than\s*(" + _NUM + r")", re.I), "max", True),
]
_META_DEFAULT = re.compile(r"^(?:default(?:\s+value)?)\s*[:=]\s*(.*)$", re.I)
_META_RANGE = re.compile(r"^range\s*[:=]\s*(.*)$", re.I)
_META_ALLOWED = re.compile(r"^(?:allowed\s+values|valid\s+values|possible\s+values)\s*[:=]\s*(.*)$", re.I)


def _to_float(s: str) -> float | None:
    s = s.strip().replace("_", "")
    if s.lower() in ("infinity", "+infinity", "inf", "+inf"):
        return float("inf")
    if s.lower() in ("-infinity", "-inf"):
        return float("-inf")
    try:
        return float(s)
    except ValueError:
        return None


def _parse_range(text: str) -> dict | None:
    text = text.strip()
    m = _RANGE_BETWEEN.search(text)
    if m:
        lo, hi = _to_float(m.group(1)), _to_float(m.group(2))
        if lo is not None and hi is not None:
            return {"min": lo, "max": hi, "min_excl": False, "max_excl": False}
    rng: dict = {}
    for m in _RANGE_CMP.finditer(text):
        value = _to_float(m.group(2))
        if value is None:
            continue
        if m.group(1).startswith(">"):
            rng["min"], rng["min_excl"] = value, m.group(1) == ">"
        else:
            rng["max"], rng["max_excl"] = value, m.group(1) == "<"
    for pattern, side, excl in _RANGE_WORDS:
        m = pattern.search(text)
        if m and side not in rng:
            value = _to_float(m.group(1))
            if value is not None:
                rng[side], rng[side + "_excl"] = value, excl
    return rng or None


def _split_allowed(text: str) -> list:
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    items = [item.strip().strip('"\'') for item in text.split(",")]
    return [item for item in items if item]


def _comment_meta(lines: list) -> dict:
    """Descripción, valor por defecto, rango y valores permitidos de los comentarios de un campo."""
    desc, default, range_text, allowed = [], None, None, None
    for raw in lines:
        line = raw.strip()
        # «Default: 1; Range: [-1 ~ 127]» (cfg de Apotheosis y otros) va en una línea.
        parts = [p.strip() for p in line.split(";")] if ";" in line and re.search(r"(?i)default|range", line) else [line]
        for part in parts:
            m = _META_DEFAULT.match(part)
            if m:
                default = m.group(1).strip()
                continue
            m = _META_RANGE.match(part)
            if m:
                range_text = m.group(1).strip()
                continue
            m = _META_ALLOWED.match(part)
            if m:
                if re.search(r"(?i)any\s+(integer|number|decimal|value)|greater|less|between", m.group(1)):
                    range_text = m.group(1).strip()
                else:
                    allowed = _split_allowed(m.group(1))
                continue
            if part.lower().startswith(("name:", "description:")):
                part = part.split(":", 1)[1].strip()
            if part:
                desc.append(part)
    return {
        "desc": " ".join(desc), "default": default,
        "range_text": range_text, "range": _parse_range(range_text) if range_text else None,
        "allowed": allowed,
    }


# ── Modelo de campo ───────────────────────────────────────────────────────────

def _scalar_type(value) -> str | None:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    return None


def _display(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value != value:
            return "nan"
        if value in (float("inf"), float("-inf")):
            return "inf" if value > 0 else "-inf"
        return repr(value)
    return str(value)


def _make_field(fields: list, *, section: str, key: str, value, span: tuple, text: str,
                comments: list, style: dict, extra_desc: str = "") -> None:
    """Añade el campo si su valor se puede editar con el formulario."""
    meta = _comment_meta(comments)
    if extra_desc:
        meta["desc"] = (meta["desc"] + " " + extra_desc).strip()
    field = {"section": section, "key": key, "line": _line_of(text, span[0]),
             "desc": meta["desc"], "default": meta["default"], "range_text": meta["range_text"],
             "range": None, "allowed": None, "_span": span, "_style": style}
    if isinstance(value, list):
        types = {_scalar_type(v) for v in value}
        if None in types:
            return
        if types == {"integer", "float"}:
            types = {"float"}
        if len(types) > 1:
            return
        field["type"] = "list"
        field["elem_type"] = style.get("elem_type") or (types.pop() if types else "string")
        field["value"] = [_display(v) for v in value]
    else:
        kind = style.get("type") or _scalar_type(value)
        if kind is None:
            return
        field["type"] = kind
        field["value"] = _display(value)
        if kind in ("integer", "float"):
            field["range"] = meta["range"]
        if meta["allowed"] and kind == "string" and field["value"] in meta["allowed"]:
            field["type"] = "enum"
            field["allowed"] = meta["allowed"]
    field["default_value"] = _default_value(field)
    field["modified"] = field["default_value"] is not None and not _same_value(field, field["value"], field["default_value"])
    fields.append(field)


def _default_value(field: dict):
    """El valor por defecto en la misma forma que value (para «Restablecer»), o None."""
    default = field.get("default")
    if default is None:
        return None
    default = default.strip()
    if field["type"] == "list":
        inner = default
        if inner.startswith("[") and inner.endswith("]"):
            inner = inner[1:-1]
        elif inner.startswith("<") and inner.endswith(">"):
            inner = inner[1:-1]
        items = [i.strip() for i in re.split(r",(?=(?:[^\"]*\"[^\"]*\")*[^\"]*$)", inner)] if inner.strip() else []
        return [i[1:-1] if len(i) >= 2 and i[0] == i[-1] and i[0] in "\"'" else i for i in items]
    if len(default) >= 2 and default[0] == default[-1] and default[0] in "\"'":
        default = default[1:-1]
    if field["type"] == "boolean":
        return default.lower() if default.lower() in ("true", "false") else None
    if field["type"] in ("integer", "float"):
        stripped = re.sub(r"[bBsSlLfFdD]$", "", default)
        return stripped if _to_float(stripped) is not None else None
    return default


def _same_value(field: dict, a, b) -> bool:
    if field["type"] == "list":
        return [str(x).strip() for x in a] == [str(x).strip() for x in b]
    if field["type"] in ("integer", "float"):
        fa, fb = _to_float(str(a)), _to_float(str(b))
        return fa is not None and fa == fb
    if field["type"] == "boolean":
        return str(a).lower() == str(b).lower()
    return str(a) == str(b)


# ── Comprobar un valor nuevo ───────────────────────────────────────────────────

_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")


def _fmt_num(value: float) -> str:
    return str(int(value)) if value == int(value) and abs(value) < 1e15 else repr(value)


def _check_scalar(kind: str, value: str, key: str) -> str | None:
    if kind == "boolean" and value not in ("true", "false"):
        return f"«{key}» tiene que ser true o false"
    if kind == "integer" and not _INT_RE.match(value):
        return f"«{key}» tiene que ser un número entero"
    if kind == "float" and not (_FLOAT_RE.match(value) or value.lower() in ("inf", "-inf", "nan", "infinity", "-infinity")):
        return f"«{key}» tiene que ser un número"
    return None


def check_value(field: dict, value, multiline_ok: bool = True) -> str | None:
    """Mensaje de error si value no vale para ese campo, o None."""
    key = field["key"]
    kind = field["type"]
    if kind == "list":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return f"«{key}» tiene que ser una lista"
        for item in value:
            if field["elem_type"] != "string" and _check_scalar(field["elem_type"], item.strip(), key):
                return f"«{key}»: hay un elemento de la lista que no es válido ({item})"
            if "\n" in item and not multiline_ok:
                return f"«{key}» no puede tener saltos de línea"
        return None
    if not isinstance(value, str):
        return f"«{key}» no es válido"
    if kind in ("integer", "float", "boolean"):
        value = value.strip()
        error = _check_scalar(kind, value, key)
        if error:
            return error
    if kind == "enum" and value not in field["allowed"]:
        return f"«{key}» tiene que ser uno de: {', '.join(field['allowed'])}"
    if kind in ("integer", "float") and field.get("range"):
        number = _to_float(value)
        rng = field["range"]
        lo, hi = rng.get("min"), rng.get("max")
        too_low = lo is not None and (number < lo or (rng.get("min_excl") and number == lo))
        too_high = hi is not None and (number > hi or (rng.get("max_excl") and number == hi))
        if too_low or too_high:
            if lo is not None and hi is not None and not rng.get("min_excl") and not rng.get("max_excl"):
                return f"«{key}» tiene que estar entre {_fmt_num(lo)} y {_fmt_num(hi)}"
            if too_low:
                return (f"«{key}» tiene que ser mayor que {_fmt_num(lo)}" if rng.get("min_excl")
                        else f"«{key}» no puede ser menor que {_fmt_num(lo)}")
            return (f"«{key}» tiene que ser menor que {_fmt_num(hi)}" if rng.get("max_excl")
                    else f"«{key}» no puede ser mayor que {_fmt_num(hi)}")
    if kind in ("string", "enum") and "\n" in value and not multiline_ok:
        return f"«{key}» no puede tener saltos de línea"
    return None


def _float_text(value: str) -> str:
    """Un decimal escrito sin punto («5») se guarda como «5.0», para que el mod lo siga leyendo como decimal."""
    value = value.strip()
    if _INT_RE.match(value):
        return value + ".0"
    return value


# ── TOML ─────────────────────────────────────────────────────────────────────

_TOML_BARE = re.compile(r"[A-Za-z0-9_\-]+")


class _Scanner:
    def __init__(self, text: str):
        self.text = text
        self.i = 0
        self.n = len(text)

    def peek(self, k: int = 0) -> str:
        j = self.i + k
        return self.text[j] if j < self.n else ""

    def skip_inline_ws(self):
        while self.i < self.n and self.text[self.i] in " \t":
            self.i += 1

    def to_eol(self) -> str:
        start = self.i
        while self.i < self.n and self.text[self.i] != "\n":
            self.i += 1
        return self.text[start:self.i]

    def error(self, message: str):
        raise ConfigSyntaxError(message, _line_of(self.text, self.i))


def _scan_quoted(s: _Scanner, quote: str, multiline_ok: bool = False):
    """Avanza sobre una cadena que empieza en s.i (comillas incluidas)."""
    text = s.text
    if text.startswith(quote * 3, s.i):
        end = text.find(quote * 3, s.i + 3)
        while end != -1 and quote == '"' and _escaped(text, end):
            end = text.find(quote * 3, end + 1)
        if end == -1:
            s.error("Texto sin cerrar")
        end += 3
        while end < s.n and text[end] == quote:
            end += 1
        s.i = end
        return
    s.i += 1
    while s.i < s.n:
        ch = text[s.i]
        if ch == "\\" and quote == '"':
            s.i += 2
            continue
        if ch == quote:
            s.i += 1
            return
        if ch == "\n" and not multiline_ok:
            break
        s.i += 1
    s.error("Texto sin cerrar")


def _escaped(text: str, pos: int) -> bool:
    count = 0
    pos -= 1
    while pos >= 0 and text[pos] == "\\":
        count += 1
        pos -= 1
    return count % 2 == 1


def _toml_scan_value(s: _Scanner):
    ch = s.peek()
    if ch in "\"'":
        _scan_quoted(s, ch)
        return
    if ch in "[{":
        close = "]" if ch == "[" else "}"
        depth = 0
        while s.i < s.n:
            c = s.text[s.i]
            if c in "\"'":
                _scan_quoted(s, c)
                continue
            if c == "#":
                s.to_eol()
                continue
            if c in "[{":
                depth += 1
            elif c in "]}":
                depth -= 1
                if depth == 0:
                    s.i += 1
                    return
            s.i += 1
        s.error(f"Falta cerrar «{close}»")
    start = s.i
    while s.i < s.n and s.text[s.i] not in "#\n":
        s.i += 1
    while s.i > start and s.text[s.i - 1] in " \t\r":
        s.i -= 1
    if s.i == start:
        s.error("Falta el valor")


class _TomlValueError(Exception):
    pass


_TOML_ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\", "e": "\x1b"}
_TOML_INT = re.compile(r"[+-]?(?:0x[0-9A-Fa-f_]+|0o[0-7_]+|0b[01_]+|\d[\d_]*)")
_TOML_FLOAT = re.compile(r"[+-]?(?:\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d[\d_]*)?|inf|nan)")


def _toml_unescape(body: str, multiline: bool) -> str:
    out = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        nxt = body[i + 1:i + 2]
        if nxt in _TOML_ESCAPES:
            out.append(_TOML_ESCAPES[nxt])
            i += 2
        elif nxt in ("u", "U"):
            size = 4 if nxt == "u" else 8
            out.append(chr(int(body[i + 2:i + 2 + size], 16)))
            i += 2 + size
        elif multiline and nxt in (" ", "\t", "\r", "\n"):
            # «\» al final de línea: se come el salto y los espacios de después.
            i += 1
            while i < len(body) and body[i] in " \t\r\n":
                i += 1
        else:
            raise _TomlValueError()
    return "".join(out)


def _toml_value(raw: str):
    """Lee un valor TOML suelto (lo que va tras «=»). Sin tomllib, que no está
    en Python 3.10: el panel tiene que funcionar también ahí."""
    value, end = _toml_value_at(raw, 0)
    if raw[end:].strip():
        raise _TomlValueError()
    return value


def _toml_skip(raw: str, i: int) -> int:
    while i < len(raw):
        if raw[i] in " \t\r\n":
            i += 1
        elif raw[i] == "#":
            while i < len(raw) and raw[i] != "\n":
                i += 1
        else:
            break
    return i


def _toml_value_at(raw: str, i: int):
    i = _toml_skip(raw, i)
    if raw.startswith('"""', i) or raw.startswith("'''", i):
        quote = raw[i]
        end = raw.find(quote * 3, i + 3)
        while end != -1 and quote == '"' and _escaped(raw, end):
            end = raw.find(quote * 3, end + 1)
        if end == -1:
            raise _TomlValueError()
        while raw[end + 3:end + 4] == quote:
            end += 1
        body = raw[i + 3:end]
        if body.startswith("\r\n"):
            body = body[2:]
        elif body.startswith("\n"):
            body = body[1:]
        return (_toml_unescape(body, True) if quote == '"' else body), end + 3
    ch = raw[i:i + 1]
    if ch == '"':
        j = i + 1
        while j < len(raw) and raw[j] != '"':
            j += 2 if raw[j] == "\\" else 1
        if j >= len(raw):
            raise _TomlValueError()
        return _toml_unescape(raw[i + 1:j], False), j + 1
    if ch == "'":
        j = raw.find("'", i + 1)
        if j == -1:
            raise _TomlValueError()
        return raw[i + 1:j], j + 1
    if ch in "[{":
        close = "]" if ch == "[" else "}"
        items: list = []
        table: dict = {}
        i += 1
        while True:
            i = _toml_skip(raw, i)
            if raw[i:i + 1] == close:
                return (items if ch == "[" else table), i + 1
            if i >= len(raw):
                raise _TomlValueError()
            if ch == "[":
                item, i = _toml_value_at(raw, i)
                items.append(item)
            else:
                m = re.compile(r"\s*([^=]+?)\s*=").match(raw, i)
                if not m:
                    raise _TomlValueError()
                item, i = _toml_value_at(raw, m.end())
                table[m.group(1)] = item
            i = _toml_skip(raw, i)
            if raw[i:i + 1] == ",":
                i += 1
            elif raw[i:i + 1] != close:
                raise _TomlValueError()
    for word, value in (("true", True), ("false", False)):
        if raw.startswith(word, i):
            return value, i + len(word)
    m = _TOML_FLOAT.match(raw, i)
    m_int = _TOML_INT.match(raw, i)
    if m_int and (not m or m_int.end() >= m.end()):
        text = m_int.group(0).replace("_", "")
        sign = -1 if text.startswith("-") else 1
        body = text.lstrip("+-")
        base = {"0x": 16, "0o": 8, "0b": 2}.get(body[:2], 10)
        return sign * int(body[2:] if base != 10 else body, base), m_int.end()
    if m and m.group(0):
        return float(m.group(0).replace("_", "")), m.end()
    raise _TomlValueError()  # fechas y demás: no se editan con el formulario


def _toml_key(s: _Scanner) -> list:
    parts = []
    while True:
        s.skip_inline_ws()
        ch = s.peek()
        if ch in "\"'":
            start = s.i
            _scan_quoted(s, ch)
            raw = s.text[start:s.i]
            try:
                parts.append(_toml_value(raw))
            except (_TomlValueError, ValueError):
                s.error("Clave no válida")
        else:
            m = _TOML_BARE.match(s.text, s.i)
            if not m:
                s.error("Clave no válida")
            parts.append(m.group(0))
            s.i = m.end()
        s.skip_inline_ws()
        if s.peek() == ".":
            s.i += 1
            continue
        return parts


def _toml_fields(text: str, strict: bool = False) -> list:
    s = _Scanner(text)
    fields: list = []
    section = ""
    comments: list = []
    array_counts: dict = {}
    while s.i < s.n:
        s.skip_inline_ws()
        ch = s.peek()
        if ch in ("\n", "\r"):
            s.i += 1
            if ch == "\n":
                comments = []
            continue
        # Cada línea se consume con su salto: un salto de línea al principio
        # del bucle es una línea en blanco, que separa los comentarios del campo siguiente.
        if ch == "#":
            s.i += 1
            comments.append(s.to_eol())
            s.i += 1
            continue
        if ch == "[":
            is_array = s.peek(1) == "["
            s.i += 2 if is_array else 1
            name = ".".join(_toml_key(s))
            if is_array:
                index = array_counts.get(name, 0)
                array_counts[name] = index + 1
                section = f"{name}[{index}]"
            else:
                section = name
            s.to_eol()
            s.i += 1
            comments = []
            continue
        key = ".".join(_toml_key(s))
        if s.peek() != "=":
            s.error("Se esperaba «=»")
        s.i += 1
        s.skip_inline_ws()
        start = s.i
        _toml_scan_value(s)
        end = s.i
        raw = text[start:end]
        s.skip_inline_ws()
        inline = ""
        if s.peek() == "#":
            s.i += 1
            inline = s.to_eol().strip()
        s.to_eol()
        s.i += 1
        try:
            value = _toml_value(raw)
        except (_TomlValueError, ValueError, IndexError):
            value = None
            # Sin tomllib (Python 3.10) esto hace de comprobador: un valor que no
            # se entiende (y no es una fecha) es que el archivo no es TOML.
            if strict and not re.match(r"\d{4}-\d{2}-\d{2}|\d{2}:\d{2}", raw):
                raise ConfigSyntaxError("El archivo no es TOML válido", _line_of(text, start))
        if value is not None and not isinstance(value, dict):
            if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
                style = {"quote": "'" if raw.lstrip("[ \t\r\n").startswith("'") else '"'}
            else:
                style = {"quote": "'" if raw.startswith("'") and not raw.startswith("'''") else '"'}
            if not isinstance(value, (list, str, bool, int, float)):
                value = None
            if value is not None:
                _make_field(fields, section=section, key=key, value=value, span=(start, end),
                            text=text, comments=comments, style=style, extra_desc=inline)
        comments = []
    return fields


def _toml_str(value: str, quote: str) -> str:
    if quote == "'" and "'" not in value and "\n" not in value:
        return f"'{value}'"
    return json.dumps(value, ensure_ascii=False)


def _toml_encode(field: dict, value) -> str:
    style = field["_style"]
    if field["type"] == "list":
        return "[" + ", ".join(_encode_elem(field["elem_type"], v, lambda x: _toml_str(x, style.get("quote", '"'))) for v in value) + "]"
    if field["type"] in ("string", "enum"):
        return _toml_str(value, style.get("quote", '"'))
    if field["type"] == "float":
        return _float_text(value)
    return value.strip()


def _encode_elem(elem_type: str, value: str, string_encoder, num_suffix: str = "") -> str:
    if elem_type == "string":
        return string_encoder(value)
    value = value.strip()
    if elem_type == "float":
        return _float_text(value) + num_suffix
    return value + num_suffix


def _validate_toml(text: str):
    if tomllib is None:
        # Python 3.10: sin comprobador completo, al menos que se pueda leer entero.
        _toml_fields(text, strict=True)
        return
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        m = re.search(r"line (\d+)", str(e))
        raise ConfigSyntaxError("El archivo no es TOML válido", int(m.group(1)) if m else None, str(e))


# ── JSON / JSON5 / SNBT ───────────────────────────────────────────────────────

_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_SNBT_BARE = re.compile(r"[A-Za-z0-9._+\-]+")
_JSON_NUM = re.compile(r"[+-]?(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|Infinity|NaN)")
_SNBT_NUM = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?([bBsSlLfFdD])?(?![A-Za-z0-9_.+\-])")


class _TreeParser:
    """JSON5 (comentarios, claves sin comillas, comas finales) o SNBT, recordando
    dónde está cada valor. Recoge los campos de los objetos (valores sencillos
    y listas de valores sencillos)."""

    def __init__(self, text: str, flavor: str):
        self.s = _Scanner(text)
        self.text = text
        self.flavor = flavor  # "json5" | "snbt"
        self.fields: list = []
        self.comments: list = []

    def parse(self):
        self.ws()
        if self.s.i >= self.s.n:
            return self.fields
        self.value("", "")
        self.ws()
        if self.s.i < self.s.n:
            self.s.error("Hay texto de más al final")
        return self.fields

    def ws(self):
        s = self.s
        while s.i < s.n:
            ch = s.text[s.i]
            if ch == ",":
                return
            if ch in " \t\r\n":
                s.i += 1
                continue
            if self.flavor == "snbt" and ch == "#":
                s.i += 1
                self.comments.append(s.to_eol())
                continue
            if self.flavor == "json5" and ch == "/" and s.peek(1) == "/":
                s.i += 2
                self.comments.append(s.to_eol())
                continue
            if self.flavor == "json5" and ch == "/" and s.peek(1) == "*":
                end = s.text.find("*/", s.i + 2)
                if end == -1:
                    s.error("Comentario sin cerrar")
                for line in s.text[s.i + 2:end].splitlines():
                    self.comments.append(line.strip().lstrip("*").strip())
                s.i = end + 2
                continue
            return

    def sep(self, close: str):
        """Tras un elemento: coma (opcional en SNBT) o el cierre."""
        self.ws()
        if self.s.peek() == ",":
            self.s.i += 1
            self.ws()
            return
        if self.s.peek() == close:
            return
        if self.flavor == "snbt":
            return
        self.s.error(f"Se esperaba «,» o «{close}»")

    def key(self) -> str:
        s = self.s
        ch = s.peek()
        if ch in "\"'":
            start = s.i
            _scan_quoted(s, ch)
            return self.decode_string(s.text[start:s.i])
        pattern = _SNBT_BARE if self.flavor == "snbt" else _IDENT
        m = pattern.match(s.text, s.i)
        if not m:
            s.error("Clave no válida")
        s.i = m.end()
        return m.group(0)

    def decode_string(self, raw: str) -> str:
        quote = raw[0]
        body = raw[1:-1]
        if quote == "'":
            body = body.replace("\\'", "'").replace('"', '\\"')
        try:
            return json.loads('"' + body + '"')
        except json.JSONDecodeError:
            return body

    def value(self, section: str, key: str):
        """Lee un valor. Devuelve (valor python, tipo de elemento, estilo) para los sencillos."""
        s = self.s
        ch = s.peek()
        if ch == "{":
            s.i += 1
            self.comments = []
            self.ws()
            while s.peek() != "}":
                if s.i >= s.n:
                    s.error("Falta cerrar «}»")
                comments = self.comments
                self.comments = []
                name = self.key()
                self.ws()
                if s.peek() != ":":
                    s.error("Se esperaba «:»")
                s.i += 1
                self.ws()
                start = s.i
                child_section = f"{section}.{key}" if section and key else (key or section)
                result = self.value(child_section, name)
                end = s.i
                if result is not None:
                    value, style = result
                    _make_field(self.fields, section=child_section, key=name, value=value,
                                span=(start, end), text=self.text, comments=comments, style=style)
                self.comments = []
                self.sep("}")
            s.i += 1
            return None
        if ch == "[":
            return self.array(section, key)
        if ch in "\"'":
            start = s.i
            _scan_quoted(s, ch)
            return self.decode_string(s.text[start:s.i]), {"quote": ch}
        if self.flavor == "snbt":
            m = _SNBT_NUM.match(s.text, s.i)
            if m:
                s.i = m.end()
                raw = m.group(0)
                suffix = m.group(1) or ""
                body = raw[:-1] if suffix else raw
                is_float = suffix.lower() in ("f", "d") or not _INT_RE.match(body)
                return (float(body) if is_float else int(body)), {"suffix": suffix, "type": "float" if is_float else "integer"}
            m = _SNBT_BARE.match(s.text, s.i)
            if m:
                s.i = m.end()
                word = m.group(0)
                if word in ("true", "false"):
                    return word == "true", {}
                return word, {"quote": ""}
            s.error("Valor no válido")
        for literal, value in (("true", True), ("false", False), ("null", None)):
            if s.text.startswith(literal, s.i) and not re.match(r"[\w$]", s.text[s.i + len(literal):s.i + len(literal) + 1] or " "):
                s.i += len(literal)
                return (value, {}) if value is not None else None
        m = _JSON_NUM.match(s.text, s.i)
        if m:
            s.i = m.end()
            raw = m.group(0)
            if raw.lower().lstrip("+-").startswith("0x"):
                return None
            if raw.lstrip("+-") in ("Infinity", "NaN"):
                return None
            is_float = not _INT_RE.match(raw)
            return (float(raw) if is_float else int(raw)), {"type": "float" if is_float else "integer"}
        s.error("Valor no válido")

    def array(self, section: str, key: str):
        s = self.s
        s.i += 1
        prefix = ""
        if self.flavor == "snbt":
            m = re.match(r"\s*([BIL])\s*;", s.text[s.i:s.i + 6])
            if m:
                prefix = m.group(1)
                s.i += m.end()
        self.ws()
        items, styles, complex_item, index = [], [], False, 0
        while s.peek() != "]":
            if s.i >= s.n:
                s.error("Falta cerrar «]»")
            if s.peek() in "{[":
                complex_item = True
                self.value(f"{section + '.' if section else ''}{key}[{index}]", "")
            else:
                result = self.value(section, key)
                if result is None:
                    complex_item = True
                else:
                    items.append(result[0])
                    styles.append(result[1])
            index += 1
            self.sep("]")
        s.i += 1
        if complex_item:
            return None
        style = {"prefix": prefix, "quote": next((st.get("quote") for st in styles if st.get("quote") is not None), '"'),
                 "suffix": next((st.get("suffix") for st in styles if st.get("suffix")), "")}
        kinds = {st.get("type") for st in styles if st.get("type")}
        if kinds:
            style["elem_type"] = "float" if "float" in kinds else "integer"
        return items, style


def _json_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _snbt_str(value: str, quote: str) -> str:
    if quote == "" and re.fullmatch(r"[A-Za-z_][A-Za-z0-9._+\-]*", value) and value not in ("true", "false"):
        return value
    return json.dumps(value, ensure_ascii=False)


def _tree_encode(flavor: str):
    def encode(field: dict, value) -> str:
        style = field["_style"]
        suffix = style.get("suffix", "") if flavor == "snbt" else ""
        if field["type"] == "list":
            if flavor == "snbt":
                items = [_encode_elem(field["elem_type"], v, lambda x: _snbt_str(x, style.get("quote", '"')), suffix) for v in value]
                prefix = style.get("prefix", "")
                return "[" + (prefix + "; " if prefix else "") + ", ".join(items) + "]"
            return "[" + ", ".join(_encode_elem(field["elem_type"], v, _json_str) for v in value) + "]"
        if field["type"] in ("string", "enum"):
            return _snbt_str(value, style.get("quote", '"')) if flavor == "snbt" else _json_str(value)
        if field["type"] == "float":
            return _float_text(value) + suffix
        return value.strip() + suffix
    return encode


def _validate_tree(flavor: str):
    def validate(text: str):
        _TreeParser(text, flavor).parse()
    return validate


def _validate_json_strict(text: str):
    try:
        json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigSyntaxError("El archivo no es JSON válido", e.lineno, e.msg)


# ── .cfg de Forge 1.12 (y los que copian su formato) ───────────────────────────

_CFG_FIELD = re.compile(r'^(\s*)([BIDSLF]):("(?:[^"\\]|\\.)*"|[^=<\s]+)\s*(=|<)(.*)$')
_CFG_SECTION = re.compile(r'^\s*("(?:[^"\\]|\\.)*"|[^\s{]+)\s*\{\s*$')
_CFG_TYPES = {"B": "boolean", "I": "integer", "L": "integer", "D": "float", "F": "float", "S": "string"}


def _cfg_scan(text: str, collect: bool) -> list:
    fields: list = []
    stack: list = []
    comments: list = []
    lines = text.split("\n")
    offsets = []
    pos = 0
    for line in lines:
        offsets.append(pos)
        pos += len(line) + 1
    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\r")
        stripped = line.strip()
        if not stripped:
            comments = []
            i += 1
            continue
        if stripped.startswith("#") or stripped.startswith("~CONFIG_VERSION"):
            comments.append(stripped.lstrip("#"))
            i += 1
            continue
        if stripped == "}":
            if not stack:
                raise ConfigSyntaxError("Llave «}» de más", i + 1)
            stack.pop()
            comments = []
            i += 1
            continue
        m = _CFG_SECTION.match(line)
        if m:
            stack.append(m.group(1).strip('"'))
            comments = []
            i += 1
            continue
        m = _CFG_FIELD.match(line)
        if not m:
            raise ConfigSyntaxError("Línea no reconocida", i + 1)
        indent, tcode, key, op, rest = m.groups()
        key = key[1:-1] if key.startswith('"') else key
        kind = _CFG_TYPES[tcode]
        section = ".".join(stack)
        if op == "=":
            start = offsets[i] + lines[i].index(op, len(indent) + 2 + len(m.group(3))) + 1
            end = offsets[i] + len(line)
            raw = text[start:end]
            if collect:
                value = raw if kind == "string" else raw.strip()
                style = {"type": kind}
                if kind != "string" and _check_scalar(kind, value, key):
                    style = {"type": "string"}
                _make_field(fields, section=section, key=key, value=value, span=(start, end),
                            text=text, comments=comments, style=style)
            i += 1
        else:
            if rest.strip():
                raise ConfigSyntaxError("Línea no reconocida", i + 1)
            j = i + 1
            items = []
            while j < len(lines) and lines[j].strip() != ">":
                items.append(lines[j].strip())
                j += 1
            if j >= len(lines):
                raise ConfigSyntaxError("Falta cerrar «>»", i + 1)
            start = offsets[i] + len(lines[i])
            end = offsets[j] + lines[j].index(">")
            if collect:
                _make_field(fields, section=section, key=key, value=[x for x in items if x != ""],
                            span=(start, end), text=text, comments=comments,
                            style={"elem_type": kind, "indent": indent})
            i = j + 1
        comments = []
    if stack:
        raise ConfigSyntaxError("Falta cerrar «}»", len(lines))
    return fields


def _cfg_encode(field: dict, value) -> str:
    if field["type"] == "list":
        indent = field["_style"].get("indent", "")
        inner = indent + "    "
        return "\n" + "".join(inner + v.strip() + "\n" for v in value) + indent
    if field["type"] == "float":
        return _float_text(value)
    if field["type"] in ("string", "enum"):
        return value
    return value.strip()


def _validate_cfg(text: str):
    _cfg_scan(text, collect=False)


# ── .properties e .ini ────────────────────────────────────────────────────────

_KV = re.compile(r"^(\s*)([^=:\s#;!\[][^=:]*?)\s*([=:])[ \t]*(.*?)\s*$")


def _kv_fields(text: str, sections: bool, strict: bool) -> list:
    fields: list = []
    section = ""
    comments: list = []
    pos = 0
    lines = text.split("\n")
    continuation = False
    for number, full in enumerate(lines, 1):
        line = full.rstrip("\r")
        start_of_line = pos
        pos += len(full) + 1
        stripped = line.strip()
        if continuation:
            continuation = line.endswith("\\") and not _escaped(line, len(line) - 1)
            continue
        if not stripped:
            comments = []
            continue
        if stripped[0] in "#!" or (sections and stripped[0] == ";"):
            comments.append(stripped[1:])
            continue
        if sections and stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip()
            comments = []
            continue
        m = _KV.match(line)
        if not m:
            if strict:
                raise ConfigSyntaxError("Línea no reconocida", number)
            comments = []
            continue
        if line.endswith("\\") and not _escaped(line, len(line) - 1):
            continuation = True
            comments = []
            continue
        value = m.group(4)
        start = start_of_line + m.start(4)
        end = start + len(value)
        # Sin tipos en el archivo: se deducen del valor (y se muestra tal cual estaba escrito).
        if value in ("true", "false"):
            kind = "boolean"
        elif _INT_RE.match(value) and len(value) < 19:
            kind = "integer"
        elif _FLOAT_RE.match(value) and "." in value:
            kind = "float"
        else:
            kind = "string"
        _make_field(fields, section=section, key=m.group(2).strip(), value=value,
                    span=(start, end), text=text, comments=comments, style={"type": kind})
        comments = []
    return fields


def _kv_encode(field: dict, value) -> str:
    if field["type"] == "float":
        return _float_text(value)
    return value.strip() if field["type"] != "string" else value


# ── Registro de formatos ──────────────────────────────────────────────────────

_FORGE_CFG_HINT = re.compile(r"^\s*[BIDSLF]:\S", re.M)


def detect_format(filename: str, text: str) -> str | None:
    name = filename.lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    if ext == "toml":
        return "toml"
    if ext == "json":
        return "json"
    if ext in ("json5", "jsonc"):
        return "json5"
    if ext == "snbt":
        return "snbt"
    if ext == "properties":
        return "properties"
    if ext == "ini":
        return "ini"
    if ext == "cfg":
        if _FORGE_CFG_HINT.search(text):
            return "forgecfg"
        try:
            _validate_toml(text)
            if _toml_fields(text):
                return "toml"
        except ConfigSyntaxError:
            pass
        try:
            if _kv_fields(text, sections=True, strict=True):
                return "ini"
        except ConfigSyntaxError:
            pass
    return None


def _fields_for(fmt: str, text: str) -> list:
    if fmt == "toml":
        return _toml_fields(text)
    if fmt in ("json", "json5"):
        return _TreeParser(text, "json5").parse()
    if fmt == "snbt":
        return _TreeParser(text, "snbt").parse()
    if fmt == "forgecfg":
        return _cfg_scan(text, collect=True)
    if fmt == "properties":
        return _kv_fields(text, sections=False, strict=False)
    if fmt == "ini":
        return _kv_fields(text, sections=True, strict=False)
    return []


_ENCODERS = {
    "toml": _toml_encode, "json": _tree_encode("json5"), "json5": _tree_encode("json5"),
    "snbt": _tree_encode("snbt"), "forgecfg": _cfg_encode, "properties": _kv_encode, "ini": _kv_encode,
}
_MULTILINE_OK = {"toml", "json", "json5", "snbt"}


def _validators(fmt: str | None) -> list:
    """Comprobadores de más estricto a más permisivo."""
    if fmt == "toml":
        return [_validate_toml]
    if fmt == "json":
        return [_validate_json_strict, _validate_tree("json5")]
    if fmt == "json5":
        return [_validate_tree("json5")]
    if fmt == "snbt":
        return [_validate_tree("snbt")]
    if fmt == "forgecfg":
        return [_validate_cfg]
    if fmt == "ini":
        return [lambda text: _kv_fields(text, sections=True, strict=True)]
    return []


def _public(field: dict, index: int) -> dict:
    out = {k: v for k, v in field.items() if not k.startswith("_")}
    out["id"] = index
    return out


BOM = "﻿"


def _split_bom(text: str) -> tuple:
    """Algunos mods guardan con BOM (marca UTF-8 al principio): se aparta para
    leer el archivo y se vuelve a poner al guardar."""
    return (BOM, text[1:]) if text.startswith(BOM) else ("", text)


def parse_document(filename: str, text: str) -> dict:
    """Lo que el panel necesita para pintar el formulario de un archivo."""
    text = _split_bom(text)[1]
    fmt = detect_format(filename, text)
    result = {"format": fmt, "format_label": FORMAT_LABELS.get(fmt or "", ""), "sections": [], "error": None,
              "too_big": False, "field_count": 0}
    if fmt is None:
        return result
    try:
        fields = _fields_for(fmt, text)
    except ConfigSyntaxError as e:
        result["error"] = {"message": e.message, "line": e.line, "technical": e.technical}
        return result
    result["field_count"] = len(fields)
    if len(fields) > MAX_FORM_FIELDS:
        result["too_big"] = True
        return result
    sections: dict = {}
    for index, field in enumerate(fields):
        sections.setdefault(field["section"], []).append(_public(field, index))
    result["sections"] = [{"name": name, "fields": items} for name, items in sections.items()]
    return result


def apply_changes(filename: str, text: str, changes: dict) -> str:
    """
    Texto con los valores cambiados. changes es {id: valor nuevo} o {id: {"value",
    "section", "key"}}: con la sección y la clave se comprueba que el id sigue
    siendo el mismo campo (si el archivo cambió por detrás y se guarda igual,
    un id podría señalar otro campo). ChangeError si alguno no vale.
    """
    bom, text = _split_bom(text)
    fmt = detect_format(filename, text)
    if fmt is None or not changes:
        return bom + text
    fields = _fields_for(fmt, text)
    encode = _ENCODERS[fmt]
    errors, edits = [], []
    for raw_id, value in changes.items():
        expected = None
        if isinstance(value, dict):
            expected = (value.get("section"), value.get("key"))
            value = value.get("value")
        try:
            index = int(raw_id)
            field = fields[index]
            if expected and expected != (field["section"], field["key"]):
                raise IndexError
        except (ValueError, IndexError, TypeError):
            errors.append({"id": raw_id, "message": "El archivo ha cambiado: vuelve a abrirlo"})
            continue
        error = check_value(field, value, multiline_ok=fmt in _MULTILINE_OK)
        if error:
            errors.append({"id": index, "message": error})
            continue
        edits.append((field["_span"], encode(field, value)))
    if errors:
        raise ChangeError(errors)
    for (start, end), new in sorted(edits, key=lambda e: e[0][0], reverse=True):
        text = text[:start] + new + text[end:]
    return bom + text


def validate_change(filename: str, old_text: str | None, new_text: str) -> dict:
    """
    ¿Se puede guardar new_text? Usa el comprobador más estricto que acepte el
    texto de antes (un archivo nuevo o que ya estaba mal no impide guardar).
    Devuelve {"ok", "checked", "error"}.
    """
    if old_text is not None:
        old_text = _split_bom(old_text)[1]
    new_text = _split_bom(new_text)[1]
    fmt = detect_format(filename, old_text if old_text is not None else new_text)
    for validator in _validators(fmt):
        if old_text is not None:
            try:
                validator(old_text)
            except ConfigSyntaxError:
                continue
        try:
            validator(new_text)
        except ConfigSyntaxError as e:
            return {"ok": False, "checked": True,
                    "error": {"message": e.message, "line": e.line, "technical": e.technical}}
        return {"ok": True, "checked": True, "error": None}
    return {"ok": True, "checked": False, "error": None}
