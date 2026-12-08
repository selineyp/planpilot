#! /usr/bin/env python3
"""Quick check that PlanPilot works with every given image before the long
experiment.

Runs each fasb script (count plans, list facets, reason facets) from every
image on one small task, exactly as the experiments call it, and parses the
output with the experiments' parser. Fails if a run does not solve the task,
if a facet script finds no facets, or if the images disagree on what they
compute.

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
import run_limited
import plan_constraints
import parser as planpilot_parser

from downward import suites


# Chosen from the paper's results (data/experiments-eval/properties): at plan
# fraction 0.5 this task has 6 plans and 20 facets, and each script takes
# about 1.3 s. Higher fractions leave many tasks with a single plan and no
# facets, which would not test facet computation.
TASK = "beluga-exp-solvable:problem_3_s45_j3_r2_oc44_f3.pddl"
FRACTION = 0.5
TIMEOUT = 600  # seconds per run
MEMORY_LIMIT = 3584  # MiB of virtual memory per process, as in the experiments

SCRIPTS = {
    "count": "scripts/count-sols.fasb",
    "list-facets": "scripts/list-facets.fasb",
    "reason-facets": "scripts/facet-reason.fasb",
}
# The constraint generator is seeded once, so a task's constraints depend on
# the tasks drawn before it: draw them for the whole domain in suite order, as
# experiments.py does, to get the paper's constraints for TASK.
ALL_FRACTIONS = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]


def run_planpilot(image, script, instance, bound, constraints, run_dir):
    """Run PlanPilot as the experiments do and return (parsed props, log text)."""
    os.makedirs(run_dir, exist_ok=True)
    cmd = run_limited.planpilot_command(os.path.abspath(image), [
        "--domain", instance.domain_file,
        "--instance", instance.problem_file,
        "--script", script,
        "--horizon", str(bound),
        "--add-constraints", constraints,
    ], MEMORY_LIMIT)
    start = time.time()
    try:
        proc = subprocess.run(cmd, cwd=run_dir, capture_output=True, text=True, timeout=TIMEOUT)
        stdout, stderr, status = proc.stdout, proc.stderr, f"exit {proc.returncode}"
    except subprocess.TimeoutExpired as e:
        stdout, stderr, status = _text(e.stdout), _text(e.stderr), f"timeout after {TIMEOUT}s"
    status += f", {time.time() - start:.1f}s"
    with open(os.path.join(run_dir, "run.log"), "w") as f:
        f.write(stdout)
    with open(os.path.join(run_dir, "run.err"), "w") as f:
        f.write(stderr)

    props = {}
    try:
        planpilot_parser.add_coverage(stdout, props)
        planpilot_parser.add_fasb_num_plans(stdout, props)
        planpilot_parser.add_fasb_num_facets(stdout, props)
        planpilot_parser.add_out_of_memory(stdout, props)
        planpilot_parser.add_out_of_memory(stderr, props)
    except AssertionError:
        props["parse_error"] = True
    tails = "\n".join(stdout.splitlines()[-20:] + ["-- stderr --"] + stderr.splitlines()[-20:])
    return props, status, tails


def _text(output):
    return output.decode() if isinstance(output, bytes) else (output or "")


def comparable(props):
    """What two fasb versions must agree on, independent of output order and
    number formatting. Reason lines are "<significance> <count> <facet>"."""
    reasons = {}
    for line in props.get("facet_reason", []):
        try:
            sig, count, facet = line.split(maxsplit=2)
            reasons[facet] = (round(float(sig), 3), int(count))
        except ValueError:
            reasons[line] = "unparsable line"
    return {
        "num_plans": props.get("num_plans"),
        "num_facets": props.get("num_facets"),
        "facet_list": sorted(props.get("facet_list", [])),
        "facet_reason": reasons,
    }


def differences(name_a, a, name_b, b, show=3):
    diffs = []
    for key in a:
        if a[key] == b[key]:
            continue
        if isinstance(a[key], dict):
            facets = sorted(set(a[key]) | set(b[key]))
            examples = [f"{f}: {a[key].get(f)} vs {b[key].get(f)}"
                        for f in facets if a[key].get(f) != b[key].get(f)]
            diffs.append(f"{key} differs for {len(examples)} facets, e.g. {examples[:show]}")
        elif isinstance(a[key], list):
            diffs.append(f"{key} differs; only in {name_a}: {sorted(set(a[key]) - set(b[key]))[:show]}, "
                         f"only in {name_b}: {sorted(set(b[key]) - set(a[key]))[:show]}")
        else:
            diffs.append(f"{key}: {name_a}={a[key]} {name_b}={b[key]}")
    return diffs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--benchmarks", required=True)
    ap.add_argument("--image", action="append", required=True, metavar="NAME=PATH")
    ap.add_argument("--log-dir", default="smoke-test")
    args = ap.parse_args()

    images = [tuple(x.split("=", 1)) for x in args.image]
    domain = TASK.split(":")[0]
    for instance in suites.build_suite(os.path.abspath(args.benchmarks), [domain]):
        bound = optimal_plans.get_optimal_plan_cost(instance.domain, instance.problem)
        if bound is None:
            continue
        drawn = plan_constraints.get_occurs_constraints(
            instance.domain, instance.problem, ALL_FRACTIONS)
        if f"{instance.domain}:{instance.problem}" == TASK:
            constraints = dict(zip(ALL_FRACTIONS, drawn))[FRACTION]
            break
    print(f"Task {TASK}, horizon {bound}, plan fraction {FRACTION}")

    errors = []
    for script_name, script in SCRIPTS.items():
        results = {}
        for name, image in images:
            run_dir = os.path.abspath(os.path.join(args.log_dir, f"{name}-{script_name}"))
            props, status, tails = run_planpilot(image, script, instance, bound, constraints, run_dir)
            label = f"{name} / {script_name}"
            print(f"  {label}: {status}, solved={props.get('coverage')}, "
                  f"plans={props.get('num_plans')}, facets={props.get('num_facets')}")
            if props.get("parse_error") or props.get("coverage") != 1:
                why = ("out of memory" if props.get("out_of_memory")
                       else "output not as the parser expects" if props.get("parse_error")
                       else "not solved")
                errors.append(f"{label}: {why} ({status})")
                print(f"---- {label}: last lines ----\n{tails}")
            elif script_name != "count" and not props.get("num_facets"):
                errors.append(f"{label}: no facets, so facet computation is not tested")
            else:
                results[name] = comparable(props)

        # Compare every image with the first one that worked.
        if len(results) > 1:
            (ref_name, ref), *others = results.items()
            for name, other in others:
                errors += [f"{script_name}: {d}" for d in differences(ref_name, ref, name, other)]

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
