"""S14a3b: the deployment examples in `deploy/` match the API they deploy.

System Python, no `sqlplus` import: the API sources are read with `ast`, so a
renamed variable, a longer budget or a wider drain window fails here before a
deployment does. `nginx -t` and `systemd-analyze verify` run in
`.github/workflows/deploy-check.yml`.
"""

from __future__ import annotations

import ast
import fnmatch
import importlib.util
import json
import operator
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "api" / "src" / "sqlplus"
DEPLOY = ROOT / "deploy"
ENV_EXAMPLE = DEPLOY / "sqlplus.env.example"
UNITS = DEPLOY / "systemd"
NGINX_CONF = DEPLOY / "nginx" / "sqlplus.conf"
WORKFLOW = ROOT / ".github" / "workflows" / "deploy-check.yml"

# The one install layout of the examples (s14a-deploy.md, docs/DEPLOY.md).
INSTALL = "/opt/sqlplus"
SQLPLUS = f"{INSTALL}/api/.venv/bin/sqlplus"
WEB_DIST = f"{INSTALL}/web/dist"
ENV_FILE = "/etc/sqlplus/sqlplus.env"
SERVICE_USER = "sqlplus"
CERT = "/etc/ssl/sqlplus/fullchain.pem"
CERT_KEY = "/etc/ssl/sqlplus/privkey.pem"

# The units of `sqlplus maintenance <command>`, each started by its timer.
MAINTENANCE = (
    "sqlplus-reap.service",
    "sqlplus-purge.service",
    "sqlplus-alerts.service",
    "sqlplus-metrics.service",
)
# The units that keep files, each in its own state directory.
STATE_ROOT = "/var/lib"
STATE = {
    "sqlplus-revisions.service": "sqlplus/revisions",
    "sqlplus-backup.service": "sqlplus/backups",
}
SERVICES = ("sqlplus.service", *MAINTENANCE, *STATE)
TIMERS = tuple(name.replace(".service", ".timer") for name in SERVICES[1:])
# OnFailure= of every unit a timer starts starts it, with the failed unit's
# name as the instance.
NOTIFY = "sqlplus-notify@.service"
REAP_PERIOD_S = 5 * 60
ALERTS_PERIOD_S = 5 * 60
METRICS_PERIOD_S = 15 * 60
KEEP_DUMPS = 14
# Every binary a unit starts but sqlplus, with its Ubuntu package (None: the
# base system): systemd-analyze verify looks for each on disk.
TOOLS = {
    "/usr/bin/git": "git",
    "/usr/bin/pg_dump": "postgresql-client",
    "/bin/sh": None,
}
# The cap of `sqlplus serve` over the longest stop the code allows: room for
# what no timeout bounds (event loop teardown, executor threads, exit).
STOP_MARGIN_S = 16
# Ordering only: on Ubuntu each cluster unit is Before= this aggregator.
LOCAL_POSTGRESQL = "postgresql.service"
DEPENDENCIES = ("Wants", "Requires", "Requisite", "BindsTo", "PartOf", "Upholds")

# psycopg 3.3.5: `AsyncConnection.cancel_safe(*, timeout=30.0)`. The pin is
# checked below, so an upgrade asks for this number again.
PSYCOPG_PIN = '"psycopg[binary]==3.3.5"'
CANCEL_SAFE_DEFAULT_S = 30.0

HARDENING = {
    "NoNewPrivileges": "yes",
    "CapabilityBoundingSet": "",
    "ProtectSystem": "strict",
    "ProtectHome": "yes",
    "PrivateTmp": "yes",
    "PrivateDevices": "yes",
    "ProtectKernelTunables": "yes",
    "ProtectKernelModules": "yes",
    "ProtectKernelLogs": "yes",
    "ProtectControlGroups": "yes",
    "ProtectClock": "yes",
    "ProtectHostname": "yes",
    "ProtectProc": "invisible",
    "RestrictAddressFamilies": "AF_UNIX AF_INET AF_INET6",
    "RestrictNamespaces": "yes",
    "RestrictRealtime": "yes",
    "RestrictSUIDSGID": "yes",
    "LockPersonality": "yes",
    "RemoveIPC": "yes",
    "SystemCallArchitectures": "native",
    "SystemCallFilter": "@system-service",
    "SystemCallErrorNumber": "EPERM",
    "UMask": "0077",
    "LimitCORE": "0",
}
# Only the units of STATE write, each into its state directory: nothing else
# may open a writable path.
WRITABLE = {
    "ReadWritePaths",
    "ReadWriteDirectories",
    "BindPaths",
    "StateDirectory",
    "CacheDirectory",
    "LogsDirectory",
    "RuntimeDirectory",
}

# Query strings carry report parameters, headers carry cookies and tokens.
FORBIDDEN_LOG_VARIABLES = {
    "request",
    "request_uri",
    "args",
    "query_string",
    "is_args",
    "request_body",
}
FORBIDDEN_LOG_PREFIXES = ("arg_", "cookie_", "http_", "sent_http_")
ALLOWED_UPSTREAM_HEADERS = {"upstream_http_x_sqlplus_trace_id"}
# nginx serves no file and adds no header: the shell keeps one header profile.
FORBIDDEN_NGINX = {
    "root",
    "alias",
    "try_files",
    "autoindex",
    "index",
    "add_header",
    "add_trailer",
    "more_set_headers",
    "expires",
    "proxy_hide_header",
    "proxy_pass_header",
    "proxy_cache",
    "proxy_store",
}
CLEARED_HEADERS = (
    "forwarded",
    "x-forwarded-host",
    "x-forwarded-port",
    "x-forwarded-prefix",
    "x-real-ip",
)


# --- API sources ------------------------------------------------------------

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Pow: operator.pow,
}


