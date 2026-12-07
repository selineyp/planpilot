import os

from downward.reports import PlanningReport


TEX_HEADER = r"""
\documentclass{standalone}
\usepackage{pgfplots}

\begin{document}

\begin{tikzpicture}
\begin{axis}[
    xlabel={Time},
    ylabel={\#Solved Task},
    xmode=log,
    xmin=0.1,
    ymin=0,
    legend style={at={(2.0,0.5)}, anchor=east},
    grid=both,
]
"""

TEX_FOOTER = r"""
\end{axis}
\end{tikzpicture}

\end{document}
"""


class CactusPlot(PlanningReport):
    """Example plotting coverage over time:

    CactusPlot(attributes=["coverage", "planner_time"])

    """

    def __init__(self, attributes=None, max_time=1800, **kwargs):
        try:
            self.cumulative_attribute, self.time_attribute = attributes
        except ValueError:
            raise ValueError("CactusPlot needs exactly two attributes.") from None
        super().__init__(attributes=attributes, **kwargs)
        self.max_time = max_time

    def write(self):
        lines = [TEX_HEADER, ""]
        series = {}
        for algo in self.algorithms:
            runtimes = []
            for run in self.runs.values():
                if run["algorithm"] != algo:
                    continue
                if run.get(self.cumulative_attribute):
                    runtimes.append(int(run[self.time_attribute]))
            runtimes.sort()
            cumulative_value = len(runtimes)
            coords = []
            last_runtime = None
            for runtime in reversed(runtimes):
                if last_runtime is None or runtime < last_runtime:
                    x = runtime
                    y = cumulative_value
                    coords.append((x, y))
                cumulative_value -= 1
                last_runtime = runtime
            coords = list(reversed(coords))

            if len(coords) > 0:
                first_coord = coords[0]
                x, y = first_coord

                # Prepend cumulative value of first entry at x=1 (log scale)
                if x == 0:
                    coords.insert(0, (0.5, y))

            # Starting point for log scale
            coords.insert(0, (0.1, 0))

            cumulative_value = len(runtimes)
            coord = (self.max_time, cumulative_value)
            if coords[-1] != coord:
                coords.append(coord)

            series[algo] = coords
            lines.append("\\addplot coordinates {")
            lines.append(" ".join(f"({x}, {y})" for x, y in coords))
            lines.append("};")
            lines.append(f"\\addlegendentry{{{algo}}}")
            lines.append("")
        lines.append(TEX_FOOTER)
        tex = "\n".join(lines)
        print(tex)

        outfile = getattr(self, "outfile", None)
        if not outfile:
            return
        base, _ = os.path.splitext(outfile)
        os.makedirs(os.path.dirname(os.path.abspath(outfile)), exist_ok=True)
        with open(base + ".tex", "w") as f:
            f.write(tex)
        self._write_png(series, base + ".png")

    def _write_png(self, series, path):
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(9, 5))
        for algo, coords in series.items():
            xs, ys = zip(*coords)
            ax.step(xs, ys, where="post", label=algo)
        ax.set_xscale("log")
        ax.set_xlim(left=0.1)
        ax.set_ylim(bottom=0)
        ax.set_xlabel("Time")
        ax.set_ylabel("#Solved tasks")
        ax.grid(True, which="both", alpha=0.3)
        ax.legend(loc="center left", bbox_to_anchor=(1.02, 0.5), fontsize="small")
        fig.tight_layout()
        fig.savefig(path, dpi=150)
        plt.close(fig)
