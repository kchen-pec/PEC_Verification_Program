"""cli-anything-pec: one-shot commands and a REPL over the PEC app."""

import json
import shlex
import sys
from pathlib import Path

import click

from cli_anything.pec.core import compare as compare_mod
from cli_anything.pec.core import project as project_mod
from cli_anything.pec.core.session import Session
from cli_anything.pec.utils import pec_backend as backend
from cli_anything.pec.utils.repl_skin import ReplSkin

VERSION = "1.0.0"
REPL_HELP = {
    "project new|info": "start or inspect a project file",
    "panel set FILE.dxf": "load the panel drawing",
    "part add|list|remove": "manage part drawings",
    "compare": "compare parts with panel details",
    "report export FILE.json": "write the comparison report",
    "bom find BOM.pdf --folder DIR": "find candidate part PDFs",
    "session undo|redo|status": "history",
    "quit": "leave",
}


def emit(ctx, data, text):
    if ctx.obj["json"]:
        click.echo(json.dumps(data, indent=2))
    else:
        click.echo(text)


def session(ctx):
    path = ctx.obj["project"]
    if not path:
        raise ValueError("No project: pass --project FILE (or: project new)")
    return Session.open(path)


def save(ctx, current):
    if not ctx.obj["dry_run"]:
        current.save()


def mutate(ctx, **changes):
    """Apply changes; any new input makes the previous comparison stale."""
    current = session(ctx)
    current.change(dict(current.state, results=None, **changes))
    save(ctx, current)


@click.group(invoke_without_command=True)
@click.option("--json", "use_json", is_flag=True, help="Output as JSON")
@click.option("--project", type=click.Path(dir_okay=False), help="Project file")
@click.option("--dry-run", is_flag=True, help="Do not save the project file")
@click.version_option(VERSION)
@click.pass_context
def cli(ctx, use_json, project, dry_run):
    """Check panel DXF drawings against part drawings with the PEC app."""
    ctx.ensure_object(dict)
    ctx.obj.update(json=use_json, project=project, dry_run=dry_run)
    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


@cli.group("project")
def project_group():
    """Project files."""


@project_group.command("new")
@click.option("-o", "--output", required=True, type=click.Path(dir_okay=False))
@click.option("--force", is_flag=True, help="Replace an existing project")
@click.pass_context
def project_new(ctx, output, force):
    current = Session.new(output, force=force)
    save(ctx, current)
    ctx.obj["created"] = str(current.path.resolve())
    emit(ctx, {"project": ctx.obj["created"]}, f"Project: {current.path}")


@project_group.command("info")
@click.pass_context
def project_info(ctx):
    current = session(ctx)
    state = current.state
    data = {
        "project": str(current.path.resolve()),
        "panel": state["panel"] and state["panel"]["path"],
        "details": list(state["panel"]["data"]["details"])
        if state["panel"]
        else [],
        "parts": [p["number"] for p in state["parts"]],
        "compared": bool(state["results"]),
        "stale_files": project_mod.stale_files(state),
    }
    emit(ctx, data, "\n".join(f"{k}: {v}" for k, v in data.items()))


@cli.group("panel")
def panel_group():
    """Panel drawing."""


@panel_group.command("set")
@click.argument("drawing", type=click.Path(exists=True, dir_okay=False))
@click.pass_context
def panel_set(ctx, drawing):
    session(ctx)  # Fail before the slow extraction if there is no project.
    panel = project_mod.load_panel(drawing)
    mutate(ctx, panel=panel)
    names = list(panel["data"]["details"])
    emit(
        ctx,
        {"panel": panel["path"], "details": names},
        f"{len(names)} details: {', '.join(names)}",
    )


@cli.group("part")
def part_group():
    """Part drawings."""


@part_group.command("add")
@click.argument("drawing", type=click.Path(exists=True, dir_okay=False))
@click.option("--number", help="Part number (default: file name)")
@click.option("--pages", default="all", help="PDF pages: all or 1-3,8")
@click.option(
    "--ocr", default="auto", type=click.Choice(["auto", "always", "never"])
)
@click.option(
    "--extraction",
    type=click.Path(exists=True, dir_okay=False),
    help="extraction.json for a review decisions file",
)
@click.pass_context
def part_add(ctx, drawing, number, pages, ocr, extraction):
    session(ctx)
    part = project_mod.load_part(
        drawing, number, pages=pages, ocr=ocr, extraction=extraction
    )
    parts = session(ctx).state["parts"]
    if any(p["number"] == part["number"] for p in parts):
        raise ValueError(f"Part already loaded: {part['number']}")
    mutate(ctx, parts=parts + [part])
    count = len(part["data"].get("measurements", []))
    emit(
        ctx,
        {
            "number": part["number"],
            "status": part["data"].get("status"),
            "measurements": count,
        },
        f"Added {part['number']}: {count} measurements",
    )


@part_group.command("list")
@click.pass_context
def part_list(ctx):
    rows = [
        {"number": p["number"], "path": p["path"]}
        for p in session(ctx).state["parts"]
    ]
    text = "\n".join(f"{r['number']}  {r['path']}" for r in rows)
    emit(ctx, rows, text or "No parts")


@part_group.command("remove")
@click.argument("number")
@click.pass_context
def part_remove(ctx, number):
    parts = session(ctx).state["parts"]
    kept = [p for p in parts if p["number"] != number]
    if len(kept) == len(parts):
        raise ValueError(f"No such part: {number}")
    mutate(ctx, parts=kept)
    emit(ctx, {"removed": number}, f"Removed {number}")


