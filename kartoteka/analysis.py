"""Static inspection of the transcluded part of an ruwiki infobox."""

import re
from collections import Counter

import mwparserfromhell as mw
import regex
from mwparserfromhell.nodes import Argument, Comment, Template, Text


SERVICE = ("from", "nocat", "nocoord")
HEADING_OPTIONS = {"название", "заголовок", "автооформление заголовка"}
COORDINATE_OPTIONS = ("lat_deg", "lat_min", "lat_sec", "lat_dir", "lon_deg", "lon_min", "lon_sec", "lon_dir",
                      "region", "CoordScale", "nocatcoord")
EXAMPLE_EXCLUDE = ("Викисклад", "викисклад", "автооформление заголовка", *COORDINATE_OPTIONS, "from", "nocat")
POSITION = re.compile(r"[1-9][0-9]*\Z")
PATROL_CHECK = re.compile(r"(?:.+[/:]\s*)?общие проверки", re.I)
FIELD = re.compile(r"(текст|вверху|изображение|подпись|внизу|блок|модуль)(\d*)\Z")
DECLARATION = re.compile(r"викиданные(\d+)\Z")
ROW_ARGUMENT = re.compile(r"(метка|текст|викиданные|заголовок|блок|класс|стиль_заголовка|стиль_текста|стиль_метки)([1-9][0-9]{0,5})\Z")
SELECTOR = re.compile(r"(P[1-9]\d*)(?![\w])", re.I)
EXTERNAL_LINK_OPEN = re.compile(r"(?<!\[)\[(?=(?:https?:)?//)", re.I)
TEMPLATE_OPEN = re.compile(r"\{\{(?!\{)\s*([^|{}\r\n]+?)\s*(?=\||\}\})")
IF_BRANCHES = {"#if": ("1", "2"), "#ifeq": ("2", "3"), "#ifexpr": ("1", "2"), "#ifexist": ("1", "2")}
# Ignore comparison signs in simple #ifexpr tests only. mwparserfromhell
# otherwise treats the test as text and may close the outer card too early.
IFEXPR_TEST = re.compile(r"\{\{\s*#ifexpr\s*:(?:[^{}|]|\{\{\{[^{}]*\}\}\})*(?=\|)", re.I)
COMPARISONS = str.maketrans("<>", "‹›")
# These shared date helpers display argument 1 and use argument 2 to calculate age.
DATE_HELPERS = {"Wikidata/p569": ("P569",), "Wikidata/p570": ("P570",)}
PLURAL_SWITCH = "Wikidata plural switch"
NUMBER_SWITCH = "Wikidata number switch"
GENDER_SWITCH = "Wikidata gender switch"
IMAGE_HELPER = "Карточка/изображение"
IMAGE_OPTIONS = frozenset({"size", "caption", "alt", "border"})


def template_name(name):
    name = " ".join(str(name).strip().replace("_", " ").split())
    prefix, separator, suffix = name.partition(":")
    if separator and prefix.casefold() in {"шаблон", "template", "ш"}:
        name = suffix.strip()
    return name[:1].upper() + name[1:]


def transcluded_view(source, *, map_offsets=False):
    offsets = range(len(source)) if map_offsets else None
    preserved = {}

    def assemble(parts):
        nonlocal source, offsets
        source = "".join(source[left:right] if replacement is None else replacement
                         for left, right, replacement in parts)
        if offsets is not None:
            offsets = [index for left, right, replacement in parts
                       for index in (offsets[left:right] if replacement is None else [offsets[left]] * len(replacement))]

    def remove(pattern, flags, substitute=lambda match: ""):
        parts = []
        cursor = 0
        for match in re.finditer(pattern, source, flags):
            parts.extend(((cursor, match.start(), None), (match.start(), match.end(), substitute(match))))
            cursor = match.end()
        if parts:
            assemble([*parts, (cursor, len(source), None)])

    def mask(match):
        if match.group("tag"):
            if map_offsets:
                preserved[match.start()] = match.end()
            return " "
        return ""

    remove(r"<!--.*?(?:-->|\Z)|<(?P<tag>nowiki|pre|syntaxhighlight|source)\b(?:[^>]*?/\s*>|[^>]*>.*?</(?P=tag)\s*>)",
           re.I | re.S, mask)
    selected = [(match.start(1), match.end(1), None) for match in
                re.finditer(r"<onlyinclude\s*>(.*?)</onlyinclude\s*>", source, re.I | re.S)]
    if selected:
        assemble(selected)
    remove(r"<noinclude\s*>.*?(?:</noinclude\s*>|\Z)", re.I | re.S)
    remove(r"</?(?:includeonly|noinclude)\s*/?\s*>", re.I)
    return source, offsets, preserved


