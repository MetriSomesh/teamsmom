"""CLI entry point for TeamsMoM."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="teamsmom",
        description="Live Teams meeting listener bridged to your signed-in Antigravity CLI.",
    )
    parser.add_argument(
        "--title",
        "-t",
        help="Optional meeting title to prefill when launching the live UI.",
    )
    parser.add_argument(
        "--output-dir",
        "-o",
        help="Override the folder where generated HTML MoM files are saved.",
    )
    parser.add_argument(
        "--from-transcript",
        help="Generate an HTML MoM directly from an existing transcript (.txt, .jsonl, or .vtt) without recording.",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not auto-open the generated HTML file in the browser.",
    )
    return parser


def _generate_from_file(path_str: str, title: str | None, output_dir: str | None, no_browser: bool) -> int:
    import webbrowser
    from datetime import datetime
    from rich.console import Console
    from .bridge import AntigravityBridge
    from .html_renderer import render_meeting_html, update_archive_index
    from .transcriber import load_transcript_file

    console = Console()
    cfg = load_config()
    if output_dir:
        cfg.output_dir = str(Path(output_dir).expanduser().resolve())

    source = Path(path_str).expanduser().resolve()
    if not source.exists():
        console.print(f"[red]File not found:[/red] {source}")
        return 1

    entries = load_transcript_file(source)
    if not entries:
        console.print("[red]No transcript segments could be parsed from that file.[/red]")
        return 1

    meeting_title = title or source.stem.replace("_", " ").title()
    console.print(f"[bold]Parsed {len(entries)} segments.[/bold] Connecting to Antigravity...")
    bridge = AntigravityBridge(cfg)
    model_id, model_label = bridge.resolve_model()
    console.print(f"Using model: [cyan]{model_label}[/cyan] ({model_id})")

    mom = bridge.generate_mom(
        meeting_title=meeting_title,
        entries=entries,
        started_at=datetime.now(),
        duration_seconds=entries[-1].end if entries else 0.0,
    )
    html_path = render_meeting_html(mom=mom, entries=entries, output_dir=Path(cfg.output_dir), cfg=cfg)
    index_path = update_archive_index(Path(cfg.output_dir))
    console.print(f"[green]Saved MoM:[/green] {html_path}")
    console.print(f"[green]Updated archive:[/green] {index_path}")
    if not no_browser:
        webbrowser.open(html_path.as_uri())
    return 0


def _reset_terminal() -> None:
    """Disable mouse/focus reporting and restore cursor if a TUI run exits unexpectedly."""
    if sys.stdout and sys.stdout.isatty():
        try:
            sys.stdout.write("\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.from_transcript:
        return _generate_from_file(args.from_transcript, args.title, args.output_dir, args.no_browser)

    from .tui import TeamsMoMApp

    cfg = load_config()
    if args.output_dir:
        cfg.output_dir = str(Path(args.output_dir).expanduser().resolve())

    app = TeamsMoMApp(cfg=cfg, initial_title=args.title or "")
    try:
        app.run()
    finally:
        _reset_terminal()
    return 0


if __name__ == "__main__":
    sys.exit(main())
