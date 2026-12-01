"""``python -m bench_run.skills install|list-src``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from bench_run.skills.install import install_skills, list_src, resolve_dest


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m bench_run.skills",
        description="Install bundled bench-run agent skills into a host skills directory.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    inst = sub.add_parser("install", help="Copy skills into global/user or project .grok/skills")
    dest = inst.add_mutually_exclusive_group(required=True)
    dest.add_argument(
        "--global",
        dest="global_",
        action="store_true",
        help="Install to $GROK_HOME/skills or ~/.grok/skills",
    )
    dest.add_argument(
        "--user",
        action="store_true",
        help="Same as --global (Grok user skills home)",
    )
    dest.add_argument(
        "--project",
        nargs="?",
        const=".",
        metavar="PATH",
        help="Install to PATH/.grok/skills (default PATH=.)",
    )
    inst.add_argument(
        "--skill",
        action="append",
        dest="skills",
        metavar="NAME",
        help="Skill name (repeatable); default: all bundled",
    )
    inst.add_argument("--force", action="store_true", help="Overwrite existing skill dirs")

    sub.add_parser("list-src", help="List bundled skill names")

    args = p.parse_args(argv)

    if args.cmd == "list-src":
        try:
            for name in list_src():
                print(name)
        except FileNotFoundError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0

    # install
    try:
        project = Path(args.project).resolve() if args.project is not None else None
        dest_dir = resolve_dest(global_=args.global_, user=args.user, project=project)
        written = install_skills(dest_dir, skills=args.skills, force=args.force)
    except (ValueError, FileNotFoundError, FileExistsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"installed {len(written)} skill(s) → {dest_dir}")
    for path in written:
        print(f"  {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