def transcluded(source):
    return mw.parse(transcluded_view(source)[0])


def argument_name(argument):
    if any(not isinstance(node, (Text, Comment)) for node in argument.name.nodes):
        return ""
    return argument.name.strip_code().strip()


def groups(code, *, ignored=frozenset(), excluded_names=frozenset()):
    """Return input chains in source order. A default consisting of one argument is a fallback."""
    result = {}
    for argument in code.filter_arguments(recursive=mw.wikicode.Wikicode.RECURSE_OTHERS):
        if id(argument) in ignored:
            continue
        names = []
        while isinstance(argument, Argument):
            name = argument_name(argument)
            if name and name not in excluded_names:
                names.append(name)
            default = argument.default
            nodes = [] if default is None else [
                node for node in default.nodes if not isinstance(node, Comment) and str(node).strip()
            ]
            if len(nodes) != 1 or not isinstance(nodes[0], Argument):
                break
            argument = nodes[0]
        if names:
            aliases = result.setdefault(names[0], [])
            aliases.extend(name for name in dict.fromkeys(names[1:]) if name != names[0] and name not in aliases)
        if default is not None:
            for name, aliases in groups(default, ignored=ignored, excluded_names=excluded_names).items():
                existing = result.setdefault(name, [])
                existing.extend(alias for alias in aliases if alias not in existing)
    return result


def field_groups(code, *, excluded_names=frozenset()):
    context_arguments = {
        id(argument)
        for call in code.filter_templates()
        if template_name(call.name) in DATE_HELPERS and call.has(2)
        for argument in call.get(2).value.filter_arguments()
    }
    return groups(code, ignored=context_arguments, excluded_names=excluded_names)


def image_option_arguments(code, template_names, option_names):
    return {
        id(argument)
        for call in code.filter_templates()
        if template_name(call.name) in template_names
        for param in call.params
        if str(param.name).strip() in option_names
        for argument in param.value.filter_arguments()
    }


def primary_with_guarded_suffix(value, excluded_names):
    """Recognize a displayed input followed by fragments shown only with that input."""
    def significant(code):
        return [node for node in code.nodes if not isinstance(node, Text) or str(node).strip()]

    nodes = significant(value)
    if len(nodes) < 2 or not isinstance(nodes[0], Argument):
        return None
    primary = groups(mw.parse(str(nodes[0])), excluded_names=excluded_names)
    if len(primary) != 1:
        return None
    for node in nodes[1:]:
        if not isinstance(node, Template):
            return None
        function, _, condition = str(node.name).partition(":")
        if function.strip().casefold() != "#if" or not node.has(1) or (node.has(2) and str(node.get(2).value).strip()):
            return None
        check = mw.parse(condition.strip())
        if len(check.nodes) != 1 or not isinstance(check.nodes[0], Argument) or groups(check, excluded_names=excluded_names) != primary:
            return None
    return primary


def plural_field(label, value, local, plural_names, number_names):
    labels = [call for call in label.filter_templates()
              if template_name(call.name) in plural_names and all(call.has(i) for i in (2, 3, 4))]
    checks = [call for call in value.filter_templates(recursive=False)
              if template_name(call.name) in number_names and all(call.has(i) for i in (2, 3))]
    if len(labels) != 1 or len(checks) != 1:
        return None
    switch, = labels
    check, = checks

    def input_names(code):
        return list(dict.fromkeys(name for argument in code.filter_arguments()
                                  if (name := argument_name(argument)) and name not in SERVICE))

    label_input = switch.get(2).value
    names = input_names(label_input)
    left, right = (input_names(check.get(i).value) for i in (2, 3))
    known = {name for main, aliases in local.items() for name in (main, *aliases)}
    if not left or not right or len(known) < 2 or set(names) != set(left + right) or set(names) != known:
        return None
    if any(len(field_groups(check.get(key).value)) != 1 for key in (2, 3)):
        return None
    # When the label uses the same number switch, branch 3 is its singular input.
    if any(template_name(call.name) in number_names for call in label_input.filter_templates(recursive=False)):
        names = list(dict.fromkeys([*right, *left]))
    main, *aliases = names
    return {main: aliases}


