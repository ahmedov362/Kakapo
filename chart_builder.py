"""Build small charts from numeric data supplied to the analytics tool."""

from uuid import uuid4

import storage
from terminal_text import one_line

CHART_TYPES = ("bar", "horizontal-bar", "line", "pie")


def build_chart(kind, title, labels, values, unit, *, out_dir, root):
    if kind not in CHART_TYPES:
        raise ValueError("Выбери тип диаграммы: " + ", ".join(CHART_TYPES))
    if not isinstance(title, str) or not isinstance(unit, str):
        raise ValueError("Название и единицы измерения должны быть строками.")
    if not isinstance(labels, list) or not isinstance(values, list):
        raise ValueError("Передай подписи и значения массивами.")
    limit = 8 if kind == "pie" else 24
    minimum = 2 if kind == "line" else 1
    if len(labels) != len(values) or not minimum <= len(labels) <= limit:
        raise ValueError(f"Этот вид диаграммы принимает от {minimum} до {limit} точек.")
    if not all(isinstance(label, str) and label.strip() for label in labels):
        raise ValueError("Для каждой точки нужна текстовая подпись.")
    if not all(
        type(value) in (float, int) and -1e15 <= value <= 1e15 for value in values
    ):
        raise ValueError("Значения должны быть конечными числами от −10¹⁵ до 10¹⁵.")
    if kind == "pie" and (min(values) < 0 or sum(values) <= 0):
        raise ValueError(
            "Для круговой диаграммы нужны неотрицательные части положительной суммы."
        )

    from matplotlib import rc_context
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    title = one_line(title, 100)
    unit = one_line(unit, 40)
    labels = [one_line(label, 35) for label in labels]
    positions = range(len(labels))
    height = max(4.5, len(labels) * 0.32 + 1.4) if kind == "horizontal-bar" else 5
    with rc_context({"text.parse_math": False, "text.usetex": False}):
        figure = Figure(figsize=(9, height), layout="constrained")
        FigureCanvasAgg(figure)
        axis = figure.subplots()
        axis.set_title(title)
        if kind == "pie":
            parts = [
                (label, value)
                for label, value in zip(labels, values, strict=True)
                if value > 0
            ]
            axis.pie(
                [value for _, value in parts],
                labels=[label for label, _ in parts],
                autopct="%.1f%%",
            )
        elif kind == "horizontal-bar":
            bars = axis.barh(positions, values, color="#2563eb")
            axis.set_yticks(positions, labels)
            axis.invert_yaxis()
            axis.set_xlabel(unit)
            axis.bar_label(bars, fmt="%g", padding=3)
            axis.margins(x=0.15)
        else:
            if kind == "line":
                axis.plot(positions, values, marker="o", color="#2563eb")
            else:
                axis.bar(positions, values, color="#2563eb")
            axis.set_xticks(positions, labels, rotation=40 if len(labels) > 5 else 0)
            axis.set_ylabel(unit)
            axis.grid(axis="y", alpha=0.2)

        path = out_dir / f"chart_{uuid4().hex}.png"
        with storage.private_writer(path, root=root, binary=True) as handle:
            figure.savefig(handle, format="png")
    return path
