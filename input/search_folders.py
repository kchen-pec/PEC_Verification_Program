"""Parse shared and local PDF search folders without accessing the filesystem."""

import ntpath


def staged_search_folders(roots):
    """Replace the broad Engineering root with the two requested PDF libraries."""
    from input.bom_lookup import DEFAULT_SEARCH_ROOTS

    phil, master = DEFAULT_SEARCH_ROOTS
    engineering = ntpath.dirname(master)
    key = lambda path: ntpath.normcase(ntpath.normpath(str(path))).rstrip('\\')
    standard = {key(p) for p in (*DEFAULT_SEARCH_ROOTS, engineering)}
    roots = list(dict.fromkeys(map(str, roots)))
    if not any(key(root) in standard for root in roots):
        return [('Configured folders', roots)]
    stages = [("Phil's PDF folder", [phil]), ('Master File', [master])]
    extra = [
        root
        for root in roots
        if key(root) not in standard
        and not any(key(root).startswith(key(p) + '\\') for p in (phil, master))
    ]
    if extra:
        stages.append(('Other configured folders', extra))
    return stages


def parse_search_folders(value):
    """Accept one folder per line and legacy semicolon-separated folder lists.

    Double quotes protect semicolons within a folder name. Apostrophes are
    ordinary path characters, including in Phil's Files. Keep the first spelling
    of each Windows path while removing case/slash/trailing-separator duplicates.
    """
    paths, seen, buffer = [], set(), []
    quoted = False
    for character in value + "\n":
        if character == '"':
            quoted = not quoted
        elif character in "\r\n" or (character == ";" and not quoted):
            path = "".join(buffer).strip()
            if path:
                key = ntpath.normcase(ntpath.normpath(path))
                if key.startswith("\\\\"):
                    key = key.rstrip("\\")
                if key not in seen:
                    seen.add(key)
                    paths.append(path)
            buffer = []
            quoted = False
        else:
            buffer.append(character)
    return paths


def format_search_folders(paths):
    """Represent folders as editable lines, preserving literal semicolons."""
    return "\n".join(f'"{path}"' if ";" in path else path for path in paths)