def _tree(name: str) -> ast.Module:
    path = SRC / name
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _value(node: ast.expr, names: dict[str, object]) -> object:
    """A literal, integer arithmetic, or an f-string of known names."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        return _BINARY[type(node.op)](
            _value(node.left, names), _value(node.right, names)
        )
    if isinstance(node, ast.JoinedStr):
        parts = []
        for part in node.values:
            if isinstance(part, ast.Constant):
                parts.append(str(part.value))
            elif (
                isinstance(part, ast.FormattedValue)
                and isinstance(part.value, ast.Name)
                and part.value.id in names
            ):
                parts.append(str(names[part.value.id]))
            else:
                raise ValueError(ast.dump(part))
        return "".join(parts)
    raise ValueError(ast.dump(node))


def _assignments(module: ast.Module) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for node in module.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            found[node.target.id] = node.value
    return found


def _module_values(name: str, seed: dict[str, object] | None = None) -> dict:
    values = dict(seed or {})
    for key, node in _assignments(_tree(name)).items():
        try:
            values[key] = _value(node, values)
        except ValueError:
            continue
    return values


def _function(module: ast.AST, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    for node in ast.walk(module):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == name
        ):
            return node
    raise AssertionError(f"no function {name}")


def _class(module: ast.Module, name: str) -> ast.ClassDef:
    for node in ast.walk(module):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    raise AssertionError(f"no class {name}")


def _keywords(call: ast.Call) -> dict[str | None, ast.expr]:
    return {keyword.arg: keyword.value for keyword in call.keywords}


def _config() -> dict:
    """Variables of config.py, their form texts, the required ones, defaults."""
    values = _module_values("config.py", seed=_module_values("keys.py"))
    names = {key: value for key, value in values.items() if key.endswith("_VAR")}
    forms: dict[str, set[str]] = {}
    required: set[str] = set()
    for node in ast.walk(_tree("config.py")):
        # Every failure message is f"{X_VAR} <form>": the variable, then its form.
        if isinstance(node, ast.JoinedStr) and node.values:
            head = node.values[0]
            if (
                isinstance(head, ast.FormattedValue)
                and isinstance(head.value, ast.Name)
                and head.value.id in names
            ):
                rest = ast.JoinedStr(values=node.values[1:])
                text = str(_value(rest, values)).strip()
                forms.setdefault(names[head.value.id], set()).add(text)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_require"
        ):
            required.add(names[node.args[0].id])
    variables = set(names.values())
    defaults = {
        variable: values[f"DEFAULT_{variable.removeprefix('SQLPLUS_')}"]
        for variable in variables
        if f"DEFAULT_{variable.removeprefix('SQLPLUS_')}" in values
    }
    return {
        "names": names,
        "variables": variables,
        "forms": forms,
        "required": required,
        "defaults": defaults,
    }


def _shown(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _position(node: ast.AST) -> tuple[int, int]:
    return node.lineno, node.col_offset


def _awaited(function: ast.AST) -> list[str]:
    """What every `await` of a function waits for (a callee), in source order."""
    waits = sorted(
        (node for node in ast.walk(function) if isinstance(node, ast.Await)),
        key=_position,
    )
    return [
        ast.unparse(node.value.func if isinstance(node.value, ast.Call) else node.value)
        for node in waits
    ]


def _argument(call: ast.Call, method: ast.AsyncFunctionDef, name: str) -> float:
    """What a call of a method passes for a parameter: position, keyword, default."""
    keywords = _keywords(call)
    if name in keywords:
        return _value(keywords[name], {})
    parameters = [arg.arg for arg in method.args.posonlyargs + method.args.args]
    assert parameters[0] == "self", method.name
    index = parameters.index(name)
    # A bound call: `self` is not among the call's arguments.
    if index - 1 < len(call.args):
        return _value(call.args[index - 1], {})
    defaults = method.args.defaults
    return _value(defaults[index - (len(parameters) - len(defaults))], {})


def _timeout_bounds(function: ast.AST) -> list[str]:
    """The `asyncio.timeout(...)` blocks of a function, in source order."""
    bounds = [
        item.context_expr
        for node in ast.walk(function)
        if isinstance(node, ast.AsyncWith)
        for item in node.items
        if isinstance(item.context_expr, ast.Call)
        and ast.unparse(item.context_expr.func) == "asyncio.timeout"
    ]
    return [ast.unparse(call.args[0]) for call in sorted(bounds, key=_position)]


def _close_timeout_s(function: ast.AST, callee: str) -> float:
    calls = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == callee
    ]
    assert len(calls) == 1, callee
    return _value(_keywords(calls[0])["timeout"], {})


def _stop_parts_s() -> dict[str, float]:
    """SIGTERM to exit of `sqlplus serve`, part by part, from the sources.

    The signal starts a drain: the runs get the grace, the rest are cancelled
    and waited for, then uvicorn closes its connections. Once uvicorn is done
    the lifespan teardown drains again, closes the target pools and then the
    assist pool. Every part is a timeout of the code; what no timeout bounds
    is the margin's.
    """
    cli = _tree("cli.py")
    init = _function(_class(cli, "DrainingServer"), "__init__")
    kwonly = [arg.arg for arg in init.args.kwonlyargs]
    grace = _value(init.args.kw_defaults[kwonly.index("grace_seconds")], {})
    graceful = None
    for node in ast.walk(_function(cli, "run_serve")):
        if not isinstance(node, ast.Call):
            continue
        keywords = _keywords(node)
        if isinstance(node.func, ast.Name) and node.func.id == "DrainingServer":
            if "grace_seconds" in keywords:
                grace = _value(keywords["grace_seconds"], {})
        if isinstance(node.func, ast.Attribute) and node.func.attr == "Config":
            graceful = _value(keywords["timeout_graceful_shutdown"], {})
    assert graceful is not None
    # drain(x) waits x for the runs, cancels the rest and waits once more.
    supervisor = _class(_tree("execution/watch.py"), "RunSupervisor")
    drain = _function(supervisor, "drain")
    assert _timeout_bounds(drain) == ["grace_seconds", "_CANCEL_WAIT_SECONDS"]
    cancel_wait = _module_values("execution/watch.py")["_CANCEL_WAIT_SECONDS"]
    # The lifespan teardown awaits these three and nothing else.
    lifespan = _function(_tree("app.py"), "lifespan")
    finals = [
        node
        for node in ast.walk(lifespan)
        if isinstance(node, ast.Try) and node.finalbody
    ]
    assert len(finals) == 1
    teardown = ast.Module(body=finals[0].finalbody, type_ignores=[])
    assert _awaited(teardown) == [
        "app.state.run_supervisor.drain",
        "target_pools.close",
        "pool.close",
    ]
    drains = [
        node
        for node in ast.walk(teardown)
        if isinstance(node, ast.Call)
        and ast.unparse(node.func) == "app.state.run_supervisor.drain"
    ]
    lifespan_grace = _argument(drains[0], drain, "grace_seconds")
    # The registry closes every target pool at once: one pool's wait, not a sum.
    registry = _class(_tree("targets.py"), "TargetPoolRegistry")
    close = _function(registry, "close")
    assert _awaited(close) == ["asyncio.gather"]
    gathers = [
        node
        for node in ast.walk(close)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "asyncio.gather"
    ]
    assert [type(arg) for arg in gathers[0].args] == [ast.Starred]
    target_close = _close_timeout_s(
        _function(registry, "_schedule_close_locked"), "entry.pool.close"
    )
    return {
        "drain grace": grace,
        "cancel wait": cancel_wait,
        "uvicorn graceful shutdown": graceful,
        "lifespan drain": lifespan_grace + cancel_wait,
        "target pools close": target_close,
        "assist pool close": _close_timeout_s(teardown, "pool.close"),
    }


def _upstream_silence_s() -> float:
    """The longest a run response can stay silent: overall, cancel, settle."""
    # A connection budget only tightens a profile default (EXEC_PIPELINE.md
    # §6.2); its ceiling counts too, in case that rule ever loosens. The
    # ceiling is the largest profile value of each key, or a literal table.
    budget = _assignments(_tree("execution/budget.py"))
    ceilings = budget["CONNECTION_BUDGET_CEILINGS"]
    if not isinstance(ceilings, ast.Dict):
        derived = ast.unparse(ceilings)
        assert "max(" in derived and "PROFILE_DEFAULTS.values()" in derived, derived
    tables = (budget["PROFILE_DEFAULTS"], ceilings)
    overall = [
        _value(value, {})
        for table in tables
        for node in ast.walk(table)
        if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values)
        if isinstance(key, ast.Constant) and key.value == "overall_timeout_ms"
    ]
    assert overall
    cancel = CANCEL_SAFE_DEFAULT_S
    for node in ast.walk(_tree("execution/watch.py")):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "cancel_safe"
        ):
            for keyword in node.keywords:
                if keyword.arg == "timeout":
                    cancel = _value(keyword.value, {})
    settle = _module_values("execution/watch.py")["_DEADLINE_SETTLE_SECONDS"]
    return max(overall) / 1000 + cancel + settle


def _login_route() -> str:
    for node in ast.walk(_tree("routes/auth.py")):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "Op"
            and len(node.args) >= 2
            and _value(node.args[0], {}) == "POST"
            and str(_value(node.args[1], {})).endswith("/auth/login")
        ):
            return str(_value(node.args[1], {}))
    raise AssertionError("no POST login route in routes/auth.py")


def _purge_defaults() -> dict[str, str]:
    """The `maintenance purge` options of cli.py with their defaults."""
    defaults: dict[str, str] = {}
    for node in ast.walk(_tree("cli.py")):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_argument"
            and node.args
            and _value(node.args[0], {}) in ("--batch-size", "--max-batches")
        ):
            keywords = {keyword.arg: keyword.value for keyword in node.keywords}
            defaults[str(_value(node.args[0], {}))] = str(
                _value(keywords["default"], {})
            )
    assert len(defaults) == 2
    return defaults


def _cli_commands() -> set[tuple]:
    """The (command, subcommand) keys of `_COMMANDS` in cli.py."""
    table = _assignments(_tree("cli.py"))["_COMMANDS"]
    assert isinstance(table, ast.Dict)
    return {
        tuple(_value(item, {}) for item in key.elts)
        for key in table.keys
        if isinstance(key, ast.Tuple)
    }


def _subcommand_options(name: str) -> dict[str, dict[str, object]]:
    """The options cli.py gives one subcommand parser, with their literal
    keywords: `type=` and other functions are left out."""
    tree = _tree("cli.py")
    names = _module_values("cli.py")
    parsers = [
        node.targets[0].id
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and node.value.func.attr == "add_parser"
        and node.value.args
        and _value(node.value.args[0], {}) == name
    ]
    assert len(parsers) == 1, name
    options: dict[str, dict[str, object]] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_argument"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == parsers[0]
        ):
            keywords: dict[str, object] = {}
            for key, value in _keywords(node).items():
                try:
                    keywords[str(key)] = _value(value, names)
                except ValueError:
                    continue
            options[str(_value(node.args[0], {}))] = keywords
    return options


def _temporary_name(file_name: str) -> str:
    """The temporary sibling `_write_revision_file` writes first (mkstemp)."""
    calls = [
        node
        for node in ast.walk(_function(_tree("cli.py"), "_write_revision_file"))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "mkstemp"
    ]
    assert len(calls) == 1
    keywords = _keywords(calls[0])
    # Beside the file, so in its slug directory, named after it.
    assert ast.unparse(keywords["dir"]) == "path.parent"
    prefix = keywords["prefix"]
    assert isinstance(prefix, ast.JoinedStr)
    fields = [part for part in prefix.values if isinstance(part, ast.FormattedValue)]
    assert [ast.unparse(part.value) for part in fields] == ["path.name"]
    parts = [
        str(part.value) if isinstance(part, ast.Constant) else file_name
        for part in prefix.values
    ]
    return "".join(parts) + "k3j4h5g6" + str(_value(keywords["suffix"], {}))


# --- sqlplus.env.example ----------------------------------------------------

_ENV_ASSIGNMENT = re.compile(r"(?P<key>[A-Za-z_][A-Za-z0-9_]*)=(?P<value>.*)")
# Needs no systemd quoting or escaping: no space, quote, backslash or `$`.
_ENV_SAFE_VALUE = re.compile(r"[A-Za-z0-9_./:-]*")
# A master key: 32 bytes of unpadded base64url.
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])")


def _normalized(text: str) -> str:
    return " ".join(text.split())


def _lf_text(path: Path) -> str:
    """The file as text; `read_text` would turn CRLF into LF unseen."""
    data = path.read_bytes()
    assert b"\r" not in data, f"{path.name}: CR"
    return data.decode("utf-8")


def _env_blocks() -> list[tuple[str, tuple[str, str] | None]]:
    """(comment text, (key, value) or None) per block of the env example."""
    text = _lf_text(ENV_EXAMPLE)
    assert text.endswith("\n") and text.isascii()
    # systemd reads a backslash as an escape, before v254 even in a comment.
    assert "\\" not in text
    blocks: list[tuple[str, tuple[str, str] | None]] = []
    comments: list[str] = []
    for number, line in enumerate(text[:-1].split("\n"), 1):
        if line == "":
            if comments:
                blocks.append((_normalized(" ".join(comments)), None))
            comments = []
        elif line.startswith("#"):
            assert line == "#" or line.startswith("# "), f"line {number}"
            comments.append(line[2:])
        else:
            match = _ENV_ASSIGNMENT.fullmatch(line)
            # `export`, indentation or a `KEY = value` would be misread.
            assert match, f"line {number} is not KEY=value"
            blocks.append(
                (_normalized(" ".join(comments)), (match["key"], match["value"]))
            )
            comments = []
    if comments:
        blocks.append((_normalized(" ".join(comments)), None))
    return blocks


def _env_entries() -> dict[str, tuple[str, str]]:
    entries: dict[str, tuple[str, str]] = {}
    for comment, assignment in _env_blocks():
        if assignment is None:
            continue
        key, value = assignment
        assert key not in entries, f"{key} twice"
        entries[key] = (value, comment)
    return entries


def test_env_example_names_every_setting_of_config_py() -> None:
    assert set(_env_entries()) == _config()["variables"]


def test_env_example_documents_the_target_password_family() -> None:
    targets = _module_values("targets.py")
    prefix = targets["ENV_VAR_PREFIX"]
    limit = targets["ENV_VAR_MAX_LENGTH"]
    assert not [key for key in _env_entries() if key.startswith(prefix)]
    family = [
        comment
        for comment, assignment in _env_blocks()
        if assignment is None and prefix in comment
    ]
    assert len(family) == 1
    assert f"at most {limit} characters" in family[0]
    assert re.search(rf"{prefix}[A-Z0-9_]+=$", family[0])


def test_env_example_says_required_or_optional_form_and_default() -> None:
    config = _config()
    entries = _env_entries()
    # Every setting fails by name and form: none may be left undocumented.
    assert set(config["forms"]) == config["variables"]
    assert config["required"] and config["defaults"]
    for key, (_, comment) in entries.items():
        status = "Required." if key in config["required"] else "Optional"
        assert comment.startswith(status), key
        for form in config["forms"][key]:
            assert _normalized(form) in comment, key
        if key in config["defaults"]:
            assert f"Default: {_shown(config['defaults'][key])}." in comment, key


def test_env_example_carries_no_secret() -> None:
    config = _config()
    entries = _env_entries()
    for key in config["required"]:
        assert entries[key][0] == "", f"{key} must stay empty in the example"
    for key, (value, _) in entries.items():
        assert _ENV_SAFE_VALUE.fullmatch(value), key
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert not _KEY_LIKE.search(text)
    head = _env_blocks()[0]
    assert head[1] is None and ENV_FILE in head[0] and "0640 root:sqlplus" in head[0]


def test_deploy_files_pass_the_secret_scan() -> None:
    spec = importlib.util.spec_from_file_location(
        "secret_scan", ROOT / "tools" / "secret_scan.py"
    )
    scan = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scan)
    files = [path for path in DEPLOY.rglob("*") if path.is_file()] + [WORKFLOW]
    assert len(files) == 17
    for path in files:
        relative = path.relative_to(ROOT).as_posix()
        assert not scan.secret_file(relative), relative
        assert list(scan.matches(path.read_bytes())) == [], relative


def test_deploy_files_keep_lf_on_a_windows_checkout() -> None:
    # core.autocrlf=true would write CRLF, which the parsers here reject and
    # the target host would receive.
    rules = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert "/deploy/** text eol=lf" in rules


def test_env_example_matches_the_layout_and_the_ingress() -> None:
    config = _config()["names"]
    entries = _env_entries()
    assert entries[config["WEB_ROOT_VAR"]][0] == WEB_DIST
    # An https origin turns on HSTS in the API and the shell (nginx adds none).
    assert entries[config["PUBLIC_ORIGIN_VAR"]][0] == f"https://{_server_name()}"


# --- systemd units ----------------------------------------------------------

_SECTION = re.compile(r"\[[A-Za-z]+\]")
_UNIT_KEY = re.compile(r"[A-Z][A-Za-z0-9]*")


def _unit(name: str) -> dict[str, list[tuple[str, str]]]:
    text = _lf_text(UNITS / name)
    assert text.endswith("\n")
    sections: dict[str, list[tuple[str, str]]] = {}
    current = None
    for number, line in enumerate(text[:-1].split("\n"), 1):
        where = f"{name}:{number}"
        if line == "" or line[0] in "#;":
            continue
        assert line == line.strip() and not line.endswith("\\"), where
        if line.startswith("["):
            assert _SECTION.fullmatch(line), where
            current = line[1:-1]
            assert current not in sections, where
            sections[current] = []
            continue
        assert current is not None, where
        key, separator, value = line.partition("=")
        assert separator and _UNIT_KEY.fullmatch(key), where
        assert value == value.strip(), where
        sections[current].append((key, value))
    return sections


def _paragraph_comment(name: str, key: str) -> str:
    """The comment of the paragraph (lines between blank ones) setting key."""
    paragraphs = _lf_text(UNITS / name).split("\n\n")
    found = [
        lines
        for lines in (paragraph.split("\n") for paragraph in paragraphs)
        if any(line.startswith(f"{key}=") for line in lines)
    ]
    assert len(found) == 1, f"{name}: {key}"
    return _normalized(" ".join(line[1:] for line in found[0] if line.startswith("#")))


def _get(unit: dict, section: str, key: str) -> str:
    values = [value for name, value in unit.get(section, []) if name == key]
    assert len(values) == 1, f"[{section}] {key}: {len(values)} settings"
    return values[0]


def _keys(unit: dict, section: str) -> set[str]:
    return {name for name, _ in unit.get(section, [])}


def _all(unit: dict, section: str, key: str) -> list[str]:
    return [value for name, value in unit.get(section, []) if name == key]


_BRACED = re.compile(r"\$\{[A-Z_][A-Z0-9_]*\}")
_SPECIFIER = re.compile(r"%(.?)")


def _specified(line: str, instance: str | None) -> str:
    """`%%` undone and a template's `%i` filled in, before the line is split."""

    def expand(match: re.Match[str]) -> str:
        if match[1] == "%":
            return "%"
        # Any other specifier is a mistake, %i outside a template too.
        assert match[1] == "i" and instance is not None, line
        return instance

    return _SPECIFIER.sub(expand, line)