def selected_properties(code):
    """Read selectors, keeping qualifiers out of the set of top-level properties."""
    value = str(code).strip()
    if match := SELECTOR.match(value):
        yield match[1].upper(), value, False
        return
    for node in code.filter_templates(recursive=False):
        function = str(node.name).partition(":")[0].strip().lower()
        if function in IF_BRANCHES:
            values = [node.get(key).value for key in IF_BRANCHES[function] if node.has(key)]
        elif function == "#switch":
            values = [arg.value for arg in node.params if arg.showkey]
        else:
            continue
        for branch in values:
            for pid, selector, _ in selected_properties(branch):
                yield pid, selector, True


def field_heading(label, gender_names, plural_names):
    label = mw.parse(str(label))
    for tag in label.filter_tags(matches=lambda node: str(node.tag).strip().casefold() == "br"):
        label.replace(tag, " ")
    for call in label.filter_templates(recursive=mw.wikicode.Wikicode.RECURSE_OTHERS):
        function = str(call.name).partition(":")[0].strip().lower()
        name = template_name(call.name)
        if name in gender_names:
            keys = ("2", "3", "4")
        elif name in plural_names:
            keys = ("3", "4")
        else:
            keys = IF_BRANCHES.get(function, ())
        if keys:
            captions = dict.fromkeys(field_heading(call.get(key).value, gender_names, plural_names)
                                     for key in keys if call.has(key))
            label.replace(call, " / ".join(filter(None, captions)))
    return " ".join(label.strip_code().split())


def manual_fallbacks(code):
    """Map Wikidata calls in an else branch to its matching manual input."""
    owners = {}
    for call in code.filter_templates():
        function, _, condition = str(call.name).partition(":")
        if function.strip().lower() != "#if" or not call.has(1) or not call.has(2):
            continue
        nodes = mw.parse(condition.strip()).nodes
        if len(nodes) != 1 or not isinstance(nodes[0], Argument):
            continue
        arg = nodes[0]
        if arg.default is None or str(arg.default).strip():
            continue
        name = argument_name(arg)
        if not name or set(groups(call.get(1).value)) - set(SERVICE) != {name}:
            continue
        for nested in call.get(2).value.filter_templates():
            owners[id(nested)] = name
    return owners


def read_bindings(code, wikidata_names, helpers):
    fallbacks = manual_fallbacks(code)
    for call in code.filter_templates():
        name = template_name(call.name)
        if name in wikidata_names and call.has(1):
            own = groups(call.get(2).value) if call.has(2) else {}
            fallback = fallbacks.get(id(call))
            for pid, selector, conditional in selected_properties(call.get(1).value):
                yield pid, selector, "Wikidata", conditional or bool(fallback), own or ({fallback: []} if fallback else {})
        elif properties := DATE_HELPERS.get(name, helpers.get(name)):
            own = groups(call.get(1).value) if call.has(1) else {}
            for pid in properties:
                yield pid, pid, name, False, own


def alphabetic(name):
    return service_order(name), name.casefold().replace("ё", "е\u0001"), name


def service_order(name):
    return SERVICE.index(name) + 1 if name in SERVICE else 0


def lua_pattern_matches(pattern, name):
    """Match the common character-class subset. Return None for unsupported Lua constructs."""
    classes = {"a": r"\p{L}", "c": r"\p{Cc}", "d": r"\p{Nd}", "g": r"[\p{L}\p{M}\p{N}\p{P}\p{S}]",
               "l": r"\p{Ll}", "p": r"\p{P}", "s": r"\s", "u": r"\p{Lu}", "w": r"[\p{L}\p{N}]", "x": "[0-9a-fA-F]", "z": r"\x00"}
    translated = []
    in_set = False
    iterator = iter(pattern)
    for char in iterator:
        if char == "%":
            escape = next(iterator, "")
            if escape in classes:
                character_class = classes[escape]
                translated.append(character_class[1:-1] if in_set and character_class.startswith("[") else character_class)
            elif not escape or escape.isalnum():
                return None  # Frontier/balanced patterns, backreferences and complements need Lua.
            else:
                translated.append(regex.escape(escape))
        elif char == "[" and not in_set:
            in_set = True
            translated.append(char)
        elif char == "]" and in_set:
            in_set = False
            translated.append(char)
        elif in_set:
            translated.append(regex.escape(char) if char in "[\\" else char)
        elif char == "-":
            translated.append("*?")
        elif char in r"\{}|" or (char == "?" and translated and translated[-1] == "("):
            translated.append(regex.escape(char))
        else:
            translated.append(char)
    if in_set:
        return None
    try:
        return bool(regex.fullmatch("".join(translated), name, timeout=0.02))
    except (regex.error, TimeoutError):
        return None


