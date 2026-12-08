from lab.parser import Parser
import re


def add_coverage(content, props):
    props["coverage"] = 0

    if "Total time:" in content:
        assert "fasb" in content or "Number of plans:" in content
        if "fasb" not in content:
            props["coverage"] = 1
        elif "fasb return code: 0\n" in content:
            props["coverage"] = 1

    if "Planalyst time" in content:
        assert "fasb" not in content and "Number of plans:" in content
        props["coverage"] = 1


def add_fasb_num_plans(content, props):
    if "Executing fasb script scripts/count-sols.fasb" not in content:
        return

    if props["coverage"] != 1:
        return

    assert "Done!" in content

    match = re.search(r"#\!\n(\d+)\n", content)
    assert match
    props["num_plans"] = int(match.group(1))


def add_fasb_num_facets(content, props):
    if (
        "Executing fasb script scripts/facet-reason.fasb" not in content
        and "Executing fasb script scripts/list-facets.fasb" not in content
    ):
        return

    if props["coverage"] != 1:
        return

    assert "Done!" in content

    if "Executing fasb script scripts/list-facets.fasb" in content:
        match = re.search(r"#\?\n(\d+)\n", content)
        assert match
        props["num_facets"] = int(match.group(1))

        splitted_content = content.split("\n")
        for i, line in enumerate(splitted_content):
            if "::" in line and "?" in line and "#" not in line:
                facets_string = splitted_content[i + 1]
                props["facet_list"] = []
                if facets_string:
                    props["facet_list"] = facets_string.split(" ")
                    props["facet_list"] = [x for x in props["facet_list"] if x != ""]
                break

        assert "facet_list" in props
        assert props["num_facets"] == 2 * len(props["facet_list"])

    if "Executing fasb script scripts/facet-reason.fasb" in content:
        splitted_content = content.split("\n")
        facet_prompt_start = [
            x[0] for x in enumerate(splitted_content) if "#??" in x[1]
        ][0]
        props["facet_reason"] = []
        for line in splitted_content[facet_prompt_start + 1 :]:

            if "INFO :::" in line:
                break
            # The improved fasb prints its own timing after the facets.
            if line.startswith("time elapsed:"):
                continue
            props["facet_reason"].append(line)

        props["num_facets"] = len(props["facet_reason"])


# Allocation failures under the virtual memory limit (RLIMIT_AS): Rust
# (fasb), C++ (clingo, plasp) and Python (translator). PlanPilot prints
# fasb's stderr as "Error: ..." into run.log.
ALLOCATION_FAILED = re.compile(
    r"memory allocation of \d+ bytes failed|std::bad_alloc|MemoryError|Cannot allocate memory"
)


def add_out_of_memory(content, props):
    # 1 if the run hit a memory limit: the cgroup limit (reported by
    # run_limited.py as "Out of memory: yes") or the virtual memory limit
    # (an allocation failed). Called for run.log and run.err.
    match = re.search(r"Out of memory: (yes|no)", content)
    hit = bool(match and match.group(1) == "yes") or bool(ALLOCATION_FAILED.search(content))
    if match or hit:
        props["out_of_memory"] = int(hit or props.get("out_of_memory", 0))


class CustomParser(Parser):
    def __init__(self):
        Parser.__init__(self)


def get_parser():
    parser = CustomParser()
    parser.add_pattern("num_plans", r"Number of plans: (.+)", type=int)
    parser.add_pattern("total_time", r"Total time: (.+)s", type=float)
    parser.add_pattern("total_time", r"Planalyst time: (.+)s", type=float)
    # Printed by run_limited.py (fasb comparison experiment only).
    parser.add_pattern("memory", r"Peak memory: (.+) MB", type=float)
    parser.add_function(add_out_of_memory)
    parser.add_function(add_out_of_memory, file="run.err")
    parser.add_function(add_coverage)
    parser.add_function(add_fasb_num_plans)
    parser.add_function(add_fasb_num_facets)
    return parser
