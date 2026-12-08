#! /usr/bin/env python3
"""Original vs. improved fasb inside PlanPilot.

Same tasks, constraints and limits as experiments.py (30 min, 3.5 GiB, as in
the paper), but every PlanPilot configuration runs twice: once with the
original fasb (planpilot-orig.sif) and once with the new one
(planpilot-new.sif). Both versions of a task are always in the same job, so
they share a machine when the work is split across jobs.

Environment variables (besides PLANPILOT_BENCHMARKS and PLANNER_IMAGES, which
project.py reads; PLANNER_IMAGES must contain both .sif files):

  PLANPILOT_JOB        "i/n": run only the i-th of n parts (0-based) of the
                       (plan fraction, task) pairs. The parts are balanced by
                       the paper's run times (data/experiments-eval), so all n
                       jobs take about as long. Default: everything.
  PLANPILOT_FRACTIONS  comma-separated plan fractions to run, e.g. "0.3"
                       (default: all).
  PLANPILOT_CGROUP     writable cgroup v2 directory; if set, each run gets its
                       own child cgroup with the memory limit (see
                       run_limited.py). Without it memory is only measured.
  PLANPILOT_PROCESSES  runs in parallel (default 3).
  PLANPILOT_MERGE_DIR  for the "merge" step: a directory whose subdirectories
                       are eval directories (one per job) to combine.

Steps: build, start, parse, fetch, merge, then the reports.
"""

import glob
import json
import os
import re
import sys

import optimal_plans
import run_limited
import plan_constraints
import project
import parser

from cactus_plot import CactusPlot
from comparison_scatter import ComparisonScatter

from downward.reports.absolute import AbsoluteReport
from downward import suites
from lab.fetcher import Fetcher


# As in the paper: lab's memory_limit capped the virtual memory (RLIMIT_AS)
# of each process at 3.5 GiB, and Slurm the whole run at the cluster's
# 3872 MB per core. Here RLIMIT_AS is set inside the container (see
# run_limited.planpilot_command) and the cgroup plays Slurm's part.
MEMORY_LIMIT = 3584  # MiB of virtual memory per process
MEMORY_TOTAL = 3872  # MiB of memory for the whole run
TIME_LIMIT = 30 * 60  # seconds, as in the paper
QUALITY = 1

BENCHMARK_DIR = project.PLANPILOT_BENCHMARKS_DIR
# As in the paper: the whole domain. Only its 31 tasks with a known optimal
# plan are run (see the loop below).
SUITE = ["beluga-exp-solvable"]

ALL_FRACTIONS = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
if os.environ.get("PLANPILOT_FRACTIONS"):
    FRACTIONS = [float(x) for x in os.environ["PLANPILOT_FRACTIONS"].split(",")]
    assert all(f in ALL_FRACTIONS for f in FRACTIONS), FRACTIONS
else:
    FRACTIONS = ALL_FRACTIONS

SCRIPTS = [
    ("count", "scripts/count-sols.fasb"),
    ("list-facets", "scripts/list-facets.fasb"),
    ("reason-facets", "scripts/facet-reason.fasb"),
]

# (name in algorithm names, lab resource name, image file)
FASB_VERSIONS = [
    ("orig", "planpilot_orig", "planpilot-orig.sif"),
    ("new", "planpilot_new", "planpilot-new.sif"),
]

JOB = os.environ.get("PLANPILOT_JOB")
PAPER_PROPERTIES = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "experiments-eval", "properties"
)

CGROUP_ROOT = os.environ.get("PLANPILOT_CGROUP")
RUN_LIMITED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_limited.py")

ENV = project.LocalEnvironment(processes=int(os.environ.get("PLANPILOT_PROCESSES", 3)))
exp = project.Experiment(environment=ENV)
exp.add_parser(parser.get_parser())

for _, resource, image in FASB_VERSIONS:
    exp.add_resource(
        resource, os.path.join(project.PLANNER_IMAGE_PATH, image), symlink=True
    )