def analyze_cfup(tree, names, uncertain, excluded_names):
    calls = []
    expected = set(names)
    for call in tree.filter_templates():
        function = " ".join(str(call.name).replace("_", " ").lower().split())
        if re.fullmatch(r"#invoke\s*:\s*(?:(?:модуль|module)\s*:\s*)?check for unknown parameters", function) is None:
            continue
        if not call.params or str(call.params[0].value).strip() != "check":
            continue
        implicit = 1
        positions = {}
        named = {}
        listed = set()
        duplicates = []
        for arg in call.params[1:]:
            key = str(arg.name).strip() if arg.showkey else str(implicit)
            implicit += not arg.showkey
            value = str(arg.value).strip()
            if POSITION.fullmatch(key):
                positions[key] = value
                if value and value not in excluded_names:
                    if value in listed:
                        duplicates.append(value)
                    listed.add(value)
            else:
                named[key] = value
        values = list(dict.fromkeys(value for value in positions.values() if value and value not in excluded_names))
        known = {value for value in values if "{{" not in value}
        patterns = [value for key, value in named.items() if re.fullmatch(r"regexp[1-9]\d*", key)]
        matches = {name: [lua_pattern_matches(pattern, name) for pattern in patterns] for name in expected - known}
        deferred = {name for name, results in matches.items() if None in results and True not in results}
        expressions = set(values) - known
        possibly_extra = known - expected if uncertain else set()
        unverified = deferred | expressions | possibly_extra
        notes = []
        if expressions:
            notes.append("Отмеченные выражения вычисляются при включении шаблона и могут добавлять имена в список.")
        if deferred:
            notes.append("Для отмеченных имён нужно проверить совпадение с Lua-шаблоном из настроек модуля.")
        if possibly_extra:
            notes.append("Часть отмеченных имён не видна в исходнике. Проверьте, используют ли их вложенные вызовы.")
        calls.append({
            "known": values, "settings": named, "duplicates": sorted(duplicates, key=alphabetic),
            "missing": sorted((name for name, results in matches.items() if not any(results) and None not in results), key=alphabetic) if len(known) == len(values) else [],
            "extra": sorted(set() if uncertain else known - expected, key=alphabetic),
            "unverified": sorted(unverified, key=alphabetic), "uncertain": bool(unverified), "notes": notes,
        })
    names = sorted(expected, key=alphabetic)
    return {"calls": calls, "expected": names, "snippet": "| " + " | ".join(names) if names else ""}


def argument_end(source, start, end):
    """Keep comments and complete wrappers that belong to the argument."""
    tag = re.compile(r"<(/?)(includeonly|onlyinclude|noinclude)\s*(/?)>", re.I)
    balance = Counter()
    for match in tag.finditer(source, start, end):
        if not match[3]:
            balance[match[2].lower()] += -1 if match[1] else 1
    while True:
        end = re.compile(r"(?:[ \t]*<!--.*?-->)*[ \t]*", re.S).match(source, end).end()
        close_at = re.compile(r"\s*").match(source, end).end()
        close = tag.match(source, close_at)
        if not close or not close[1] or balance[close[2].lower()] <= 0:
            return end
        balance[close[2].lower()] -= 1
        end = close.end()


def source_parameters(source, visible, offsets, preserved, card, numbered):
    """Locate top-level arguments in the original source."""
    call = str(card)
    start = visible.find(call)
    if start < 0 or visible.find(call, start + 1) >= 0:
        return {}
    cursor = start + 2 + len(str(card.name))
    params = {}
    for param in card.params:
        end = cursor + 1 + len(str(param))
        if param.showkey:
            last = cursor + len(visible[cursor:end].rstrip()) - 1
            raw_end = max([offsets[last] + 1, *(preserved[index] for index in offsets[last + 1:end] if index in preserved)])
            key = str(param.name).strip()
            params[key] = (param, cursor, argument_end(source, offsets[cursor], raw_end))
            if match := ROW_ARGUMENT.fullmatch(key):
                numbered.append((match[2], param, cursor))
        cursor = end
    return params


