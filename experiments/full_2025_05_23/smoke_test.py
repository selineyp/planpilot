#! /usr/bin/env python3
"""Quick check that PlanPilot images work before the long experiment.

Runs PlanPilot from every given image on one small, constrained task with
each fasb script (count plans, enum facets, reason facets), exactly as the
experiments call it, and parses the output with the experiments' parser.
Fails if any run does not solve the task, if the task has no facets (then
the facet scripts are not really tested; pick a lower --fraction), or if the
images disagree on the number of plans, the list of facets, or the reason
values (facet count and significance after fixing each facet).

    smoke_test.py --benchmarks benchmarks \\
        --image orig=images/planpilot-orig.sif --image new=images/planpilot-new.sif

Logs of every run go to --log-dir (default smoke-test/).
"""

import argparse
import os
import subprocess
import sys
import time

import optimal_plans
import plan_constraints
import parser as planpilot_parser

from downward import suites


SCRIPTS = [
    ("count", "scripts/count-sols.fasb"),
    ("list-facets", "scripts/list-facets.fasb"),
    ("reason-facets", "scripts/facet-reason.fasb"),
]
ALL_FRACTIONS = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]


def parse(stdout):
    props = {}
    planpilot_parser.add_coverage(stdout, props)
    planpilot_parser.add_fasb_num_plans(stdout, props)
    planpilot_parser.add_fasb_num_facets(stdout, props)
    return props


def reason_values(lines):
    """Facet-reason lines "<significance> <facet count> <facet>" as
    {facet: (significance, count)}; unparsable lines are kept as-is."""
    values, other = {}, []
    for line in lines:
        parts = line.split(maxsplit=2)
        try:
            values[parts[2]] = (float(parts[0]), int(parts[1]))
        except (IndexError, ValueError):
            other.append(line)
    return values, other


def compare_reasons(ref_name, ref_lines, name, lines, show=5):
    ref, ref_other = reason_values(ref_lines)
    new, new_other = reason_values(lines)
    errors = []
    if ref_other or new_other:
        errors.append(
            f"reason-facets: lines not of the form '<significance> <count> <facet>': "
            f"{ref_name}: {ref_other[:show]}, {name}: {new_other[:show]}"
        )
    if set(ref) != set(new):
        errors.append(
            f"reason-facets: different facets; only in {ref_name}: "
            f"{sorted(set(ref) - set(new))[:show]}, only in {name}: "
            f"{sorted(set(new) - set(ref))[:show]}"
        )
    differing = [
        f"{facet}: {ref_name}={ref[facet]} {name}={new[facet]}"
        for facet in sorted(set(ref) & set(new))
        if ref[facet][1] != new[facet][1] or abs(ref[facet][0] - new[facet][0]) > 1e-3
    ]
    if differing:
        errors.append(
            f"reason-facets: (significance, count) differs for {len(differing)} of "
            f"{len(set(ref) & set(new))} facets, e.g. " + "; ".join(differing[:show])
        )
    return errors


