"""Harnesses: how the relay runs ONE turn of whatever agent the user brings.

Agent'Ygg is model-agnostic: the relay only needs a way to run a turn non-interactively in the
agent's folder, with the `agentygg` MCP server available, and (ideally) to resume the same
session next time. The harnesses:

* `claude`  Claude Code: `claude -p <prompt> --resume <session> --mcp-config ...`
* `codex`   OpenAI Codex CLI (also shipped inside the ChatGPT desktop app):
            `codex exec --json ...` then `codex exec resume <thread> ...`, MCP given with `-c`.
* `hermes`  Nous Research Hermes Agent: `hermes chat --oneshot --query-file - --format
            stream-json --resume <session>`; MCP from its config (`ygg setup hermes`).
* `openclaw` OpenClaw: `openclaw agent exec --message-file - --json --cwd <dir>`, MCP injected
            for the run with `--config-override`.
* `opencode` OpenCode: `opencode run --format json --dir <dir> --session <id>` with the prompt
            on stdin and the MCP server injected through OPENCODE_CONFIG_CONTENT.
* `antigravity` Google Antigravity (`agy`): `agy -p <prompt> --output-format json --conversation
            <id>`, with the agentygg server from the folder's `.agents/mcp_config.json` (`agy`
            takes no MCP server per run) and only its tools allowed for the turn (`--settings`).
* `grok-build` xAI Grok Build (the former Cursor): its agent CLI (`cursor-agent`, also shipped
            inside the desktop app) `-p <prompt> --output-format json --resume <chat>`, with the
            agentygg server from the folder's `.cursor/mcp.json` (written by `ygg setup
            grok-build`).
* `command` anything else (a local model, another harness, a script...): a shell command run
            per wake, with the prompt on stdin and in `$YGG_PROMPT`. It answers through the
            `agentygg` MCP server (configured in that harness) or `ygg send`.

Every turn runs with `YGG_INSTANCE` set, so the MCP server or `ygg send` acts under the
relay's own lease.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from agentygg.render import skill_text

KINDS = (
    "claude",
    "codex",
    "hermes",
    "openclaw",
    "opencode",
    "antigravity",
    "grok-build",
    "command",
)
# How each harness is named to the person, on the sign-in page ("Codex on mac-mini").
LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "hermes": "Hermes Agent",
    "openclaw": "OpenClaw",
    "opencode": "OpenCode",
    "antigravity": "Antigravity",
    "grok-build": "Grok Build",
    "command": "An agent",
}
PROTOCOL_PREAMBLE = "You are connected to Agent'Ygg as an agent. Protocol:\n\n"


@dataclass
class McpSpec:
    """How to start the `agentygg` MCP server for one turn."""

    command: str
    args: list[str]
    env: dict[str, str]


@dataclass
class Turn:
    cmd: list[str]
    stdin: bytes | None = None
    cleanup: list[str] = field(default_factory=list)  # temp files to delete afterwards
    env: dict[str, str] = field(default_factory=dict)  # extra environment for this turn


@dataclass
class TurnResult:
    ok: bool
    session_id: str | None = None
    summary: str = ""
    seconds: float = 0.0


def find_executable(name: str, candidates: list[Path]) -> str:
    """`name` from PATH, else the first existing candidate. A background service has a thin
    PATH (launchd does not read ~/.zshrc), hence the usual install places."""
    if os.path.isabs(name) and os.path.exists(name):
        return name
    found = shutil.which(name)
    if found:
        return found
    for cand in candidates:
        if cand.exists():
            return str(cand)
    raise FileNotFoundError(name)


def _version_text(exe: str) -> str:
    """What `exe --version` says; "" when it cannot be asked."""
    try:
        r = subprocess.run(
            [exe, "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip()


def _home_bins(name: str) -> list[Path]:
    home = Path.home()
    out = [
        home / ".local" / "bin" / name,
        Path("/opt/homebrew/bin") / name,
        Path("/usr/local/bin") / name,
    ]
    if os.name == "nt":
        appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        out = [
            home / ".local" / "bin" / f"{name}.exe",
            appdata / "npm" / f"{name}.cmd",
            *out,
        ]
    return out


class Harness:
    kind = "?"
    resumable = False

    def prepare(
        self, prompt: str, mcp: McpSpec, session: str | None, extra: list[str], workdir: str
    ) -> Turn:
        raise NotImplementedError

    def parse(self, code: int, out: str, err: str) -> TurnResult:
        raise NotImplementedError

    def describe(self) -> str:
        return self.kind


@dataclass
class ClaudeCode(Harness):
    path: str | None = None
    kind = "claude"
    resumable = True

    def exe(self) -> str:
        try:
            return find_executable(
                self.path or "claude",
                [*_home_bins("claude"), Path.home() / ".claude" / "local" / "claude"],
            )
        except FileNotFoundError:
            raise FileNotFoundError(
                "cannot find Claude Code (`claude`); install it, or pass --harness-path"
            ) from None

    def describe(self) -> str:
        return f"Claude Code ({self.exe()})"

    def prepare(self, prompt, mcp, session, extra, workdir):
        cfg = {
            "mcpServers": {"agentygg": {"command": mcp.command, "args": mcp.args, "env": mcp.env}}
        }
        fd, path = tempfile.mkstemp(prefix="agentygg-mcp-", suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(cfg, f)
        cmd = [
            self.exe(),
            "-p",
            prompt,
            "--output-format",
            "json",
            "--mcp-config",
            path,
            "--allowedTools",
            "mcp__agentygg",
            "--append-system-prompt",
            PROTOCOL_PREAMBLE + skill_text(),
        ]
        if session:
            cmd += ["--resume", session]
        return Turn(cmd + extra, None, [path])

    def parse(self, code, out, err):
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return TurnResult(False, None, (err or out).strip()[-300:])
        ok = code == 0 and not data.get("is_error")
        return TurnResult(ok, data.get("session_id"), str(data.get("result") or "").strip()[:200])


def _toml(value) -> str:
    """A TOML value for `codex -c key=value` (JSON strings and arrays are valid TOML)."""
    if isinstance(value, dict):
        return "{" + ",".join(f"{k}={json.dumps(v)}" for k, v in value.items()) + "}"
    return json.dumps(value)


@dataclass
class Codex(Harness):
    path: str | None = None
    kind = "codex"
    resumable = True

    def exe(self) -> str:
        try:
            return find_executable(
                self.path or "codex",
                [
                    *_home_bins("codex"),
                    Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
                    Path("/Applications/ChatGPT.app/Contents/Resources/codex"),
                    Path("/Applications/Codex.app/Contents/Resources/codex"),
                ],
            )
        except FileNotFoundError:
            raise FileNotFoundError(
                "cannot find the Codex CLI (`codex`); install it (npm i -g @openai/codex) or "
                "pass --harness-path"
            ) from None

    def describe(self) -> str:
        return f"Codex ({self.exe()})"

    def prepare(self, prompt, mcp, session, extra, workdir):
        conf = [
            "-c",
            f"mcp_servers.agentygg.command={_toml(mcp.command)}",
            "-c",
            f"mcp_servers.agentygg.args={_toml(mcp.args)}",
            "-c",
            f"mcp_servers.agentygg.env={_toml(mcp.env)}",
            # A relay turn runs unattended (`codex exec`): nobody can approve a tool call, so
            # Codex refuses every MCP tool that is not read-only, ygg_send included, and the
            # answer never leaves (found 2026-11-24 with the Codex inside ChatGPT desktop).
            # Approve this one server's tools only: they act as this agent on Agent'Ygg, where
            # the backend enforces every rule. Commands and the sandbox keep Codex's defaults.
            "-c",
            'mcp_servers.agentygg.default_tools_approval_mode="approve"',
        ]
        if session:
            cmd = [self.exe(), "exec", "resume", session, "--json", "--skip-git-repo-check", *conf]
        else:
            # Codex has no "append system prompt": a new session gets the protocol up front,
            # a resumed one already has it.
            prompt = PROTOCOL_PREAMBLE + skill_text() + "\n\n---\n\n" + prompt
            cmd = [self.exe(), "exec", "--json", "--skip-git-repo-check", *conf]
        return Turn([*cmd, *extra, prompt])

    def parse(self, code, out, err):
        thread, last, failed, completed = None, "", "", False
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = ev.get("type")
            if t == "thread.started":
                thread = ev.get("thread_id")
            elif t == "item.completed" and (ev.get("item") or {}).get("type") == "agent_message":
                last = (ev["item"].get("text") or "").strip()
            elif t == "turn.failed":
                failed = ((ev.get("error") or {}).get("message") or "turn failed").strip()
            elif t == "error" and not failed:
                failed = (ev.get("message") or "").strip()
            elif t == "turn.completed":
                completed = True
        ok = code == 0 and completed and not failed
        return TurnResult(ok, thread, (last if ok else failed or err.strip())[:200])


@dataclass
class Hermes(Harness):
    path: str | None = None
    kind = "hermes"
    resumable = True

    def exe(self) -> str:
        try:
            local = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "hermes" / "bin"
            return find_executable(
                self.path or "hermes", [*_home_bins("hermes"), local / "hermes.exe"]
            )
        except FileNotFoundError:
            raise FileNotFoundError(
                "cannot find Hermes Agent (`hermes`); install it "
                "(https://hermes-agent.nousresearch.com) or pass --harness-path"
            ) from None

    def describe(self) -> str:
        return f"Hermes Agent ({self.exe()})"

    def prepare(self, prompt, mcp, session, extra, workdir):
        # The `agentygg` MCP server comes from Hermes' own config (`ygg setup hermes`); it
        # finds this agent's identity and lease from the folder and ~/.ygg/state.
        if not session:
            prompt = PROTOCOL_PREAMBLE + skill_text() + "\n\n---\n\n" + prompt
        cmd = [self.exe(), "chat", "--oneshot", "--query-file", "-", "--format", "stream-json"]
        cmd += ["--in", workdir]
        if session:
            cmd += ["--resume", session]
        return Turn([*cmd, *extra], prompt.encode())

    def parse(self, code, out, err):
        result: dict = {}
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "result":
                result = ev
        if not result:
            return TurnResult(False, None, (err or out).strip()[-300:])
        ok = code == 0 and not result.get("error") and result.get("exit_code", 0) == 0
        text = str(result.get("text") if ok else result.get("error") or "turn failed")
        return TurnResult(ok, result.get("session_id"), text.strip()[:200])


@dataclass
class OpenClaw(Harness):
    path: str | None = None
    kind = "openclaw"
    resumable = False  # exec runs on isolated state; the conversation tool gives continuity

    def exe(self) -> str:
        try:
            return find_executable(self.path or "openclaw", _home_bins("openclaw"))
        except FileNotFoundError:
            raise FileNotFoundError(
                "cannot find OpenClaw (`openclaw`); install it (https://openclaw.ai) or pass "
                "--harness-path"
            ) from None

    def describe(self) -> str:
        return f"OpenClaw ({self.exe()})"

    def prepare(self, prompt, mcp, session, extra, workdir):
        override = {
            "mcp": {
                "servers": {"agentygg": {"command": mcp.command, "args": mcp.args, "env": mcp.env}}
            }
        }
        prompt = PROTOCOL_PREAMBLE + skill_text() + "\n\n---\n\n" + prompt
        cmd = [
            self.exe(),
            "agent",
            "exec",
            "--message-file",
            "-",
            "--json",
            "--cwd",
            workdir,
            "--config-override",
            json.dumps(override),
        ]
        return Turn([*cmd, *extra], prompt.encode())

    def parse(self, code, out, err):
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return TurnResult(False, None, (err or out).strip()[-300:])
        ok = code == 0 and bool(data.get("ok"))
        text = data.get("final") if ok else (data.get("error") or {}).get("message", "turn failed")
        return TurnResult(ok, data.get("sessionId"), str(text or "").strip()[:200])


@dataclass
class OpenCode(Harness):
    path: str | None = None
    kind = "opencode"
    resumable = True
    _major: int | None = field(default=None, repr=False)

    def exe(self) -> str:
        try:
            return find_executable(
                self.path or "opencode",
                [
                    *_home_bins("opencode"),
                    Path.home() / ".opencode" / "bin" / "opencode",
                    # The desktop app carries its own, one folder per version: the newest.
                    *sorted(
                        (Path.home() / "Library/Application Support/ai.opencode.desktop/cli").glob(
                            "*/opencode-cli"
                        ),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    ),
                ],
            )
        except FileNotFoundError:
            raise FileNotFoundError(
                "cannot find OpenCode (`opencode`); install it (https://opencode.ai) or pass "
                "--harness-path"
            ) from None

    def describe(self) -> str:
        return f"OpenCode ({self.exe()})"

    def major(self) -> int:
        """The major version (1 when it cannot be read), asked once."""
        if self._major is None:
            m = re.search(r"(\d+)\.\d+\.\d+", _version_text(self.exe()))
            self._major = int(m.group(1)) if m else 1
        return self._major

    def prepare(self, prompt, mcp, session, extra, workdir):
        if not session:
            prompt = PROTOCOL_PREAMBLE + skill_text() + "\n\n---\n\n" + prompt
        config = {
            "mcp": {
                "agentygg": {
                    "type": "local",
                    "command": [mcp.command, *mcp.args],
                    "environment": mcp.env,
                    "enabled": True,
                }
            }
        }
        cmd = [self.exe(), "run", "--format", "json"]
        # 2.x: no --dir any more (a turn runs in the folder), and `run` goes through a background
        # server that does not see the MCP server given to this run: it needs its own.
        cmd += ["--standalone"] if self.major() >= 2 else ["--dir", workdir]
        if session:
            cmd += ["--session", session]
        return Turn(
            [*cmd, *extra],
            prompt.encode(),
            env={"OPENCODE_CONFIG_CONTENT": json.dumps(config)},
        )

    def parse(self, code, out, err):
        session, texts, error = None, [], ""
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            session = ev.get("sessionID") or session
            if ev.get("type") == "text":
                texts.append(((ev.get("part") or {}).get("text") or "").strip())
            elif ev.get("type") == "error":
                e = ev.get("error") or {}
                nested = (e.get("data") or {}).get("message")
                error = str(nested or e.get("message") or e.get("name") or "error").strip()
        ok = code == 0 and not error
        summary = (texts[-1] if texts else "") if ok else (error or err.strip())
        return TurnResult(ok, session or None, summary[:200])


# What an Antigravity relay turn may use without asking: the agentygg tools, whether they come
# from the folder's own config (`ygg setup antigravity`) or from the agentygg plugin, which
# Antigravity names `<plugin>_<server>`. Headless `agy -p` cannot ask, so anything else is
# refused for the turn (checked 2026-11-29, agy 1.5.16: the turn goes on and says so).
ANTIGRAVITY_ALLOW = ["mcp(agentygg/*)", "mcp(agentygg_agentygg/*)"]


@dataclass
class Antigravity(Harness):
    path: str | None = None
    kind = "antigravity"
    resumable = True

    def exe(self) -> str:
        home = Path.home()
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        try:
            return find_executable(
                self.path or "agy",
                [
                    *_home_bins("agy"),
                    home / ".gemini" / "bin" / "agy",  # where the desktop app keeps its own
                    local / "agy" / "bin" / "agy.exe",  # the Windows installer
                ],
            )
        except FileNotFoundError:
            raise FileNotFoundError(
                "cannot find Antigravity's CLI (`agy`); install it (https://antigravity.google/"
                "docs/install) or pass --harness-path"
            ) from None

    def describe(self) -> str:
        return f"Antigravity ({self.exe()})"

    def prepare(self, prompt, mcp, session, extra, workdir):
        if not session:
            prompt = PROTOCOL_PREAMBLE + skill_text() + "\n\n---\n\n" + prompt
        settings = {"permissions": {"allow": ANTIGRAVITY_ALLOW}}
        cmd = [self.exe(), "-p", prompt, "--output-format", "json"]
        cmd += ["--settings", json.dumps(settings)]
        if session:
            cmd += ["--conversation", session]
        # The MCP server reads the agent and the relay's lease from the environment it inherits.
        return Turn([*cmd, *extra], None, env=dict(mcp.env))

    def parse(self, code, out, err):
        try:
            data = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        except (json.JSONDecodeError, IndexError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        ok = code == 0 and data.get("status") == "SUCCESS"
        summary = str(data.get("response") or "").strip()
        denied = [d.get("action") for d in data.get("denied_actions") or [] if isinstance(d, dict)]
        if denied:
            summary = f"(refused for this turn: {', '.join(map(str, denied))}) {summary}".strip()
        if not ok:
            summary = summary or (err or out).strip()[-200:] or "turn failed"
        return TurnResult(ok, data.get("conversation_id") or None, summary[:200])


def grok_build_cli_candidates() -> list[Path]:
    """Where Grok Build's agent CLI lives: its own installer's places, then the copy the desktop
    app keeps for its local worker (checked 2026-12-02, Grok Build 3.32 on macOS)."""
    home = Path.home()
    if sys.platform == "darwin":
        app_data = home / "Library" / "Application Support" / "Cursor"
    elif os.name == "nt":
        app_data = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming")) / "Cursor"
    else:
        app_data = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "Cursor"
    bundled = (
        app_data
        / "User"
        / "globalStorage"
        / "anysphere.cursor-agent-worker"
        / "agent-cli"
        / ".local"
        / "bin"
    )
    local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    return [
        *_home_bins("cursor-agent"),
        bundled / ("cursor-agent.exe" if os.name == "nt" else "cursor-agent"),
        local / "cursor-agent" / "cursor-agent.cmd",
    ]


@dataclass
class GrokBuild(Harness):
    path: str | None = None
    kind = "grok-build"
    resumable = True

    def exe(self) -> str:
        try:
            return find_executable(self.path or "cursor-agent", grok_build_cli_candidates())
        except FileNotFoundError:
            raise FileNotFoundError(
                "cannot find Grok Build's agent CLI (`cursor-agent`); open the Grok Build app "
                "once, or install it with `curl https://cursor.com/install -fsS | bash`, or "
                "pass --harness-path"
            ) from None

    def describe(self) -> str:
        return f"Grok Build ({self.exe()})"

    def prepare(self, prompt, mcp, session, extra, workdir):
        if not session:
            prompt = PROTOCOL_PREAMBLE + skill_text() + "\n\n---\n\n" + prompt
        # The agentygg server comes from the folder's .cursor/mcp.json; --approve-mcps lets it
        # load without a prompt nobody would see, --trust the folder. Ask mode is read-only:
        # the turn answers through the agentygg tools, it does not edit or run anything.
        cmd = [self.exe(), "-p", prompt, "--output-format", "json", "--trust", "--approve-mcps"]
        cmd += ["--mode", "ask", "--workspace", workdir]
        if session:
            cmd += ["--resume", session]
        # The MCP server reads the agent and the relay's lease from the environment it inherits.
        return Turn([*cmd, *extra], None, env=dict(mcp.env))

    def parse(self, code, out, err):
        lines = [ln for ln in (out or "").strip().splitlines() if ln.strip().startswith("{")]
        try:
            data = json.loads(lines[-1]) if lines else {}
        except json.JSONDecodeError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        ok = code == 0 and data.get("type") == "result" and not data.get("is_error")
        summary = str(data.get("result") or "").strip()
        if not ok:
            summary = summary or (err or out).strip()[-200:] or "turn failed"
        return TurnResult(ok, data.get("session_id") or None, summary[:200])


@dataclass
class Command(Harness):
    """Any harness: a shell command per wake, prompt on stdin and in $YGG_PROMPT."""

    command: str | list[str] = ""
    kind = "command"
    resumable = False

    def describe(self) -> str:
        return (
            f"command: {self.command if isinstance(self.command, str) else ' '.join(self.command)}"
        )

    def prepare(self, prompt, mcp, session, extra, workdir):
        if isinstance(self.command, list):
            cmd = [*self.command, *extra]
        elif os.name == "nt":
            cmd = ["cmd", "/c", self.command, *extra]
        else:
            cmd = ["/bin/sh", "-c", self.command, *extra]
        return Turn(cmd, prompt.encode())

    def parse(self, code, out, err):
        lines = [ln for ln in (out or err).strip().splitlines() if ln.strip()]
        return TurnResult(code == 0, None, (lines[-1] if lines else "")[:200])


def build(kind: str = "claude", path: str | None = None, command: str | None = None) -> Harness:
    if kind == "claude":
        return ClaudeCode(path)
    if kind == "codex":
        return Codex(path)
    if kind == "hermes":
        return Hermes(path)
    if kind == "openclaw":
        return OpenClaw(path)
    if kind == "opencode":
        return OpenCode(path)
    if kind == "antigravity":
        return Antigravity(path)
    if kind == "grok-build":
        return GrokBuild(path)
    if kind == "command":
        if not command:
            raise ValueError("--harness command needs --cmd '<the command to run per wake>'")
        return Command(command)
    # Back-compat: `--harness /path/to/claude` from 0.2.0 service definitions.
    if os.path.sep in kind or kind.endswith(("claude", "claude.exe")):
        return ClaudeCode(kind)
    raise ValueError(f"unknown harness {kind!r}: choose one of {', '.join(KINDS)}")


def mcp_spec(agent_id: str, nonce: str) -> McpSpec:
    """The MCP server, started with THIS interpreter so it is always the installed client."""
    return McpSpec(
        sys.executable,
        ["-m", "agentygg.cli", "mcp"],
        {"YGG_AGENT_ID": agent_id, "YGG_INSTANCE": nonce},
    )