def field_drafts(source, visible, offsets, params, numbers):
    """Locate the logical field blocks and the insertion in the original source."""

    def line_indent(begin):
        left = visible.rfind("\n", 0, begin)
        indent = visible[left + 1:begin]
        return (indent if not indent.strip() else None), left

    drafts = {}
    for number in numbers:
        field, needle = f"текст{number}", f"викиданные{number}"
        param, field_start, field_end = params[field]
        keys = [key for key in (f"метка{number}", field, needle) if key in params]
        name = str(param.name)
        indent = re.match(r"[ \t]*", name)[0]
        line_prefix, line_start = line_indent(field_start)
        columns = {}
        if line_prefix is not None:
            for key in keys:
                current, begin, _ = params[key]
                left, _ = line_indent(begin)
                argument_name = str(current.name)
                if left is not None and "\n" not in argument_name:
                    columns[key] = len((left + "|" + argument_name).expandtabs(8))
        new_column = len(((line_prefix or "") + "|" + indent + needle).expandtabs(8))
        target_column = max(new_column + 1, *columns.values()) if columns else None

        padding = {}
        for key, column in columns.items():
            if column < target_column:
                current, begin, _ = params[key]
                padding[key] = (offsets[begin + 1 + len(str(current.name))], " " * (target_column - column))

        def block_part(key, start, end):
            at, spaces = padding.get(key, (start, ""))
            line_start = source.rfind("\n", 0, start) + 1
            if not source[line_start:start].strip():
                start = line_start
            return source[start:at] + spaces + source[at:end]

        blocks = []
        for key in keys:
            if key != needle:
                _, begin, end = params[key]
                blocks.append(block_part(key, offsets[begin], end).rstrip())
        if needle in params:
            wd_param, begin, end = params[needle]
            position = offsets[begin + 1 + len(str(wd_param.name))] + 1
            position += len(re.match(r"[ \t]*", source[position:])[0])
            before = block_part(needle, offsets[begin], position)
            after = source[position:end].rstrip()
            suffix = " " if after.startswith("<!--") else ""
            blocks.append(before)
            drafts[number] = {"at": position, "prefix": "", "suffix": suffix,
                              "blockBefore": "\n".join(blocks), "blockAfter": suffix + after,
                              "padding": list(padding.values())}
            continue

        gap = " " * (target_column - new_column) if target_column is not None else (" " if name != name.rstrip() else "")
        value_gap = re.match(r"[ \t]*", str(param.value))[0]
        declaration = f"|{indent}{needle}{gap}={value_gap}"
        line_break = ""
        if line_prefix is not None:
            newline = "\r\n" if line_start >= 1 and visible[line_start - 1] == "\r" else "\n"
            line_break = newline + line_prefix
        blocks.append((line_prefix or "") + declaration)
        drafts[number] = {"at": field_end, "prefix": line_break + declaration, "suffix": "",
                          "blockBefore": "\n".join(blocks), "blockAfter": "", "padding": list(padding.values())}
    return drafts


def new_field_anchor(visible, params, last_masked_link=-1):
    numbers = [match[1] for key in params if (match := re.search(r"([0-9]+)$", key))]
    last_slot = next((key for key in reversed(params) if ROW_ARGUMENT.fullmatch(key)), None)
    if last_slot is None or any(len(number) > 6 for number in numbers):
        return None
    param, start, end = params[last_slot]
    if start <= last_masked_link:
        return None
    left = visible.rfind("\n", 0, start)
    prefix = visible[left + 1:start]
    newline = "\r\n" if left > 0 and visible[left - 1] == "\r" else "\n"
    indent = re.match(r"[ \t]*", str(param.name))[0]
    column = len(str(param.name).expandtabs(8)) - len(indent.expandtabs(8))
    return {"at": end, "nextNumber": max(map(int, numbers)) + 1,
            "newline": newline, "linePrefix": prefix if not prefix.strip() else "", "indent": indent,
            "column": column if column <= 48 else 0}


def new_field_rows(source, offsets, params, numbered, gender_names, plural_names, excluded_names):
    rows = {}
    for digits, param, start in numbered:
        number = int(digits)
        suffix = start + 1 + len(str(param.name).rstrip()) - len(digits)
        at = offsets[suffix]
        if source[at:at + len(digits)] != digits:
            return []
        pipe = offsets[start]
        line_start = source.rfind("\n", 0, pipe) + 1
        inline = bool(source[line_start:pipe].strip())
        row = rows.setdefault(number, {"number": number, "before": pipe if inline else line_start, "inline": inline, "keys": []})
        spaces = re.match(r" *", source[at + len(digits):])[0]
        row["keys"].append((at, len(spaces)))
    for number, row in rows.items():
        for prefix in ("заголовок", "метка", "текст", "блок"):
            if field := params.get(f"{prefix}{number}"):
                label = (field_heading(field[0].value, gender_names, plural_names) if prefix in {"заголовок", "метка"}
                         else next(iter(groups(field[0].value, excluded_names=excluded_names)), ""))
                if label:
                    row["label"] = label
                    break
        row.setdefault("label", f"Строка {number}")
    return sorted(rows.values(), key=lambda row: row["number"])


