from rich.console import Console, Group
from rich.panel import Panel
from rich.rule import Rule
from brain import DEFAULT_MODEL


def show_banner():
    console = Console()

    LOGO = """
████    ████  ████████      ████    ████    ████████    ██████████      ████████
████  ████    ████    ████  ████  ████    ████    ████  ████    ████  ████    ████
████████      ████    ████  ████████      ████    ████  ████    ████  ████    ████
██████        ████████████  ██████        ████████████  ██████████    ████    ████
████████      ████    ████  ████████      ████    ████  ████          ████    ████
████  ████    ████    ████  ████  ████    ████    ████  ████          ████    ████
████    ████  ████    ████  ████    ████  ████    ████  ████            ████████
    """
    
    BUILD = "v2 Groq edition"
    MODEL = ", ".join(f"[cyan]{k}[/cyan]: {v}" for k, v in DEFAULT_MODEL.items())
    
    console.print(f"\n[bold green]{LOGO}[/bold green]\n")


    info = f"[bold]билд:[/bold] {BUILD}\n[bold]модели:[/bold] {MODEL}"
    commands = (
        "[bold]Available commands:[/bold]\n"
        "  [bold cyan]/help[/bold cyan]                 [dim]— показать справку[/dim]\n"
        "  [bold cyan]/new[/bold cyan]                  [dim]— создать новый чат[/dim]\n"
        "  [bold cyan]/chats[/bold cyan]                [dim]— список чатов[/dim]\n"
        "  [bold cyan]/chat <n>[/bold cyan]             [dim]— переключиться на чат[/dim]\n"
        "  [bold cyan]/del <n>[/bold cyan]              [dim]— удалить чат[/dim]\n"
        "  [bold cyan]/exit[/bold cyan] or [bold cyan]Ctrl + C[/bold cyan]     [dim]— выход[/dim]"
    )

    content = Group(info, Rule(style="dim green"), commands)
    console.print(Panel(content, border_style="green", expand=False))