def _commands(name: str, instance: str | None = None) -> list[list[str]]:
    """The ExecStart lines of a unit as systemd runs them: `%%` and `$$`
    undone, the `%i` of a template filled with `instance`."""
    commands = []
    for line in _all(_unit(name), "Service", "ExecStart"):
        # A backslash is an escape; none is meant.
        assert "\\" not in line, name
        words = shlex.split(_specified(line, instance))
        for word in words:
            # $NAME outside braces is split at whitespace: only ${NAME} or $$.
            assert "$" not in _BRACED.sub("", word.replace("$$", "")), word
        commands.append([word.replace("$$", "$") for word in words])
    return commands


def _unit_environment(name: str) -> dict[str, str]:
    items = [
        item.partition("=")
        for line in _all(_unit(name), "Service", "Environment")
        for item in shlex.split(line)
    ]
    return {key: value for key, _, value in items}


def _local(argv: list[str]) -> list[str]:
    """A unit command on this machine: the same tool, found on PATH."""
    tool = shutil.which(PurePosixPath(argv[0]).name)
    assert tool is not None, argv[0]
    return [tool, *argv[1:]]


def _needs(*tools: str) -> pytest.MarkDecorator:
    """Skip without the tools, but not in CI: deploy-check.yml installs them."""
    missing = [tool for tool in tools if shutil.which(tool) is None]
    return pytest.mark.skipif(
        bool(missing) and not os.environ.get("CI"), reason=f"needs {missing}"
    )