def condition_parameters(calls, arguments):
    """Only direct tests count. A parameter printed in any branch is still a value."""
    tests = {}
    plain_if = set()
    adjacent = set()
    for call in calls:
        kind = str(call.name).partition(":")[0].strip().lower()
        if kind not in IF_BRANCHES and kind != "#switch":
            continue
        operands = [call.name]
        if kind == "#ifeq" and call.has(1):
            operands.append(call.get(1).value)
        for operand in operands:
            args = operand.filter_arguments(recursive=False)
            plain = kind in {"#if", "#switch"} and all(
                isinstance(node, Argument) or (isinstance(node, Text) and str(node).strip().lower() in {"", kind + ":"})
                for node in operand.nodes
            )
            simple = plain and all(arg.default is not None and not str(arg.default).strip() for arg in args)
            for arg in args:
                tests[id(arg)] = id(operand)
                if simple:
                    adjacent.add(id(arg))
                if plain and kind == "#if":
                    plain_if.add(id(arg))
    usage = {}
    for arg in arguments:
        usage.setdefault(argument_name(arg), set()).add(id(arg))
    conditions = {name: {tests[key] for key in ids} for name, ids in usage.items() if name and ids <= tests.keys()}
    peers = {name: operands for name, operands in conditions.items() if usage[name] <= adjacent}
    return conditions.keys(), peers, {name for name in conditions if usage[name] <= plain_if}


def alias_expression(names, parallel=False):
    if parallel:
        return "".join("{{{" + name + "|}}}" for name in names)
    return "".join("{{{" + name + "|" for name in names) + "}}}" * len(names)


def rewrite_aliases(card, changes):
    """Apply edits only to complete fallback chains in the transcluded source."""
    source = card["source"]["text"]
    visible, offsets, _ = transcluded_view(source, map_offsets=True)
    rows = {row["name"]: row for row in card["rows"] if row.get("editableChain")}
    if not isinstance(changes, list) or not 1 <= len(changes) <= 64:
        raise ValueError
    edits = []
    added = set(card["inputs"])
    growth = 0
    for change in changes:
        if not isinstance(change, dict) or not isinstance(change.get("name"), str):
            raise ValueError
        row = rows.get(change["name"])
        names = change.get("names")
        if not row or not isinstance(names, list) or not 1 <= len(names) <= 32 or not all(
            isinstance(name, str) and name == name.strip() and re.fullmatch(r"[^{}|\[\]<>\x00-\x1f]{1,200}", name)
            for name in names
        ):
            raise ValueError
        original = [row["name"], *row["aliases"]]
        if len(set(names)) != len(names) or not set(original) <= set(names) or (set(names) - set(original)) & added:
            raise ValueError
        added.update(names)
        before = alias_expression(original)
        after = alias_expression(names, row.get("conditionOnly"))
        for match in re.finditer(re.escape(before), visible):
            start, end = offsets[match.start()], offsets[match.end() - 1] + 1
            growth += len(after) - len(before)
            if growth > 65536 or source[start:end] != before:
                raise ValueError
            edits.append((start, end, after))
    parts = []
    cursor = 0
    for start, end, after in sorted(edits):
        if start < cursor:
            raise ValueError
        parts.extend((source[cursor:start], after))
        cursor = end
    return "".join(parts) + source[cursor:]


