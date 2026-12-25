"""Documentation contract tests: prevent drift between Organon code and README docs."""

from __future__ import annotations

import argparse
import ast
import pathlib
import re
import shlex
import sys
import unittest
from typing import Dict, List, Set, Tuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from organon.cli import build_parser
from organon.providers.docs import DOC_ROOT_NAMES, MONOREPO_CONTAINERS
from organon.providers import memory as memory_provider

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
README_FILES = ("README.md", "README.zh-CN.md")
MEMORY_PROVIDER_PATH = pathlib.Path(memory_provider.__file__).resolve()


def _collect_parser_spec(
    parser: argparse.ArgumentParser, prefix: Tuple[str, ...] = ()
) -> Dict[Tuple[str, ...], Set[str]]:
    """Recursively collect `(subcommand_tuple -> set of non-help option flags)` from an ArgumentParser."""
    spec: Dict[Tuple[str, ...], Set[str]] = {}
    flags: Set[str] = set()
    for action in parser._actions:
        for opt in action.option_strings:
            if opt not in ("-h", "--help"):
                flags.add(opt)
    spec[prefix] = flags
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, subparser in action.choices.items():
                spec.update(_collect_parser_spec(subparser, prefix + (name,)))
    return spec


def _extract_fenced_bash_commands(markdown_text: str) -> List[Tuple[int, str]]:
    """Extract `(line_no, command_line)` for `orgn` / `organon` commands in fenced shell blocks."""
    commands: List[Tuple[int, str]] = []
    in_shell_fence = False
    for idx, raw_line in enumerate(markdown_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            lang = stripped[3:].strip().lower()
            if not in_shell_fence:
                in_shell_fence = lang in ("bash", "sh", "shell", "zsh")
            else:
                in_shell_fence = False
            continue
        if not in_shell_fence or not stripped or stripped.startswith("#"):
            continue
        if re.match(r"^(?:orgn|organon)\b", stripped):
            commands.append((idx, stripped))
    return commands


def _strip_shell_comment(line: str) -> str:
    """Remove trailing `# ...` shell comment outside quotes."""
    in_single = False
    in_double = False
    for i, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double and (i == 0 or line[i - 1].isspace()):
            return line[:i].strip()
    return line.strip()


def _extract_doc_table_row(markdown_text: str, branch_prefix: str) -> str:
    """Return the markdown table row for ``| `<branch_prefix>` | ... |``."""
    pattern = re.compile(rf"^\|\s*`{re.escape(branch_prefix)}`\s*\|.*$", re.MULTILINE)
    m = pattern.search(markdown_text)
    if not m:
        raise AssertionError(f"Could not find Unified URI table row for `{branch_prefix}`")
    return m.group(0)


def _extract_memory_uri_schemes(source_path: pathlib.Path) -> Set[str]:
    """Introspect `MemoryProvider.activate` AST to collect all supported `memory://` URI targets/prefixes."""
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    schemes: Set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "MemoryProvider":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "activate":
                    for sub in ast.walk(item):
                        # target == "bootstrap" / "amh/corrections" / "amh/fleeting"
                        if (
                            isinstance(sub, ast.Compare)
                            and isinstance(sub.left, ast.Name)
                            and sub.left.id == "target"
                            and len(sub.ops) == 1
                            and isinstance(sub.ops[0], ast.Eq)
                            and len(sub.comparators) == 1
                            and isinstance(sub.comparators[0], ast.Constant)
                            and isinstance(sub.comparators[0].value, str)
                        ):
                            schemes.add(f"memory://{sub.comparators[0].value}")
                        # target.startswith("search/") / target.startswith(("host/", "mount/"))
                        if (
                            isinstance(sub, ast.Call)
                            and isinstance(sub.func, ast.Attribute)
                            and isinstance(sub.func.value, ast.Name)
                            and sub.func.value.id == "target"
                            and sub.func.attr == "startswith"
                            and sub.args
                        ):
                            arg = sub.args[0]
                            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                                schemes.add(f"memory://{arg.value}")
                            elif isinstance(arg, (ast.Tuple, ast.List)):
                                for elt in arg.elts:
                                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                        schemes.add(f"memory://{elt.value}")
    return schemes


class DocsContractTestCase(unittest.TestCase):
    """Contract drift gates keeping README.md and README.zh-CN.md aligned with Organon code."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.parser = build_parser()
        cls.parser_spec = _collect_parser_spec(cls.parser)
        cls.readmes: Dict[str, str] = {
            name: (REPO_ROOT / name).read_text(encoding="utf-8")
            for name in README_FILES
        }

    def test_cli_subcommands_and_flags_documented_in_readmes(self) -> None:
        """Every CLI subcommand and non-help flag in `build_parser()` must be documented."""
        all_flags: Dict[str, List[str]] = {}
        for cmd_path, flags in self.parser_spec.items():
            cmd_label = " ".join(cmd_path) if cmd_path else "<root>"
            for flag in sorted(flags):
                all_flags.setdefault(flag, []).append(cmd_label)

        for readme_name, content in self.readmes.items():
            missing_cmds: List[str] = []
            for cmd_path in sorted(self.parser_spec):
                if not cmd_path:
                    continue
                cmd_str = " ".join(cmd_path)
                if not re.search(rf"\b(?:orgn|organon)\s+{re.escape(cmd_str)}\b", content):
                    missing_cmds.append(cmd_str)

            missing_flags: List[str] = []
            for flag, owners in sorted(all_flags.items()):
                if not re.search(rf"(?<![A-Za-z0-9_-]){re.escape(flag)}(?![A-Za-z0-9_-])", content):
                    missing_flags.append(f"{flag} ({', '.join(owners)})")

            self.assertEqual(
                missing_cmds,
                [],
                f"{readme_name} is missing documented CLI subcommands: {missing_cmds}",
            )
            self.assertEqual(
                missing_flags,
                [],
                f"{readme_name} is missing documented CLI flags from build_parser(): {missing_flags}",
            )

    def test_documented_cli_commands_and_flags_exist_in_parser(self) -> None:
        """Every `orgn`/`organon` subcommand and `--flag` in fenced bash blocks must exist in `build_parser()`."""
        for readme_name, content in self.readmes.items():
            errors: List[str] = []
            for line_no, raw_cmd in _extract_fenced_bash_commands(content):
                cleaned = _strip_shell_comment(raw_cmd)
                # Remove optional bracket syntax `[--flag val]` while keeping tokens inside
                cleaned = cleaned.replace("[", " ").replace("]", " ")
                try:
                    tokens = shlex.split(cleaned)
                except ValueError:
                    tokens = cleaned.split()
                if len(tokens) < 2:
                    continue

                args = tokens[1:]
                # Top-level option like `orgn --version`
                if args[0].startswith("-"):
                    for tok in args:
                        if tok.startswith("--"):
                            flag = tok.split("=", 1)[0]
                            if flag not in self.parser_spec[()]:
                                errors.append(f"{readme_name}:L{line_no} unknown root flag '{flag}'")
                    continue

                cmd = args[0]
                if (cmd,) not in self.parser_spec:
                    errors.append(f"{readme_name}:L{line_no} unknown subcommand '{cmd}'")
                    continue

                # `orgn mcp ...` delegates directly to mcp_proxy_main
                if cmd == "mcp":
                    continue

                cmd_path: Tuple[str, ...] = (cmd,)
                rest = args[1:]
                if rest and not rest[0].startswith("-") and (cmd, rest[0]) in self.parser_spec:
                    cmd_path = (cmd, rest[0])
                    rest = rest[1:]

                valid_flags = self.parser_spec[cmd_path]
                for tok in rest:
                    if tok.startswith("--"):
                        flag = tok.split("=", 1)[0]
                        if flag not in valid_flags:
                            errors.append(
                                f"{readme_name}:L{line_no} unknown flag '{flag}' for 'orgn {' '.join(cmd_path)}'"
                            )

            self.assertEqual(
                errors,
                [],
                f"Documented CLI drift detected in {readme_name}:\n" + "\n".join(errors),
            )

    def test_doc_root_names_match_readme_discovery_table(self) -> None:
        """The `doc://` auto-discovery table row must match `DOC_ROOT_NAMES` and `MONOREPO_CONTAINERS`."""
        expected_doc_roots = set(DOC_ROOT_NAMES)
        expected_monorepo = set(MONOREPO_CONTAINERS)

        for readme_name, content in self.readmes.items():
            row = _extract_doc_table_row(content, "doc://")

            m_roots = re.search(r"<repo>/\{([^}]+)\}/", row)
            self.assertIsNotNone(
                m_roots,
                f"{readme_name} `doc://` row is missing `<repo>/{{...}}/` auto-discovery root list",
            )
            documented_roots = {part.strip() for part in m_roots.group(1).split(",") if part.strip()}
            self.assertEqual(
                documented_roots,
                expected_doc_roots,
                f"{readme_name} `doc://` auto-discovery roots {sorted(documented_roots)} "
                f"diverge from DOC_ROOT_NAMES {sorted(expected_doc_roots)}",
            )

            m_mono = re.search(r"\{([^}]+)\}/\*/docs/", row)
            self.assertIsNotNone(
                m_mono,
                f"{readme_name} `doc://` row is missing monorepo `{{...}}/*/docs/` list",
            )
            documented_mono = {part.strip() for part in m_mono.group(1).split(",") if part.strip()}
            self.assertEqual(
                documented_mono,
                expected_monorepo,
                f"{readme_name} `doc://` monorepo containers {sorted(documented_mono)} "
                f"diverge from MONOREPO_CONTAINERS {sorted(expected_monorepo)}",
            )

            # Ensure unimplemented retro directories are not falsely claimed in the `doc://` row
            for unimplemented in ("retro/", "postmortems/", "incidents/"):
                if unimplemented.rstrip("/") not in {n.lower() for n in DOC_ROOT_NAMES}:
                    self.assertNotIn(
                        unimplemented,
                        row,
                        f"{readme_name} `doc://` row falsely claims '{unimplemented}' "
                        f"which is not in DOC_ROOT_NAMES",
                    )

    def test_memory_uri_schemes_documented_in_readmes(self) -> None:
        """All `memory://` URI schemes handled by `MemoryProvider` must be documented in READMEs."""
        schemes = _extract_memory_uri_schemes(MEMORY_PROVIDER_PATH)
        self.assertIn("memory://bootstrap", schemes)
        self.assertIn("memory://amh/corrections", schemes)
        self.assertIn("memory://amh/fleeting", schemes)

        for readme_name, content in self.readmes.items():
            mem_row = _extract_doc_table_row(content, "memory://")
            missing: List[str] = []
            for scheme in sorted(schemes):
                # `memory://bootstrap#L` is documented as `memory://bootstrap[#L<n>]`
                if scheme == "memory://bootstrap#L":
                    if "memory://bootstrap[#L" not in mem_row and "memory://bootstrap#L" not in content:
                        missing.append(scheme)
                    continue
                if scheme not in mem_row and scheme not in content:
                    missing.append(scheme)

            self.assertEqual(
                missing,
                [],
                f"{readme_name} is missing memory:// URI schemes from MemoryProvider: {missing}",
            )


if __name__ == "__main__":
    unittest.main()
