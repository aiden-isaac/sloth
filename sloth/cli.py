"""Command-line entry point; execution and UI share the same operations."""
import argparse
from pathlib import Path
import sys
import subprocess
import math

from . import __version__
from .config import load_config


def parser():
    cli = argparse.ArgumentParser(description='Verified OpenSpec tasks for slow local models')
    cli.add_argument('--version', action='version', version=__version__)
    cli.add_argument('--project', type=Path, default=Path.cwd())
    cli.add_argument('--config', type=Path, help='Sloth JSON configuration (external tools and profiles)')
    commands = cli.add_subparsers(dest='command')
    run = commands.add_parser('run', help='Implement a reviewed change on a separate worktree')
    run.add_argument('change')
    run.add_argument('--draft', action='store_true', help='One unchecked attempt per task')
    run.add_argument('--brief', action='store_true', help='Use the project sloth-draft.json brief')
    run.add_argument('--profile', required=True)
    run.add_argument('--duration', type=float, help='Stop scheduling new tasks after this many seconds')
    for name in ('resume', 'verify'):
        command = commands.add_parser(name, help='Resume or independently verify a retained run')
        command.add_argument('run', type=Path)
        if name == 'resume':
            command.add_argument('--duration', type=float, help='Explicitly set a new scheduling duration in seconds')
    qualify = commands.add_parser('qualify', help='Qualify a local profile in a disposable Git project')
    qualify.add_argument('profile')
    return cli


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    try:
        config = load_config(args.config)
        if not args.project.is_dir():
            raise ValueError(f'Project directory does not exist: {args.project}')
        if args.command in ('run', 'resume') and args.duration is not None:
            if not math.isfinite(args.duration) or args.duration <= 0:
                raise ValueError('duration must be positive and finite')
        if args.command == 'run':
            from .runner import start
            result = start(args.project, args.change, args.profile, config, args.duration, args.draft, args.brief)
            print(f'{result["phase"]}: review branch {result["branch"]}')
            return 0
        if args.command == 'resume':
            from .runner import resume
            result = resume(args.run, config if args.config else None, args.duration)
            print(f'{result["phase"]}: review branch {result["branch"]}')
            return 0
        if args.command == 'verify':
            from .runner import verify
            result = verify(args.run)
            print(f'{result["phase"]}: review {result["base"]}...{result["branch"]}; logs {result["directory"]}')
            return 0
        if args.command == 'qualify':
            from .qualification import qualify
            result = qualify(args.profile, config)
            print(f'Profile qualified: {args.profile}; synthetic exercise: {result["run_directory"]}')
            return 0
        if args.command is None:
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise ValueError('The dashboard needs a terminal; use sloth --help for headless commands')
            from .ui import open_dashboard
            open_dashboard(args.project, config)
            return 0
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f'sloth: {exc}', file=sys.stderr)
        return 1