def analyze(source, card_names, wikidata_names, helpers, plural_names=frozenset({PLURAL_SWITCH}),
            number_names=frozenset({NUMBER_SWITCH, "Проверка значения"}), gender_names=frozenset({GENDER_SWITCH}),
            image_names=frozenset({IMAGE_HELPER, "Форматирование изображения"})):
    visible, offsets, preserved = transcluded_view(source, map_offsets=True)
    visible = IFEXPR_TEST.sub(lambda match: match[0].translate(COMPARISONS), visible)
    tree = mw.parse(visible)
    cards = [call for call in tree.filter_templates() if template_name(call.name) in card_names]
    recovered = False
    last_masked_link = -1
    if not cards:
        declared = any(template_name(match[1]) in card_names for match in TEMPLATE_OPEN.finditer(visible))
        if not declared:
            return {"supported": False}
        # A nested #ifexpr with "<=" can prevent parsing the enclosing template.
        # The substitute has the same length, so offsets still point into the source.
        comparison_view = visible.replace("<=", "≤ ")
        # A link may start in one parser-function branch and close outside it.
        # Mask the link openers in the parser view while retaining source offsets.
        link_view = EXTERNAL_LINK_OPEN.sub(" ", visible)
        repairs = [(comparison_view, False), (link_view, True)]
        if comparison_view != visible and link_view != visible:
            repairs.append((EXTERNAL_LINK_OPEN.sub(" ", comparison_view), True))
        for repaired, links_masked in repairs:
            if repaired == visible:
                continue
            repaired_tree = mw.parse(repaired)
            cards = [call for call in repaired_tree.filter_templates() if template_name(call.name) in card_names]
            if cards:
                if links_masked:
                    last_masked_link = max(match.start() for match in EXTERNAL_LINK_OPEN.finditer(visible))
                visible, tree, recovered = repaired, repaired_tree, links_masked
                break
        if not cards:
            return {"supported": False, "analysisFailed": True}
    all_args = tree.filter_arguments()
    template_calls = tree.filter_templates()
    conditions, peers, plain_if = condition_parameters(template_calls, all_args)
    uses = Counter(argument_name(arg) for arg in all_args)
    expressions = Counter(str(arg) for arg in all_args)
    first_position = {id(arg) for arg in all_args if argument_name(arg) == "1"}
    patrol_only_position = bool(first_position) and first_position <= {
        id(arg)
        for call in template_calls if PATROL_CHECK.fullmatch(template_name(call.name))
        for param in call.params
        for code in (param.name, param.value)
        for arg in code.filter_arguments()
    }
    excluded_names = {"1"} if patrol_only_position else set()
    inputs = list(dict.fromkeys(name for arg in all_args if (name := argument_name(arg)) and name not in excluded_names))
    implicit_modules = list(dict.fromkeys(
        str(call.name).partition(":")[2].strip() + "." + str(call.params[0].value).strip()
        for call in template_calls
        if str(call.name).strip().lower().startswith("#invoke:")
        and len(call.params) == 1
        and "unknown parameters" not in str(call.name).lower()
    ))
    source_notes = []
    if recovered:
        source_notes.append("Разметка с разорванной внешней ссылкой потребовала повторного разбора. Сверьте имена рядом с этой ссылкой.")
    dynamic_names = any(not argument_name(arg) for arg in all_args)
    if dynamic_names:
        source_notes.append("В шаблоне есть вычисляемые имена параметров. Они определяются при включении карточки.")
    if implicit_modules:
        source_notes.append("Статическая проверка не видит аргументы, которые могут читать модули: " + ", ".join(implicit_modules) + ".")
    uncertain = bool(source_notes)
    image_arguments = image_option_arguments(tree, image_names, IMAGE_OPTIONS | {"2"})
    rows = {}
    targets = {}
    for card in cards:
        slots = {str(arg.name).strip(): arg.value for arg in card.params}
        occurrences = Counter(str(arg.name).strip() for arg in card.params)
        fields = [key for key in slots if FIELD.fullmatch(key)]
        fields.extend(f"текст{m[1]}" for key in slots if (m := DECLARATION.fullmatch(key)) and f"текст{m[1]}" not in fields)
        for key in fields:
            kind, number = FIELD.fullmatch(key).groups()
            value = slots.get(key, mw.parse(""))
            if kind == "изображение":
                image_arguments.update(image_option_arguments(value, wikidata_names, IMAGE_OPTIONS))
            label = slots.get(f"метка{number}", mw.parse("")) if kind == "текст" else mw.parse("")
            heading = field_heading(label, gender_names, plural_names)
            label_templates = {template_name(call.name) for call in label.filter_templates()}
            switches = {}
            if label_templates & plural_names:
                switches["numberSwitch"] = True
            if label_templates & gender_names:
                switches["genderSwitch"] = True
            local = field_groups(value, excluded_names=excluded_names)
            if key != "модуль":
                local = {name: aliases for name, aliases in local.items() if name not in SERVICE}
            plural = plural_field(label, value, local, plural_names, number_names) if kind == "текст" else None
            if plural:
                local = plural
            field = {"slot": key, "heading": heading}
            bindings = list(read_bindings(value, wikidata_names, helpers))
            if (kind == "текст" and len(local) > 1 and not bindings
                    and (primary := primary_with_guarded_suffix(value, excluded_names))):
                local = primary
            declaration = slots.get(f"викиданные{number}") if kind == "текст" else None
            if declaration is not None:
                owner = local if len(local) == 1 else {}
                bindings.extend((pid, selector, f"викиданные{number}", conditional, owner) for pid, selector, conditional in selected_properties(declaration))
            if (len(cards) == len(local) == 1 and kind == "текст" and POSITION.fullmatch(number)
                    and not bindings and occurrences[key] == 1 and occurrences[f"викиданные{number}"] <= 1
                    and (declaration is None or not str(declaration).strip())
                    and not any(template_name(call.name) in wikidata_names for call in value.filter_templates())):
                targets[next(iter(local)), key] = {"number": int(number), "replace": declaration is not None}
            for name, aliases in local.items():
                if name in conditions:
                    continue
                row = rows.setdefault((name, ""), {"name": name, "aliases": [], "fields": [], "properties": []})
                row.update(switches)
                row["aliases"].extend(alias for alias in aliases if alias not in row["aliases"])
                if field not in row["fields"]:
                    row["fields"].append(field)
            for pid, selector, via, conditional, owners in bindings:
                for name in owners or {None: []}:
                    if name in conditions:
                        continue
                    if name is not None and name not in local:
                        name = next((main for main, aliases in local.items() if name in aliases), name)
                    if name not in local and name is not None:
                        continue
                    entry = rows.setdefault((name, "" if name else key), {"name": name, "aliases": [], "fields": [field], "properties": []})
                    entry.update(switches)
                    info = dict(id=pid, via=via, selector=selector, conditional=conditional, field=key, heading=heading, **switches)
                    if info not in entry["properties"]:
                        entry["properties"].append(info)

    occupied = {name for row in rows.values() for name in ([row["name"]] + row["aliases"])}
    for name, aliases in groups(tree, excluded_names=excluded_names).items():
        if name not in occupied:
            rows[(name, "")] = {"name": name, "aliases": [alias for alias in aliases if alias not in occupied], "fields": [], "properties": []}
            occupied.update((name, *aliases))

    image_options = set(inputs) - {argument_name(arg) for arg in all_args if id(arg) not in image_arguments}
    potential = []
    for row in rows.values():
        name = row["name"]
        if name in conditions:
            row["conditionOnly"] = True
            row["conditionPeers"] = [other for other in peers if other != name and peers[other] == peers.get(name)]
        if name and (name not in conditions or name in plain_if):
            chain = [name, *row["aliases"]]
            expression = alias_expression(chain)
            if (expressions[expression] and all(uses[key] == expressions[expression] for key in chain)
                    and visible.count(expression) == expressions[expression] == source.count(expression)):
                row["editableChain"] = True
        if name in HEADING_OPTIONS:
            row["headingOption"] = True
            continue
        if row["name"] == "Подпись" or (
            row["name"] in image_options and all(alias in image_options for alias in row["aliases"])
        ):
            row["imageOption"] = True
            continue
        if row["name"] not in COORDINATE_OPTIONS and len(row["fields"]) == 1 and not row["properties"]:
            target = targets.get((row["name"], row["fields"][0]["slot"]))
            if target:
                potential.append((row, target))
    numbered = []
    params = source_parameters(source, visible, offsets, preserved, cards[0], numbered) if len(cards) == 1 else {}
    if potential and params:
        drafts = field_drafts(source, visible, offsets, params, [target["number"] for _, target in potential])
        for row, target in potential:
            if draft := drafts.get(target["number"]):
                row["wikidataTarget"] = target | {"edit": draft}

    ordered_rows = sorted(rows.values(), key=lambda row: service_order(row["name"]))
    example_names = [row["name"] for row in ordered_rows if row["name"] is not None and row["name"] not in EXAMPLE_EXCLUDE]
    example = "{{Пример с именами параметров | " + " | ".join(example_names) + " }}" if example_names else ""
    result = {"supported": True, "rows": ordered_rows, "inputs": sorted(inputs, key=service_order), "uncertain": uncertain,
              "cfup": analyze_cfup(tree, inputs, uncertain, excluded_names) | {"sourceNotes": source_notes}, "example": example,
              "exampleNames": example_names, "exampleExclude": EXAMPLE_EXCLUDE, "patrolOnlyPosition": patrol_only_position,
              "coordinateOptions": [name for name in COORDINATE_OPTIONS if name in inputs]}
    # A recovered link in an earlier row does not affect a later insertion boundary.
    if not implicit_modules and not dynamic_names and (
        anchor := new_field_anchor(visible, params, last_masked_link)
    ):
        result["newFieldAnchor"] = anchor
        result["newFieldRows"] = new_field_rows(source, offsets, params, numbered, gender_names, plural_names, excluded_names)
    return result
