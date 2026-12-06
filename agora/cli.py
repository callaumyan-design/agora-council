"""Rich command-line interface for Agora Council (`agora debate`, `agora list`, `agora export`)."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from .engine import run_deliberation_stream
from .models import DeliberationMode, DeliberationRequest
from .storage import AgoraStorage, export_session_markdown

console = Console()


async def _cmd_debate(
    question: str,
    context: str,
    mode: str,
    rounds: int,
    output_file: Optional[str],
) -> None:
    storage = AgoraStorage()
    req = DeliberationRequest(
        question=question,
        context=context,
        mode=DeliberationMode(mode),
        rebuttal_rounds=rounds,
    )

    console.print(
        Panel.fit(
            f"[bold]命题：[/bold]{question}\n[dim]协议：{mode} · 交锋轮数：{rounds}[/dim]",
            title="枢机 · Agora Council 多模型协同思辨",
            border_style="cyan",
        )
    )

    final_session_id = ""
    async for ev in run_deliberation_stream(req, storage):
        etype = ev.get("type")
        if etype == "session_init":
            final_session_id = ev["session_id"]
            engine_tag = "真实 API 联网模式" if ev["live_mode"] else "内置高仿真推演沙盒"
            console.print(f"[dim]会话 ID: {final_session_id} · 运行引擎: {engine_tag}[/dim]\n")
        elif etype == "phase_start":
            console.rule(f"[bold yellow]{ev['title']}[/bold yellow]")
        elif etype == "proposal_ready":
            p = ev["proposal"]
            console.print(
                f"  ✓ [bold]{p['display_name']}[/bold] ({p['stance_name']} · 匿名代号 {p['alias']}) 完成立论 [{p['latency_ms']}ms]"
            )
        elif etype == "review_ready":
            r = ev["review"]
            order_str = " > ".join(r["ranking"])
            console.print(f"  ✓ [bold]{r['reviewer_name']}[/bold] 完成盲评质询 → 排序: [cyan]{order_str}[/cyan]")
        elif etype == "rebuttal_ready":
            t = ev["turn"]
            console.print(
                f"  ⇄ 第 {ev['round_num']} 轮 · [bold]{t['seat_name']}[/bold] ({t['alias']}) "
                f"动作: [magenta]{t['stance_action']}[/magenta] · 置信度 {t['confidence']}%"
            )
        elif etype == "scoreboard_update":
            sb = ev["scoreboard"]
            tbl = Table(title=f"共识计分榜 ({ev['stage']}) · 共识指数 {sb['consensus_index']}% · Kendall's W={sb['kendalls_w']}")
            tbl.add_column("名次", justify="center")
            tbl.add_column("代号")
            tbl.add_column("席位模型")
            tbl.add_column("认知透镜")
            tbl.add_column("综合分", justify="right")
            tbl.add_column("Borda", justify="right")
            for idx, row in enumerate(sb["leaderboard"], 1):
                tbl.add_row(
                    f"#{idx}",
                    f"方案 {row['alias']}",
                    row["display_name"],
                    row["stance_name"],
                    str(row["composite_score"]),
                    str(row["borda_points"]),
                )
            console.print(tbl)
        elif etype == "synthesis_ready":
            syn = ev["synthesis"]
            console.print()
            console.print(
                Panel(
                    Markdown(syn["content"]),
                    title=f"共同最优决策白皮书 · {syn['arbiter_name']}",
                    border_style="green",
                )
            )

    if output_file and final_session_id:
        sess = storage.get_session(final_session_id)
        if sess:
            Path(output_file).write_text(export_session_markdown(sess), encoding="utf-8")
            console.print(f"\n[bold green]✓ 已导出决策白皮书至：[/bold green]{output_file}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="agora", description="枢机 (Agora Council) 多模型协同思辨命令行工具")
    sub = parser.add_subparsers(dest="command")

    p_debate = sub.add_parser("debate", help="发起一场多模型思辨与最优决策")
    p_debate.add_argument("question", help="需要决策或判断的核心问题")
    p_debate.add_argument("--context", default="", help="补充背景或约束条件")
    p_debate.add_argument(
        "--mode",
        choices=["deep_debate", "fast_council", "red_blue"],
        default="deep_debate",
        help="思辨协议模式",
    )
    p_debate.add_argument("--rounds", type=int, default=2, choices=[1, 2, 3], help="交锋反驳轮数")
    p_debate.add_argument("--output", "-o", default=None, help="将决策白皮书导出为 Markdown 文件路径")

    sub.add_parser("list", help="列出本地历史决策会话")

    p_export = sub.add_parser("export", help="导出指定会话的 Markdown 决策白皮书")
    p_export.add_argument("session_id", help="会话 ID")
    p_export.add_argument("--output", "-o", default=None, help="输出文件路径（默认打印至终端）")

    p_serve = sub.add_parser("serve", help="启动 Web 协同思辨工作台")
    p_serve.add_argument("--host", default="0.0.0.0")
    p_serve.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()

    if args.command == "debate":
        asyncio.run(_cmd_debate(args.question, args.context, args.mode, args.rounds, args.output))
    elif args.command == "list":
        storage = AgoraStorage()
        rows = storage.list_sessions(limit=30)
        tbl = Table(title="枢机历史决策档案")
        tbl.add_column("Session ID", style="cyan")
        tbl.add_column("决策标题")
        tbl.add_column("模式")
        tbl.add_column("共识度", justify="right")
        tbl.add_column("时间")
        for r in rows:
            tbl.add_row(
                r["session_id"],
                r["title"],
                r["mode"],
                f"{r['consensus_index']}%",
                r["created_at"],
            )
        console.print(tbl)
    elif args.command == "export":
        storage = AgoraStorage()
        sess = storage.get_session(args.session_id)
        if not sess:
            console.print(f"[red]未找到会话：{args.session_id}[/red]")
            raise SystemExit(1)
        md = export_session_markdown(sess)
        if args.output:
            Path(args.output).write_text(md, encoding="utf-8")
            console.print(f"[green]已导出至 {args.output}[/green]")
        else:
            console.print(md)
    else:
        import uvicorn

        host = getattr(args, "host", "0.0.0.0")
        port = getattr(args, "port", 8000)
        uvicorn.run("agora.main:app", host=host, port=port)


if __name__ == "__main__":
    main()