def tail(text, lines=40):
    return "\n".join(text.splitlines()[-lines:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--benchmarks", required=True)
    ap.add_argument("--image", action="append", required=True, metavar="NAME=PATH")
    ap.add_argument("--task", default="beluga-exp-solvable:problem_32_s75_j3_r2_oc25_f3.pddl")
    # 0.7: 70% of the optimal plan's actions fixed. Leaves facets to compute
    # while staying fast; 0.9 leaves a single plan and no facets.
    ap.add_argument("--fraction", type=float, default=0.7)
    ap.add_argument("--timeout", type=int, default=600, help="seconds per run")
    ap.add_argument("--log-dir", default="smoke-test")
    args = ap.parse_args()

    images = [tuple(x.split("=", 1)) for x in args.image]
    (instance,) = suites.build_suite(os.path.abspath(args.benchmarks), [args.task])
    bound = optimal_plans.get_optimal_plan_cost(instance.domain, instance.problem)
    # Draw constraints for all fractions, as the experiments do.
    constraints = plan_constraints.get_occurs_constraints(
        instance.domain, instance.problem, ALL_FRACTIONS
    )[ALL_FRACTIONS.index(args.fraction)]
    print(f"Task {args.task}, horizon {bound}, plan fraction {args.fraction}")

    os.makedirs(args.log_dir, exist_ok=True)
    errors = []
    results = {}
    for script_name, script in SCRIPTS:
        for name, image in images:
            run_dir = os.path.abspath(os.path.join(args.log_dir, f"{name}-{script_name}"))
            os.makedirs(run_dir, exist_ok=True)
            cmd = [
                "singularity", "run", os.path.abspath(image),
                "--domain", instance.domain_file,
                "--instance", instance.problem_file,
                "--script", script,
                "--horizon", str(bound),
                "--add-constraints", constraints,
            ]
            start = time.time()
            try:
                proc = subprocess.run(
                    cmd, cwd=run_dir, capture_output=True, text=True, timeout=args.timeout
                )
                stdout, stderr, rc = proc.stdout, proc.stderr, proc.returncode
            except subprocess.TimeoutExpired as e:
                stdout = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
                stderr = e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or "")
                rc = f"timeout after {args.timeout}s"
            seconds = time.time() - start
            with open(os.path.join(run_dir, "run.log"), "w") as f:
                f.write(stdout)
            with open(os.path.join(run_dir, "run.err"), "w") as f:
                f.write(stderr)

            label = f"{name} / {script_name}"
            try:
                props = parse(stdout)
            except AssertionError:
                props = {"coverage": 0, "parse_error": True}
            results[(name, script_name)] = props
            summary = {k: props[k] for k in ("num_plans", "num_facets") if k in props}
            print(f"  {label}: exit {rc}, {seconds:.1f}s, solved={props['coverage']} {summary}")
            if props.get("coverage") != 1 or props.get("parse_error"):
                why = "output does not match what the parser expects" if props.get(
                    "parse_error") else "not solved"
                errors.append(f"{label}: {why} (exit {rc})")
                print(f"---- {label}: last lines of stdout ----\n{tail(stdout)}")
                print(f"---- {label}: last lines of stderr ----\n{tail(stderr)}")

    # The facet scripts must have had something to compute.
    for name, _ in images:
        for script_name in ("list-facets", "reason-facets"):
            props = results[(name, script_name)]
            if props.get("coverage") == 1 and not props.get("num_facets"):
                errors.append(
                    f"{name} / {script_name}: no facets at plan fraction {args.fraction}, "
                    "so facet computation is not tested; use a lower --fraction"
                )

    # The versions must agree on what they compute.
    reference = images[0][0]
    for script_name, _ in SCRIPTS:
        ref = results[(reference, script_name)]
        for name, _ in images[1:]:
            other = results[(name, script_name)]
            if ref.get("coverage") != 1 or other.get("coverage") != 1:
                continue
            for key in ("num_plans", "num_facets"):
                if ref.get(key) != other.get(key):
                    errors.append(
                        f"{script_name}: {key} differs: {reference}={ref.get(key)} "
                        f"{name}={other.get(key)}"
                    )
            if "facet_list" in ref and set(ref["facet_list"]) != set(other.get("facet_list", [])):
                only_ref = sorted(set(ref["facet_list"]) - set(other.get("facet_list", [])))
                only_other = sorted(set(other.get("facet_list", [])) - set(ref["facet_list"]))
                errors.append(
                    f"{script_name}: facet lists differ; only in {reference}: {only_ref[:5]}, "
                    f"only in {name}: {only_other[:5]}"
                )
            if "facet_reason" in ref:
                errors += compare_reasons(
                    reference, ref["facet_reason"], name, other.get("facet_reason", [])
                )

    if errors:
        print("\nSmoke test FAILED:")
        for e in errors:
            print(f"  - {e}")
            if os.environ.get("GITHUB_ACTIONS"):
                print(f"::error::{e}")
        sys.exit(1)
    print("\nSmoke test passed: all images solve the task and agree on plans and facets.")


if __name__ == "__main__":
    main()
