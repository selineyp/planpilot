import math
import os

from downward.reports import PlanningReport


class ComparisonScatter(PlanningReport):
    """Per-task scatter plot of one attribute, old vs new fasb.

    Every run of an algorithm starting with `old_prefix` is paired with the run
    of the same task whose algorithm has `new_prefix` instead. The old value
    goes on the x-axis, the new one on the y-axis (both log scale). Runs that
    did not solve the task are drawn on the dashed "failed" line at `limit`.
    Points are colored by the fasb script (count, enum facets, reason facets).

    Besides the PNG it writes a .txt summary: how many tasks each version
    solved and the geometric mean of new/old over tasks both solved.
    """

    SCRIPTS = [
        ("count", "count plans", "#2ca02c"),
        ("list-facets", "enum facets", "#d62728"),
        ("reason-facets", "reason facets", "#1f77b4"),
    ]

    def __init__(
        self,
        attribute,
        limit,
        label,
        old_prefix="planpilot-orig-",
        new_prefix="planpilot-new-",
        old_name="original fasb",
        new_name="new fasb",
        x_min=0.1,
        **kwargs,
    ):
        super().__init__(attributes=["coverage", attribute], **kwargs)
        self.attribute = attribute
        self.limit = limit
        self.label = label
        self.old_prefix = old_prefix
        self.new_prefix = new_prefix
        self.old_name = old_name
        self.new_name = new_name
        self.x_min = x_min

    def _value(self, run):
        if not run.get("coverage") or run.get(self.attribute) is None:
            return None
        return max(float(run[self.attribute]), self.x_min)

    def _pairs(self):
        by_key = {
            (run["algorithm"], run["domain"], run["problem"]): run
            for run in self.runs.values()
        }
        pairs = []
        for (algo, domain, problem), old_run in sorted(by_key.items()):
            if not algo.startswith(self.old_prefix):
                continue
            config = algo[len(self.old_prefix):]
            new_run = by_key.get((self.new_prefix + config, domain, problem))
            if new_run is None:
                continue
            pairs.append((config, self._value(old_run), self._value(new_run)))
        return pairs

    def write(self):
        pairs = self._pairs()
        summary = self._summary(pairs)
        print(summary)

        outfile = getattr(self, "outfile", None)
        if not outfile:
            return
        base, _ = os.path.splitext(outfile)
        os.makedirs(os.path.dirname(os.path.abspath(outfile)), exist_ok=True)
        with open(base + ".txt", "w") as f:
            f.write(summary + "\n")
        self._write_png(pairs, base + ".png")

    def _summary(self, pairs):
        lines = [f"{self.label}: {self.new_name} vs {self.old_name}"]
        for script, name, _ in self.SCRIPTS + [("", "all", None)]:
            selected = [p for p in pairs if script in p[0]]
            if not selected:
                continue
            old_solved = sum(1 for _, old, _ in selected if old is not None)
            new_solved = sum(1 for _, _, new in selected if new is not None)
            both = [(old, new) for _, old, new in selected if old and new]
            line = (
                f"  {name}: {len(selected)} tasks, solved {old_solved} "
                f"({self.old_name}) / {new_solved} ({self.new_name})"
            )
            if both:
                ratio = math.exp(sum(math.log(new / old) for old, new in both) / len(both))
                line += f", geometric mean new/old on {len(both)} common: {ratio:.2f}x"
            lines.append(line)
        return "\n".join(lines)

    def _write_png(self, pairs, path):
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        failed = self.limit * 1.6
        fig, ax = plt.subplots(figsize=(6, 6))
        for script, name, color in self.SCRIPTS:
            points = [
                (old if old is not None else failed, new if new is not None else failed)
                for config, old, new in pairs
                if config.startswith(script)
            ]
            if points:
                xs, ys = zip(*points)
                ax.scatter(xs, ys, s=22, alpha=0.75, color=color, label=name)

        hi = failed * 1.3
        ax.plot([self.x_min, hi], [self.x_min, hi], color="grey", linewidth=1)
        for line in (ax.axvline, ax.axhline):
            line(failed, color="grey", linestyle="--", linewidth=0.8)
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlim(self.x_min, hi)
        ax.set_ylim(self.x_min, hi)
        ax.set_xlabel(f"{self.label}, {self.old_name}")
        ax.set_ylabel(f"{self.label}, {self.new_name}")
        ax.text(failed, self.x_min * 1.1, " failed", color="grey", fontsize="small")
        ax.set_aspect("equal")
        ax.grid(True, which="major", alpha=0.3)
        ax.legend(loc="upper left", fontsize="small")
        ax.set_title("Below the diagonal: new fasb is lower", fontsize="small")
        fig.tight_layout()
        fig.savefig(path, dpi=200, bbox_inches="tight")
        plt.close(fig)