@cli.command("compare")
@click.option(
    "--mode",
    default="displayed_values",
    type=click.Choice(["displayed_values", "verified"]),
    show_default=True,
)
@click.option(
    "--scope",
    default="cutout_diameter",
    type=click.Choice(["cutout_diameter", "all"]),
    show_default=True,
)
@click.pass_context
def compare_command(ctx, mode, scope):
    """Compare every loaded part with every panel detail."""
    current = session(ctx)
    results = compare_mod.compare(current.state, mode=mode, scope=scope)
    current.state["results"] = results  # Not an undo step.
    save(ctx, current)
    data = compare_mod.summary(results)
    lines = []
    for number, part in data["parts"].items():
        lines.append(f"{number}: {part['status']}")
        lines += [f"  {n}: {s}" for n, s in part["details"].items()]
    emit(ctx, data, "\n".join(lines))


@cli.group("report")
def report_group():
    """Comparison reports."""


@report_group.command("export")
@click.argument("output", type=click.Path(dir_okay=False))
@click.option("--force", is_flag=True, help="Replace an existing file")
@click.pass_context
def report_export(ctx, output, force):
    if ctx.obj["dry_run"]:
        raise ValueError("report export writes a file; remove --dry-run")
    current = session(ctx)
    result = compare_mod.export_report(
        current.state, output, force=force, protected=[current.path]
    )
    emit(ctx, result, f"Report: {result['output']}")


@cli.group("bom")
def bom_group():
    """Actual BOM."""


@bom_group.command("find")
@click.argument("bom", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--folder",
    "folders",
    multiple=True,
    required=True,
    type=click.Path(file_okay=False),
    help="PDF library folder (repeatable)",
)
@click.pass_context
def bom_find(ctx, bom, folders):
    """List each BOM row's candidate part PDFs. Reads only; approves nothing."""
    args = ["bom-find", str(Path(bom).resolve())]
    for folder in folders:
        args += ["--folder", str(Path(folder).resolve())]
    data = backend.run_json(args)
    lines = [f"{len(data['rows'])} rows, {data['pdf_count']} PDFs searched"]
    lines += [f"Search error: {e}" for e in data["errors"]]
    lines += [
        f"{row.get('item')}  {row.get('part_number')}  "
        f"{len(row['candidates'])} candidate(s)"
        for row in data["rows"]
    ]
    emit(ctx, data, "\n".join(lines))


@cli.group("session")
def session_group():
    """Undo, redo and status."""


def _step(ctx, source, target):
    current = session(ctx)
    current.step(source, target)
    save(ctx, current)
    emit(ctx, {source: True}, f"{source.title()} done")


@session_group.command("undo")
@click.pass_context
def session_undo(ctx):
    _step(ctx, "undo", "redo")


@session_group.command("redo")
@click.pass_context
def session_redo(ctx):
    _step(ctx, "redo", "undo")


@session_group.command("status")
@click.pass_context
def session_status(ctx):
    current = session(ctx)
    data = {k: len(current.document[k]) for k in ("undo", "redo")}
    emit(ctx, data, f"undo: {data['undo']}  redo: {data['redo']}")


def split_line(line):
    """Split a REPL line without eating the backslashes in Windows paths."""
    return [
        t[1:-1] if len(t) > 1 and t[0] == t[-1] and t[0] in "\"'" else t
        for t in shlex.split(line, posix=False)
    ]


@cli.command()
@click.pass_context
def repl(ctx):
    """Interactive mode (the default)."""
    skill = Path(__file__).parent / "skills" / "SKILL.md"
    skin = ReplSkin("pec", version=VERSION, skill_path=str(skill))
    skin.print_banner()
    prompt = skin.create_prompt_session()
    options = dict(ctx.obj)
    while True:
        try:
            project = options["project"]
            line = skin.get_input(
                prompt, project_name=Path(project).stem if project else ""
            )
            args = split_line(line)
        except (EOFError, KeyboardInterrupt):
            break
        except ValueError as error:
            skin.error(str(error))
            continue
        if not args:
            continue
        if args[0] in {"quit", "exit"}:
            break
        if args[0] == "help":
            skin.help(REPL_HELP)
            continue
        if args[0] == "repl":
            continue
        flags = ["--json"] if options["json"] else []
        flags += ["--dry-run"] if options["dry_run"] else []
        if options["project"]:
            flags += ["--project", options["project"]]
        state = {}
        try:
            cli.main(flags + args, standalone_mode=False, obj=state)
        except click.ClickException as error:
            skin.error(error.format_message())
        except (ValueError, OSError, KeyError, backend.BackendError) as error:
            skin.error(str(error))
        else:
            # `project new` and a typed --project switch the current project.
            options["project"] = (
                state.get("created")
                or state.get("project")
                or options["project"]
            )
    skin.print_goodbye()


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    try:
        cli.main(argv, prog_name="cli-anything-pec", standalone_mode=False)
    except click.ClickException as error:
        _fail(argv, error.format_message(), error.exit_code)
    except (ValueError, OSError, KeyError, backend.BackendError) as error:
        _fail(argv, str(error), 1)
    except click.Abort:
        sys.exit(130)


def _fail(argv, message, code):
    if "--json" in argv:
        click.echo(json.dumps({"error": message}), err=True)
    else:
        click.echo(f"Error: {message}", err=True)
    sys.exit(code)
