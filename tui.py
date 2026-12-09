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
        "  [bold cyan]/exit[/bold cyan] or [bold cyan]Ctrl + C[/bold cyan]  [dim]— stop or exit[/dim]"
    )

    content = Group(info, Rule(style="dim green"), commands)
    console.print(Panel(content, border_style="green", expand=False))