def limited(cmd):
    wrapper = [sys.executable, RUN_LIMITED, "--memory-mb", str(MEMORY_TOTAL)]
    if CGROUP_ROOT:
        wrapper += ["--cgroup-root", CGROUP_ROOT]
    return wrapper + ["--"] + project.get_cmd_with_timeout(cmd, f"{TIME_LIMIT}s")


def cleaned(constraints):
    # Strip escaped and problematic characters so the report can show them.
    text = re.sub(r"[^. 0-9a-z]", "", constraints, re.IGNORECASE)
    return text.replace(":-", "").replace('"', "").split("\n")


def select_job(units, job):
    """The units of part i of n ("i/n"). Units are given to the part with the
    least expected time so far, most expensive first (expected time: the
    paper's, with unsolved runs counting as the time limit). Every job
    computes the same split, so the parts cover all units exactly once."""
    index, n = (int(x) for x in job.split("/"))
    assert 0 <= index < n, job
    with open(PAPER_PROPERTIES) as f:
        paper = {(p["algorithm"], p["problem"]): p for p in json.load(f).values()}

    def expected_seconds(unit):
        fraction, instance = unit[:2]
        seconds = 0
        for script_name, _ in SCRIPTS:
            props = paper.get((f"planpilot-{script_name}-{fraction}", instance.problem), {})
            seconds += min(props.get("total_time", TIME_LIMIT), TIME_LIMIT)
        return seconds

    loads = [0] * n
    selected = []
    for unit in sorted(units, key=lambda u: (-expected_seconds(u), u[1].problem, u[0])):
        part = loads.index(min(loads))
        loads[part] += expected_seconds(unit)
        if part == index:
            selected.append(unit)
    hours = loads[index] * len(FASB_VERSIONS) / ENV.processes / 3600
    print(f"Job {job}: {len(selected)} of {len(units)} (plan fraction, task) pairs, "
          f"about {hours:.1f} h with {ENV.processes} runs in parallel (paper's times)")
    return sorted(selected, key=lambda u: units.index(u))


# (plan fraction, instance, bound, constraints) for every run of a configuration.
units = []
for instance in suites.build_suite(BENCHMARK_DIR, SUITE):
    bound = optimal_plans.get_optimal_plan_cost(instance.domain, instance.problem)
    if bound is None:
        continue
    bound = int(bound * QUALITY)

    # Always draw constraints for all tasks and fractions, in this order: the
    # generator is seeded once, so this gives the same constraints as
    # experiments.py (and the paper) in every job.
    constraints = plan_constraints.get_occurs_constraints(
        instance.domain, instance.problem, ALL_FRACTIONS
    )
    for fraction, fraction_constraints in zip(ALL_FRACTIONS, constraints):
        if fraction in FRACTIONS:
            units.append((fraction, instance, bound, fraction_constraints))

if JOB:
    units = select_job(units, JOB)

for fraction, instance, bound, fraction_constraints in units:
    for script_name, script in SCRIPTS:
        for version, resource, _ in FASB_VERSIONS:
            algorithm = f"planpilot-{version}-{script_name}-{fraction}"
            options = ["--script", script, "--horizon", str(bound)]

            run = exp.add_run()
            run.add_resource("domain", instance.domain_file, symlink=True)
            run.add_resource("problem", instance.problem_file, symlink=True)
            run.set_property("domain", instance.domain)
            run.set_property("problem", instance.problem)
            run.set_property("algorithm", algorithm)
            run.set_property("fasb_version", version)
            run.set_property("plan_fraction", fraction)
            run.set_property("component_options", options[:])
            run.set_property("driver_options", [])
            run.set_property("id", [algorithm, instance.domain, instance.problem])
            run.set_property("bound", bound)
            run.set_property("constraints", cleaned(fraction_constraints))

            options += ["--add-constraints", fraction_constraints]
            cmd = run_limited.planpilot_command(
                f"{{{resource}}}",
                ["--domain", "{domain}", "--instance", "{problem}"] + options,
                MEMORY_LIMIT,
            )
            run.add_command("planner", limited(cmd), time_limit=TIME_LIMIT)
            run.add_command(
                "cleanup",
                [
                    sys.executable,
                    "-c",
                    "import os\n"
                    "for f in ('output.sas', 'instance.lp'):\n"
                    "    os.path.exists(f) and os.remove(f)",
                ],
            )


