"""Typer CLI for LiveHarness (`serve`, `eval`, `bench`)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from liveharness.benchmarks import run_all_offline_benchmarks
from liveharness.config import HarnessConfig, ProviderConfig, get_data_dir
from liveharness.evals.runner import run_eval_suite
from liveharness.evals.seed_data import ensure_analytics_db
from liveharness.runtime.engine import AgentRuntime
from liveharness.server.app import create_app
from liveharness.storage.event_store import EventStore

app = typer.Typer(name="liveharness", help="LiveHarness Agent Studio CLI")
console = Console()


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind host"),
    port: int = typer.Option(8000, help="Bind port"),
) -> None:
    """Start LiveHarness FastAPI server + Studio UI."""
    application = create_app()
    uvicorn.run(application, host=host, port=port, log_level="info")


@app.command(name="eval")
def eval_cmd(
    mode: str = typer.Option("testbed", help="Execution mode: 'testbed' (zero-key) or 'live' (BYOK)"),
    preset: str = typer.Option("wire_testbed", help="Provider preset for live mode"),
    model: str = typer.Option("", help="Model name override"),
    base_url: str = typer.Option("", help="Custom OpenAI-compatible base_url"),
    api_key: str = typer.Option("", envvar="LIVEHARNESS_API_KEY", help="API key for live mode"),
    json_out: Path | None = typer.Option(None, help="Optional JSON output path"),
) -> None:
    """Run all 15 objectively verifiable evaluation tasks (SQL + Pytest + Adversarial Security)."""
    if mode == "live" and not api_key:
        console.print("[red]Error:[/red] --mode live requires --api-key or LIVEHARNESS_API_KEY.")
        raise typer.Exit(code=2)

    async def _run() -> int:
        data_dir = get_data_dir()
        store = EventStore(data_dir / "liveharness.db")
        analytics = ensure_analytics_db(data_dir / "analytics.db")
        cfg = HarnessConfig()
        if mode == "live":
            cfg = cfg.apply_patch(
                {
                    "provider": ProviderConfig(
                        mode="live",
                        preset=preset,  # type: ignore[arg-type]
                        base_url=base_url,
                        model=model or "deepseek-chat",
                        api_key=api_key,
                    ).model_dump()
                }
            )
        runtime = AgentRuntime(store=store, data_dir=data_dir, analytics_db_path=analytics, default_config=cfg)
        try:
            report = await run_eval_suite(runtime, mode=mode)
        finally:
            await runtime.close()
            store.close()

        table = Table(title=f"LiveHarness Objective Verifier Suite [{report.provider_label}]")
        table.add_column("ID", style="cyan")
        table.add_column("Category")
        table.add_column("Status")
        table.add_column("Steps", justify="right")
        table.add_column("Tokens", justify="right")
        table.add_column("KV Hit", justify="right")
        table.add_column("Reason")
        for r in report.results:
            st = "[green]PASS[/green]" if r.passed else "[red]FAIL[/red]"
            table.add_row(
                r.task_id,
                r.category,
                st,
                str(r.step_count),
                str(r.total_tokens),
                f"{r.kv_hit_rate * 100:.1f}%",
                r.reason[:72],
            )
        console.print(table)
        console.print(
            f"Summary: {report.passed_tasks}/{report.total_tasks} passed "
            f"({report.pass_rate * 100:.1f}%) in {report.duration_ms:.1f} ms"
        )
        if json_out:
            json_out.parent.mkdir(parents=True, exist_ok=True)
            json_out.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        return 0 if report.passed_tasks == report.total_tasks else 1

    code = asyncio.run(_run())
    raise typer.Exit(code=code)


@app.command()
def bench(
    json_out: Path | None = typer.Option(None, help="Optional path to save JSON benchmark report"),
) -> None:
    """Run offline engineering benchmarks (SQLite WAL, 64-tool MCP Router, KV-Cache X-Ray, Security Guard)."""
    report = run_all_offline_benchmarks(save=True)
    if json_out:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    console.print_json(data=report)


if __name__ == "__main__":
    app()
