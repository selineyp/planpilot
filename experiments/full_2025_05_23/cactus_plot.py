import os

from downward.reports import PlanningReport


MIN_TIME = 0.1

TEX_HEADER = r"""
\documentclass{standalone}
\usepackage{pgfplots}

\begin{document}

\begin{tikzpicture}
\begin{axis}[
    xlabel={Time in seconds},
    ylabel={\# Solved Reasoning Tasks},
    xmode=log,
    xmin=0.1,
    ymin=0,
    legend columns=2,
    legend style={at={(0.5,-0.2)}, anchor=north, font=\small},
    grid=both,
]
"""

TEX_FOOTER = r"""
\end{axis}
\end{tikzpicture}

\end{document}
"""


class CactusPlot(PlanningReport):
    """Inverted cactus plot: number of solved tasks over time (cf. Figure 5
    of the PlanPilot paper).

    CactusPlot(attributes=["coverage", "total_time"])

    `lines` optionally fixes which algorithms are drawn, in which order and
    how: a list of (algorithm, legend label, color, dashed) tuples. Without
    it, every algorithm is drawn with its own name as label.
    """

    def __init__(self, attributes=None, max_time=1800, lines=None, **kwargs):
        try:
            self.cumulative_attribute, self.time_attribute = attributes
        except ValueError:
            raise ValueError("CactusPlot needs exactly two attributes.") from None
        if lines and "filter_algorithm" not in kwargs:
            kwargs["filter_algorithm"] = [line[0] for line in lines]
        super().__init__(attributes=attributes, **kwargs)
        self.max_time = max_time
        self.lines = lines

    def _coords(self, algo):
        runtimes = sorted(
            max(float(run[self.time_attribute]), MIN_TIME)
            for run in self.runs.values()
            if run["algorithm"] == algo
            and run.get(self.cumulative_attribute)
            and run.get(self.time_attribute) is not None
        )
        # Step up by one at each solve time, starting from 0 solved.
        coords = [(MIN_TIME, 0)]
        for solved, runtime in enumerate(runtimes, start=1):
            coords.append((runtime, solved))
        coords.append((self.max_time, len(runtimes)))
        return coords

    def write(self):
        lines = self.lines or [(algo, algo, None, False) for algo in self.algorithms]

        tex = [TEX_HEADER]
        series = []
        for algo, label, color, dashed in lines:
            coords = self._coords(algo)
            series.append((label, color, dashed, coords))
            options = ["const plot", "thick", "no markers"]
            if color:
                options.append(f"color={{rgb,255:red,{int(color[1:3], 16)};"
                               f"green,{int(color[3:5], 16)};blue,{int(color[5:7], 16)}}}")
            if dashed:
                options.append("dashed")
            tex.append(f"\\addplot[{', '.join(options)}] coordinates {{")
            tex.append(" ".join(f"({x}, {y})" for x, y in coords))
            tex.append("};")
            tex_label = label.replace("%", r"\%")
            tex.append(f"\\addlegendentry{{{tex_label}}}")
            tex.append("")
        tex.append(TEX_FOOTER)
        tex = "\n".join(tex)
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
        from matplotlib.ticker import MaxNLocator

        fig, ax = plt.subplots(figsize=(6.5, 5))
        for label, color, dashed, coords in series:
            xs, ys = zip(*coords)
            ax.step(
                xs,
                ys,
                where="post",
                label=label,
                color=color,
                linestyle="--" if dashed else "-",
                linewidth=1.8,
            )
        ax.set_xscale("log")
        ax.set_xlim(MIN_TIME, self.max_time)
        ax.set_ylim(bottom=0)
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
        ax.set_xlabel("Time in seconds")
        ax.set_ylabel("# Solved Reasoning Tasks")
        ax.grid(True, which="major", alpha=0.3)
        ax.legend(
            loc="upper center",
            bbox_to_anchor=(0.5, -0.14),
            ncol=2,
            fontsize="small",
            frameon=False,
        )
        fig.tight_layout()
        fig.savefig(path, dpi=200, bbox_inches="tight")
        plt.close(fig)