def merge_job_results():
    """Combine the eval directories of all jobs into this experiment's."""
    merge_dir = os.environ["PLANPILOT_MERGE_DIR"]
    sources = sorted(
        d for d in glob.glob(os.path.join(merge_dir, "*"))
        if os.path.isfile(os.path.join(d, "properties"))
    )
    if not sources:
        sys.exit(f"No eval directories with a properties file in {merge_dir}")
    for src in sources:
        Fetcher()(src, eval_dir=exp.eval_dir, merge=True)


exp.add_step("build", exp.build)
exp.add_step("start", exp.start_runs)
exp.add_step("parse", exp.parse)
exp.add_fetcher(name="fetch", merge=False)
exp.add_step("merge", merge_job_results)


ALGORITHMS = [
    f"planpilot-{version}-{script}-{fraction}"
    for fraction in ALL_FRACTIONS
    for script, _ in SCRIPTS
    for version, _, _ in FASB_VERSIONS
]

exp.add_report(
    AbsoluteReport(
        attributes=[
            "coverage",
            project.Attribute("total_time", function=project.statistics.mean),
            project.Attribute("memory", function=project.statistics.mean),
            project.Attribute("out_of_memory", absolute=True),
            project.Attribute("num_plans", min_wins=False, function=project.statistics.mean),
            project.Attribute(
                "num_facets", min_wins=False, function=project.statistics.median, absolute=True
            ),
            "run_dir",
        ],
        filter_algorithm=ALGORITHMS,
    ),
    name="full_report",
)

# Figure 5 style, facet computation only: color = configuration,
# solid = original fasb, dashed = new fasb. "70%" = 70% of the time steps
# free, i.e. plan fraction 0.3 fixed.
FIGURE_LINES = []
for script, mode in [("reason-facets", "reason facets"), ("list-facets", "enum facets")]:
    for fraction, free, color in [
        (0.0, "", "#1f77b4" if script == "reason-facets" else "#d62728"),
        (0.3, " 70%", "#17becf" if script == "reason-facets" else "#ff7f0e"),
    ]:
        for version, name, dashed in [("orig", "original fasb", False), ("new", "new fasb", True)]:
            FIGURE_LINES.append(
                (
                    f"planpilot-{version}-{script}-{fraction}",
                    f"PlanPilot{free} ({mode}), {name}",
                    color,
                    dashed,
                )
            )

exp.add_report(
    CactusPlot(attributes=["coverage", "total_time"], max_time=TIME_LIMIT, lines=FIGURE_LINES),
    name="cactus_time",
    outfile=os.path.join(exp.eval_dir, "cactus_time.tex"),
)
exp.add_report(
    CactusPlot(
        attributes=["coverage", "memory"],
        max_time=MEMORY_TOTAL,
        x_min=10,
        xlabel="Peak memory in MB",
        lines=FIGURE_LINES,
    ),
    name="cactus_memory",
    outfile=os.path.join(exp.eval_dir, "cactus_memory.tex"),
)
exp.add_report(
    ComparisonScatter("total_time", TIME_LIMIT, "Time in seconds", filter_algorithm=ALGORITHMS),
    name="scatter_time",
    outfile=os.path.join(exp.eval_dir, "scatter_time.png"),
)
exp.add_report(
    ComparisonScatter(
        "memory", MEMORY_TOTAL, "Peak memory in MB", x_min=10, filter_algorithm=ALGORITHMS
    ),
    name="scatter_memory",
    outfile=os.path.join(exp.eval_dir, "scatter_memory.png"),
)

exp.run_steps()