def _run(argv: list[str], cwd: Path, env: dict[str, str]) -> str:
    done = subprocess.run(
        argv, cwd=cwd, env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, (argv, done.stdout, done.stderr)
    return done.stdout


def _span_s(value: str) -> int:
    """A systemd time span in s, min or h; a bare number is seconds."""
    match = re.fullmatch(r"([0-9]+)(s|min|h)?", value)
    assert match, value
    return int(match[1]) * {None: 1, "s": 1, "min": 60, "h": 3600}[match[2]]


def _period_s(timer: str) -> int:
    """The step of an `*:0/N` calendar: every N minutes from the full hour."""
    calendar = _get(_unit(timer), "Timer", "OnCalendar")
    match = re.fullmatch(r"\*:0/([1-9][0-9]?)", calendar)
    # A step that divides the hour keeps every gap N minutes long.
    assert match and 60 % int(match[1]) == 0, f"{timer}: {calendar}"
    return int(match[1]) * 60


def _serve_address() -> tuple[str, str]:
    argv = shlex.split(_get(_unit("sqlplus.service"), "Service", "ExecStart"))
    assert argv[:2] == [SQLPLUS, "serve"] and len(argv) == 6
    options = dict(zip(argv[2::2], argv[3::2]))
    assert set(options) == {"--host", "--port"}
    assert re.fullmatch(r"[1-9][0-9]{3,4}", options["--port"])
    return options["--host"], options["--port"]


def test_unit_directory_holds_the_services_their_timers_and_the_notifier() -> None:
    expected = [*SERVICES, *TIMERS, NOTIFY]
    assert sorted(path.name for path in UNITS.iterdir()) == sorted(expected)


def test_service_runs_serve_on_loopback_only() -> None:
    unit = _unit("sqlplus.service")
    assert _get(unit, "Service", "Type") == "exec"
    # nginx is the only ingress: the API never listens beyond this host.
    assert _serve_address()[0] == "127.0.0.1"
    assert _get(unit, "Service", "Restart") == "on-failure"
    assert _get(unit, "Install", "WantedBy") == "multi-user.target"
    # Every setting comes from the env file, the web build included.
    assert not _keys(unit, "Service") & {
        "Environment",
        "UnsetEnvironment",
        "PassEnvironment",
    }


def test_uvicorn_trusts_forwarded_headers_from_loopback_only() -> None:
    # uvicorn's defaults: proxy_headers on, forwarded_allow_ips 127.0.0.1, the
    # address nginx connects from (FORWARDED_ALLOW_IPS is not in the env file).
    configs = [
        node
        for node in ast.walk(_function(_tree("cli.py"), "run_serve"))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "Config"
    ]
    assert len(configs) == 1
    keywords = {keyword.arg for keyword in configs[0].keywords}
    assert not keywords & {"proxy_headers", "forwarded_allow_ips"}


def test_service_stops_by_sigterm_and_kills_only_after_the_whole_stop() -> None:
    unit = _unit("sqlplus.service")
    assert _get(unit, "Service", "KillSignal") == "SIGTERM"
    assert _get(unit, "Service", "KillMode") == "mixed"
    parts = _stop_parts_s()
    total = sum(parts.values())
    stop = _span_s(_get(unit, "Service", "TimeoutStopSec"))
    # The cap is the code's longest stop plus the margin, exactly: a changed
    # timeout asks for this number again. 90 s is systemd's default cap.
    assert stop == total + STOP_MARGIN_S
    assert stop <= 90
    comment = _paragraph_comment("sqlplus.service", "TimeoutStopSec")
    for label, seconds in parts.items():
        assert f"{label} {_shown(seconds)} s" in comment, label
    assert f"worst case {_shown(total)} s" in comment
    assert f"margin of {STOP_MARGIN_S} s" in comment
    assert "safety cap" in comment and "reaper" in comment


@pytest.mark.parametrize("name", SERVICES)
def test_units_start_after_a_local_postgresql_and_stop_before_it(name: str) -> None:
    unit = _unit(name)
    # The reverse order at shutdown keeps assist up while the drain writes
    # the terminal run states; at boot a catch-up pass waits for the cluster.
    assert LOCAL_POSTGRESQL in _get(unit, "Unit", "After").split(), name
    # Ordering only: assist may be remote, and a local cluster's restart must
    # not stop the API with it.
    for section in unit.values():
        for setting, value in section:
            if setting in DEPENDENCIES:
                assert "postgresql" not in value, f"{name}: {setting}"
            # The units keep the generic name; one cluster's unit is a drop-in.
            assert "postgresql@" not in value, f"{name}: {setting}"


@pytest.mark.parametrize("name", SERVICES)
def test_services_share_user_env_file_and_hardening(name: str) -> None:
    unit = _unit(name)
    shared = {
        "User": SERVICE_USER,
        "Group": SERVICE_USER,
        # No leading "-": a missing env file stops the start.
        "EnvironmentFile": ENV_FILE,
        **HARDENING,
    }
    for key, value in shared.items():
        assert _get(unit, "Service", key) == value, f"{name}: {key}"
    writable = _keys(unit, "Service") & WRITABLE
    if name not in STATE:
        assert not writable, name
        return
    # Created for the user on start, writable under ProtectSystem=strict,
    # closed to every other user.
    assert writable == {"StateDirectory"}, name
    assert _get(unit, "Service", "StateDirectory") == STATE[name]
    assert _get(unit, "Service", "StateDirectoryMode") == "0700"
    assert _get(unit, "Service", "WorkingDirectory") == f"{STATE_ROOT}/{STATE[name]}"


@pytest.mark.parametrize("name", MAINTENANCE)
def test_maintenance_units_need_neither_web_build_nor_target_ca(name: str) -> None:
    unit = _unit(name)
    names = _config()["names"]
    assert _get(unit, "Service", "Type") == "oneshot"
    unset = set(_get(unit, "Service", "UnsetEnvironment").split())
    assert unset == {names["WEB_ROOT_VAR"], names["TARGET_SSLROOTCERT_VAR"]}
    # Started by its timer only, never restarted in between.
    assert "Install" not in unit and "Restart" not in _keys(unit, "Service")
    assert _span_s(_get(unit, "Service", "TimeoutStartSec")) > 0


def test_reap_unit_is_one_pass_shorter_than_its_period() -> None:
    unit = _unit("sqlplus-reap.service")
    argv = shlex.split(_get(unit, "Service", "ExecStart"))
    assert argv == [SQLPLUS, "maintenance", "reap"]
    assert _span_s(_get(unit, "Service", "TimeoutStartSec")) < REAP_PERIOD_S


def test_purge_unit_spells_out_the_batch_bounds_and_deletes() -> None:
    unit = _unit("sqlplus-purge.service")
    argv = shlex.split(_get(unit, "Service", "ExecStart"))
    assert argv[:3] == [SQLPLUS, "maintenance", "purge"]
    # The CLI defaults, written out so the journal shows the bounds of a run;
    # no --dry-run.
    assert len(argv) == 7
    assert dict(zip(argv[3::2], argv[4::2])) == _purge_defaults()


def test_timers_run_reap_every_5_minutes_and_purge_daily_with_catch_up() -> None:
    reap = _unit("sqlplus-reap.timer")
    assert _get(reap, "Timer", "OnCalendar") == "*:0/5"
    purge = _unit("sqlplus-purge.timer")
    assert _get(purge, "Timer", "OnCalendar") == "daily"
    # A day the host was off is purged at the next boot.
    assert _get(purge, "Timer", "Persistent") == "true"
    for name, unit in (("sqlplus-reap.timer", reap), ("sqlplus-purge.timer", purge)):
        assert _get(unit, "Install", "WantedBy") == "timers.target", name
        assert "Unit" not in _keys(unit, "Timer"), name
        assert (UNITS / name.replace(".timer", ".service")).is_file(), name


@pytest.mark.parametrize("name", [name.replace(".service", ".timer") for name in STATE])
def test_timers_export_revisions_and_dump_assist_daily_with_catch_up(name: str) -> None:
    unit = _unit(name)
    assert _get(unit, "Timer", "OnCalendar") == "daily"
    # A day the host was off is caught up at the next boot: RPO 24 h.
    assert _get(unit, "Timer", "Persistent") == "true"
    assert _get(unit, "Install", "WantedBy") == "timers.target"
    assert "Unit" not in _keys(unit, "Timer")
    assert (UNITS / name.replace(".timer", ".service")).is_file()


def test_revisions_and_backup_units_unset_what_they_do_not_use() -> None:
    config = _config()
    names = config["names"]
    revisions = _unit("sqlplus-revisions.service")
    # The CLI loads its settings: the required ones and its connect timeout
    # stay, nothing else.
    assert set(_get(revisions, "Service", "UnsetEnvironment").split()) == (
        config["variables"] - config["required"] - {names["READY_TIMEOUT_VAR"]}
    )
    backup = _unit("sqlplus-backup.service")
    # pg_dump gets the database URL and no other setting, the key least of all.
    assert set(_get(backup, "Service", "UnsetEnvironment").split()) == (
        config["variables"] - {names["DATABASE_URL_VAR"]}
    )
    for name in STATE:
        unit = _unit(name)
        assert _get(unit, "Service", "Type") == "oneshot", name
        # Started by its timer only, never restarted in between.
        assert "Install" not in unit, name
        assert "Restart" not in _keys(unit, "Service"), name
        assert _span_s(_get(unit, "Service", "TimeoutStartSec")) > 0, name


def test_revisions_unit_exports_into_its_repository_and_never_pushes() -> None:
    name = "sqlplus-revisions.service"
    directory = f"{STATE_ROOT}/{STATE[name]}"
    init, export, add, commit = _commands(name)
    # git init keeps an existing repository; the branch name is fixed.
    assert init == ["/usr/bin/git", "-c", "init.defaultBranch=main", "init", "--quiet"]
    # The command and its one option as cli.py defines them.
    assert ("revisions", "export-all") in _cli_commands()
    assert _subcommand_options("export-all") == {
        "--output-dir": {"dest": "output_dir", "required": True}
    }
    assert export == [SQLPLUS, "revisions", "export-all", "--output-dir", directory]
    # Everything the export wrote, never the temporary file of a cut write.
    assert add[:5] == ["/usr/bin/git", "add", "--all", "--", "."]
    assert len(add) == 6
    magic, _, pattern = add[5].partition(")")
    assert magic == ":(exclude"
    assert fnmatch.fnmatchcase(f"Orders-2/{_temporary_name('7.json')}", pattern)
    assert not fnmatch.fnmatchcase("Orders-2/7.json", pattern)
    assert commit[:2] == ["/bin/sh", "-c"] and len(commit) == 3
    assert commit[2].startswith("git diff --cached --quiet || git ")
    # Garbage collection in the foreground: nothing outlives the oneshot.
    assert " -c gc.autoDetach=false commit " in commit[2]
    # No remote: a push and its credentials are the operator's.
    words = {part for argv in _commands(name) for word in argv for part in word.split()}
    assert not words & {"push", "fetch", "pull", "remote", "clone", "submodule"}
    # Owned by sqlplus, so no safe.directory; no host or user git config.
    assert _unit_environment(name) == {
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }


@_needs("git", "sh")
def test_revisions_unit_commits_each_change_once_and_no_temporary_file(
    tmp_path: Path,
) -> None:
    name = "sqlplus-revisions.service"
    # The unit's git steps on this machine; the files below are the export.
    steps = [_local(argv) for argv in _commands(name) if argv[0] != SQLPLUS]
    env = {key: value for key, value in os.environ.items() if key[:4] != "GIT_"}
    env.update(_unit_environment(name), HOME=str(tmp_path / "nonexistent"))
    repository = tmp_path / "revisions"
    repository.mkdir()
    git = _local(["git"])

    def run_unit() -> int:
        for argv in steps:
            _run(argv, repository, env)
        return int(_run([*git, "rev-list", "--all", "--count"], repository, env))

    # Nothing exported yet: no commit, and no failure either.
    assert run_unit() == 0
    for path, body in (("sales_daily/1.json", b"1"), ("Orders-2/2.json", b"2")):
        (repository / path).parent.mkdir(exist_ok=True)
        (repository / path).write_bytes(body)
    stale = f"sales_daily/{_temporary_name('3.json')}"
    (repository / stale).write_bytes(b"{")
    assert run_unit() == 1
    assert _run([*git, "ls-files"], repository, env).split() == [
        "Orders-2/2.json",
        "sales_daily/1.json",
    ]
    last = _run([*git, "log", "-1", "--format=%an <%ae>|%s"], repository, env)
    assert last == "SQLplus <sqlplus@localhost>|Export sealed revisions\n"
    head = _run([*git, "symbolic-ref", "HEAD"], repository, env)
    assert head == "refs/heads/main\n"
    # Nothing new: no empty commit.
    assert run_unit() == 1
    (repository / "sales_daily" / "3.json").write_bytes(b"3")
    assert run_unit() == 2
    status = _run([*git, "status", "--porcelain"], repository, env)
    assert status == f"?? {stale}\n"


def test_backup_unit_dumps_assist_in_custom_format_into_its_directory() -> None:
    names = _config()["names"]
    dump, rename, keep = _commands("sqlplus-backup.service")
    # The URL in braces is one argument whatever it holds; no prompt.
    assert dump == [
        "/usr/bin/pg_dump",
        "--no-password",
        "--format=custom",
        "--file=.assist.dump.partial",
        f"--dbname=${{{names['DATABASE_URL_VAR']}}}",
    ]
    for argv in (rename, keep):
        assert argv[:2] == ["/bin/sh", "-c"] and len(argv) == 3
    # Only a dump pg_dump completed gets a name the rotation counts.
    assert rename[2].startswith("mv -- .assist.dump.partial ")
    assert f'[ "$#" -gt {KEEP_DUMPS} ]' in keep[2]


@_needs("sh")
def test_backup_unit_names_a_complete_dump_by_utc_time_and_keeps_the_newest_14(
    tmp_path: Path,
) -> None:
    dump, rename, keep = _commands("sqlplus-backup.service")
    partial = next(word for word in dump if word.startswith("--file="))
    partial = partial.removeprefix("--file=")
    old = [f"assist-202609{day:02d}T013000Z.dump" for day in range(1, 17)]
    others = ["assist-manual.dump", "assist-20260917T013000Z.dump.partial", "notes"]
    for name in old + others:
        (tmp_path / name).write_bytes(b"old")
    (tmp_path / partial).write_bytes(b"new")
    # Local time 14 h ahead of UTC: the name must not follow it.
    env = {**os.environ, "TZ": "XXX-14"}
    before = datetime.now(UTC).replace(microsecond=0)
    for argv in (rename, keep):
        _run(_local(argv), tmp_path, env)
    after = datetime.now(UTC)
    dumps = sorted(path.name for path in tmp_path.glob("assist-*Z.dump"))
    new = sorted(set(dumps) - set(old))
    assert len(new) == 1 and (tmp_path / new[0]).read_bytes() == b"new"
    stamp = datetime.strptime(new[0], "assist-%Y%m%dT%H%M%SZ.dump")
    assert before <= stamp.replace(tzinfo=UTC) <= after
    # The newest 14 by name: the three oldest went, nothing else did.
    assert dumps == sorted([*old, *new])[-KEEP_DUMPS:]
    assert not (tmp_path / partial).exists()
    assert all((tmp_path / name).read_bytes() == b"old" for name in others)
    # Below the bound nothing goes: a backup that stopped keeps its dumps.
    few = tmp_path / "few"
    few.mkdir()
    for name in old[:3]:
        (few / name).write_bytes(b"old")
    _run(_local(keep), few, env)
    assert sorted(path.name for path in few.iterdir()) == old[:3]


# --- alerts, metrics and the notifier (S14b1, docs/OPS.md) ------------------


@pytest.mark.parametrize("name", SERVICES[1:])
def test_timer_units_hand_a_failure_to_the_notifier(name: str) -> None:
    # %n is the full name of the failed unit: the instance says which one.
    assert _get(_unit(name), "Unit", "OnFailure") == NOTIFY.replace("@.", "@%n.")


@pytest.mark.parametrize("name", [*SERVICES[1:], NOTIFY])
def test_timer_units_and_the_notifier_never_wait_for_the_api(name: str) -> None:
    # The alerts pass matters most while the api is down: no unit a timer or
    # a failure starts needs, binds to or is ordered against sqlplus.service.
    for setting, value in _unit(name).get("Unit", []):
        assert SERVICES[0] not in value.split(), f"{name}: {setting}"


def test_alerts_unit_probes_the_api_where_sqlplus_service_listens() -> None:
    argv = shlex.split(_get(_unit("sqlplus-alerts.service"), "Service", "ExecStart"))
    # No --api-url: the CLI default, which is the address `serve` listens on.
    assert argv == [SQLPLUS, "maintenance", "alerts"]
    host, port = _serve_address()
    default = _subcommand_options("alerts")["--api-url"]["default"]
    assert default == f"http://{host}:{port}"


def test_metrics_unit_counts_the_window_of_its_timer_period() -> None:
    unit = _unit("sqlplus-metrics.service")
    argv = shlex.split(_get(unit, "Service", "ExecStart"))
    assert argv[:4] == [SQLPLUS, "maintenance", "metrics", "--window-minutes"]
    assert len(argv) == 5 and "--window-minutes" in _subcommand_options("metrics")
    # Consecutive windows meet: each pass counts the period since the last.
    assert int(argv[4]) * 60 == _period_s("sqlplus-metrics.timer")


def test_alerts_and_metrics_passes_end_before_their_next_tick() -> None:
    config = _config()
    ready = config["defaults"][config["names"]["READY_TIMEOUT_VAR"]]
    values = _module_values("observability.py")
    statement_s = values["METRICS_STATEMENT_TIMEOUT_MS"] / 1000
    longest = {
        # The api probe gets the ready timeout plus the margin; then connect,
        # the revision check and two journal reads one ready timeout each.
        "sqlplus-alerts.service": ready + values["API_MARGIN_S"] + 4 * ready,
        # Connect, then three journal reads under the statement timeout.
        "sqlplus-metrics.service": ready + 3 * statement_s,
    }
    for name, seconds in longest.items():
        timeout = _span_s(_get(_unit(name), "Service", "TimeoutStartSec"))
        # Room for the longest pass at the default ready timeout; a pass that
        # hangs anyway is stopped before the next tick.
        period = _period_s(name.replace(".service", ".timer"))
        assert seconds <= timeout < period, name
        comment = _paragraph_comment(name, "TimeoutStartSec")
        assert f"at most {_shown(seconds)} s" in comment, name


def test_timers_run_alerts_every_5_and_metrics_every_15_minutes_no_catch_up() -> None:
    assert _period_s("sqlplus-alerts.timer") == ALERTS_PERIOD_S
    assert _period_s("sqlplus-metrics.timer") == METRICS_PERIOD_S
    # By default systemd may start a timer's unit up to a minute late.
    accuracy = {"sqlplus-alerts.timer": 30, "sqlplus-metrics.timer": 1}
    for name, seconds in accuracy.items():
        unit = _unit(name)
        assert _span_s(_get(unit, "Timer", "AccuracySec")) == seconds, name
        # No catch-up after the host was off: the next pass reads the state
        # of its own time.
        assert "Persistent" not in _keys(unit, "Timer"), name
        assert _get(unit, "Install", "WantedBy") == "timers.target", name
        assert "Unit" not in _keys(unit, "Timer"), name
        assert (UNITS / name.replace(".timer", ".service")).is_file(), name


def test_notifier_runs_as_root_without_the_settings_under_the_hardening() -> None:
    unit = _unit(NOTIFY)
    keys = _keys(unit, "Service")
    assert _get(unit, "Service", "Type") == "oneshot"
    # Root: systemctl reaches the manager over its private socket and reads
    # the journal of a system unit. No settings: the env file holds the key.
    assert not keys & {
        "User",
        "Group",
        "DynamicUser",
        "EnvironmentFile",
        "Environment",
        "PassEnvironment",
    }
    for key, value in HARDENING.items():
        assert _get(unit, "Service", key) == value, key
    assert not keys & WRITABLE
    # Started by OnFailure= only; a failing notifier starts no other.
    assert "Install" not in unit and "Restart" not in keys
    assert "OnFailure" not in _keys(unit, "Unit")
    assert _span_s(_get(unit, "Service", "TimeoutStartSec")) > 0


@_needs("sh")
def test_notifier_logs_the_status_of_the_failed_unit_whatever_systemctl_exits(
    tmp_path: Path,
) -> None:
    failed = "sqlplus-alerts.service"
    (command,) = _commands(NOTIFY, instance=failed)
    assert command[:2] == ["/bin/sh", "-c"] and len(command) == 3
    # Stubs first on PATH: systemctl prints each argument in brackets and a
    # line on stderr, then exits 3 as for a failed unit; systemd-cat prints
    # its arguments, then what it reads.
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for stub, body in (
        ("systemctl", "printf '[%s]' \"$@\"\necho\necho 'no journal' >&2\nexit 3"),
        ("systemd-cat", 'echo "$*"\ncat'),
    ):
        (stubs / stub).write_text(f"#!/bin/sh\n{body}\n", "utf-8", newline="\n")
        (stubs / stub).chmod(0o755)
    env = {**os.environ, "PATH": f"{stubs}{os.pathsep}{os.environ.get('PATH', '')}"}
    assert _run(_local(command), tmp_path, env) == (
        "-t sqlplus-alert -p crit\n"
        f"[status][--full][--no-pager][--lines=12][--][{failed}]\n"
        "no journal\n"
    )


# --- nginx ------------------------------------------------------------------


@dataclass
class Directive:
    name: str
    args: list[str]
    block: list[Directive] | None


def _nginx_tokens(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    index, size = 0, len(text)
    while index < size:
        char = text[index]
        if char.isspace():
            index += 1
        elif char == "#":
            end = text.find("\n", index)
            index = size if end < 0 else end
        elif char in "{};":
            tokens.append(("symbol", char))
            index += 1
        elif char in "\"'":
            end = index + 1
            chunk = []
            while True:
                assert end < size, "unterminated quote"
                if text[end] == char:
                    break
                if text[end] == "\\":
                    end += 1
                chunk.append(text[end])
                end += 1
            tokens.append(("word", "".join(chunk)))
            index = end + 1
        else:
            end = index
            while end < size and not text[end].isspace() and text[end] not in "{};":
                if text.startswith("${", end):
                    end = text.index("}", end)
                end += 1
            tokens.append(("word", text[index:end]))
            index = end
    return tokens


def _nginx_tree(text: str) -> list[Directive]:
    tokens = _nginx_tokens(text)
    position = 0

    def block(nested: bool) -> list[Directive]:
        nonlocal position
        items: list[Directive] = []
        while position < len(tokens):
            if tokens[position] == ("symbol", "}"):
                assert nested, "unbalanced }"
                position += 1
                return items
            words: list[str] = []
            while True:
                assert position < len(tokens), "directive without ; or {"
                kind, value = tokens[position]
                position += 1
                if kind == "word":
                    words.append(value)
                    continue
                assert words and value != "}", f"stray {value}"
                if value == ";":
                    items.append(Directive(words[0], words[1:], None))
                else:
                    items.append(Directive(words[0], words[1:], block(True)))
                break
        assert not nested, "missing }"
        return items

    return block(False)


def _walk(items: list[Directive]):
    for item in items:
        yield item
        if item.block is not None:
            yield from _walk(item.block)


def _named(items: list[Directive], name: str) -> list[Directive]:
    return [item for item in items if item.name == name]


def _one(items: list[Directive], name: str) -> Directive:
    found = _named(items, name)
    assert len(found) == 1, f"{name}: {len(found)}"
    return found[0]


def _nginx() -> list[Directive]:
    return _nginx_tree(_lf_text(NGINX_CONF))


def _servers() -> tuple[Directive, Directive]:
    servers = _named(_nginx(), "server")
    assert len(servers) == 2
    listens = {tuple(_one(server.block, "listen").args): server for server in servers}
    assert set(listens) == {("80",), ("443", "ssl")}
    return listens[("80",)], listens[("443", "ssl")]


def _server_name() -> str:
    plain, tls = _servers()
    names = {tuple(_one(server.block, "server_name").args) for server in (plain, tls)}
    assert len(names) == 1 and len(next(iter(names))) == 1
    return next(iter(names))[0]


def _locations() -> list[Directive]:
    return _named(_servers()[1].block, "location")


def _effective(location: Directive, name: str) -> list[str]:
    """A location's own directive, else the TLS server's."""
    found = _named(location.block, name) or _named(_servers()[1].block, name)
    assert len(found) == 1, f"{name}: {len(found)}"
    return found[0].args


def _proxy_headers(location: Directive) -> dict[str, str]:
    # proxy_set_header is inherited only by a level that sets none itself.
    found = _named(location.block, "proxy_set_header") or _named(
        _servers()[1].block, "proxy_set_header"
    )
    headers: dict[str, str] = {}
    for directive in found:
        assert len(directive.args) == 2
        name = directive.args[0].lower()
        assert name not in headers, name
        headers[name] = directive.args[1]
    return headers


def _nginx_seconds(value: str) -> int:
    match = re.fullmatch(r"([0-9]+)(s|m|h)?", value)
    assert match, value
    return int(match[1]) * {None: 1, "s": 1, "m": 60, "h": 3600}[match[2]]


def _nginx_bytes(value: str) -> int:
    match = re.fullmatch(r"([0-9]+)([kKmMgG])?", value)
    assert match, value
    scale = {None: 1, "k": 1024, "m": 1024**2, "g": 1024**3}
    return int(match[1]) * scale[match[2] and match[2].lower()]


def test_nginx_is_an_http_include_with_a_redirect_and_a_tls_server() -> None:
    assert {item.name for item in _nginx()} == {
        "log_format",
        "limit_req_zone",
        "server",
    }
    plain, tls = _servers()
    assert _server_name()
    assert _one(plain.block, "return").args == [
        "301",
        "https://$server_name$request_uri",
    ]
    assert not [item for item in _walk(plain.block) if item.name == "proxy_pass"]
    assert _one(tls.block, "ssl_certificate").args == [CERT]
    assert _one(tls.block, "ssl_certificate_key").args == [CERT_KEY]
    protocols = set(_one(tls.block, "ssl_protocols").args)
    assert protocols and protocols <= {"TLSv1.2", "TLSv1.3"}
    for server in (plain, tls):
        assert _one(server.block, "server_tokens").args == ["off"]


def test_login_is_limited_per_client_address_with_429() -> None:
    zone = _one(_nginx(), "limit_req_zone")
    assert zone.args[0] == "$binary_remote_addr"
    options = dict(arg.split("=", 1) for arg in zone.args[1:])
    name = options["zone"].split(":", 1)[0]
    rate = re.fullmatch(r"([0-9]+)r/([sm])", options["rate"])
    assert rate
    per_minute = int(rate[1]) * (60 if rate[2] == "s" else 1)
    assert 0 < per_minute <= 10
    login = [item for item in _locations() if item.args == ["=", _login_route()]]
    assert len(login) == 1
    limit = _one(login[0].block, "limit_req")
    flags = dict(arg.partition("=")[::2] for arg in limit.args)
    assert flags["zone"] == name and "nodelay" in flags
    # One user's attempts up to the lockout reach the API, then the 429.
    threshold = _module_values("routes/auth.py")["MAX_FAILED_ATTEMPTS"]
    assert 1 + int(flags["burst"]) >= threshold
    assert _effective(login[0], "limit_req_status") == ["429"]
    # Only the login spends this budget.
    assert [item for item in _walk(_nginx()) if item.name == "limit_req"] == [limit]


def test_access_log_names_the_path_never_the_query() -> None:
    log_format = _one(_nginx(), "log_format")
    assert log_format.args[:2] == ["sqlplus", "escape=json"]
    template = "".join(log_format.args[2:])
    variables = set(re.findall(r"\$\{?([A-Za-z0-9_]+)", template))
    assert "uri" in variables
    assert not variables & FORBIDDEN_LOG_VARIABLES
    for variable in variables:
        assert not variable.startswith(FORBIDDEN_LOG_PREFIXES), variable
        if variable.startswith("upstream_http_"):
            assert variable in ALLOWED_UPSTREAM_HEADERS, variable
    # One JSON object per line, whatever the values are.
    sample = re.sub(r"\$\{?[A-Za-z0-9_]+\}?", "1", template)
    assert isinstance(json.loads(sample), dict)
    logs = [item for item in _walk(_nginx()) if item.name == "access_log"]
    assert logs and all(item.args[1:] == ["sqlplus"] for item in logs)
    for server in _servers():
        assert len(_named(server.block, "access_log")) == 1
        # At "error" nginx quotes the request line, query string included.
        level = _one(server.block, "error_log").args[1]
        assert level in {"crit", "alert", "emerg"}


def test_tls_server_proxies_streams_longer_than_the_longest_run() -> None:
    host, port = _serve_address()
    assert sorted(item.args for item in _locations()) == sorted(
        [["=", _login_route()], ["/"]]
    )
    max_body = _module_values("strict_json.py")["MAX_BODY_BYTES"]
    for location in _locations():
        assert _effective(location, "proxy_pass") == [f"http://{host}:{port}"]
        assert _effective(location, "proxy_http_version") == ["1.1"]
        assert _effective(location, "proxy_buffering") == ["off"]
        assert _effective(location, "gzip") == ["off"]
        timeout = _nginx_seconds(_effective(location, "proxy_read_timeout")[0])
        assert timeout > _upstream_silence_s()
        body = _nginx_bytes(_effective(location, "client_max_body_size")[0])
        assert body >= max_body
        # A request body stays in memory, never in an nginx temp file.
        buffer = _nginx_bytes(_effective(location, "client_body_buffer_size")[0])
        assert buffer >= body


def test_the_cancel_wait_is_the_one_of_the_pinned_psycopg() -> None:
    pyproject = (ROOT / "api" / "pyproject.toml").read_text(encoding="utf-8")
    assert PSYCOPG_PIN in pyproject, "re-check AsyncConnection.cancel_safe timeout"


def test_forwarded_headers_come_from_nginx_never_from_the_client() -> None:
    for location in _locations():
        headers = _proxy_headers(location)
        assert headers["x-forwarded-for"] == "$remote_addr"
        assert headers["x-forwarded-proto"] == "$scheme"
        for name in CLEARED_HEADERS:
            assert headers[name] == "", name
        # The default Host is $proxy_host, never a client value.
        assert "host" not in headers


def test_nginx_serves_no_file_and_adds_no_header() -> None:
    items = list(_walk(_nginx()))
    assert not {item.name for item in items} & FORBIDDEN_NGINX
    assert "strict-transport-security" not in NGINX_CONF.read_text("utf-8").lower()
    # A client abort must reach the API, which cancels the run.
    for item in items:
        if item.name == "proxy_ignore_client_abort":
            assert item.args == ["off"]


# --- workflow ---------------------------------------------------------------


def test_workflow_runs_the_checks_on_ubuntu_with_pinned_actions() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    uses = re.findall(r"^\s*(?:-\s+)?uses:\s*(\S+)", text, re.M)
    assert uses
    for action in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action), action
    assert re.search(r"^permissions:\n  contents: read\n", text, re.M)
    assert "cancel-in-progress: true" in text
    assert text.count("- '**.md'") == 2
    assert re.search(r"^    timeout-minutes: [0-9]+$", text, re.M)
    assert re.search(r"^    runs-on: ubuntu-24\.04$", text, re.M)
    # `shell: bash` runs steps with -o pipefail: `nginx -t | tee` fails with nginx.
    assert re.search(r"^    defaults:\n      run:\n        shell: bash\n", text, re.M)
    # Step names repeat the commands: match only lines that run them.
    lines = [line.strip().removeprefix("run: ") for line in text.splitlines()]
    assert "python -m pytest -q tests/test_s14a_deploy.py" in lines
    for command in (
        "sudo nginx -t 2>&1 |",
        # Without it a warning about a unit still exits 0.
        "sudo systemd-analyze verify --man=no --recursive-errors=no ",
    ):
        assert any(line.startswith(command) for line in lines), command
    for option in (f"-keyout {CERT_KEY}", f"-out {CERT}"):
        assert option in text, option
    # One apt run, before the tests: it brings every tool a unit starts, which
    # verify looks for and the tests run.
    installs = [
        number
        for number, line in enumerate(lines)
        if line.startswith("sudo env DEBIAN_FRONTEND=noninteractive apt-get install ")
    ]
    assert len(installs) == 1
    packages = set(lines[installs[0]].split())
    assert {package for package in TOOLS.values() if package} <= packages
    assert installs[0] < lines.index("python -m pytest -q tests/test_s14a_deploy.py")


def test_units_start_sqlplus_and_the_installed_tools_only() -> None:
    commands = [argv for name in SERVICES for argv in _commands(name)]
    commands += _commands(NOTIFY, instance="sqlplus-reap.service")
    assert {argv[0] for argv in commands} == {SQLPLUS, *TOOLS}
