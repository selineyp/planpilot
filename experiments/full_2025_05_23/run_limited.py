#! /usr/bin/env python3
"""Run a command under a memory limit and report its peak memory.

    run_limited.py --memory-mb 3584 [--cgroup-root DIR] -- CMD [ARGS...]

With --cgroup-root (a cgroup v2 directory this user may write to, with the
memory controller enabled for its children), the command runs in its own child
cgroup. That cgroup caps the memory of the whole process tree (planpilot,
plasp and fasb together, including Apptainer) at --memory-mb with swap
disabled, and its memory.peak is reported. The calling process must already
sit in a cgroup below DIR, otherwise the kernel refuses the move.

Without --cgroup-root nothing is limited and the peak is the largest resident
set size of any single child process (getrusage), which is enough for local
test runs.

Prints, after the command's own output:
    Peak memory: <MB> MB
    Out of memory: yes|no
and exits with the command's exit code.
"""

import argparse
import os
import resource
import subprocess
import sys
import uuid


def planpilot_command(image, args, address_space_mb):
    """Command that runs PlanPilot from IMAGE (like `singularity run IMAGE
    ARGS`) with every process inside the container (planpilot, the
    translator, plasp, fasb) limited to address_space_mb of virtual memory
    (RLIMIT_AS), as lab's memory_limit did in the paper. The limit is set
    inside the container because Apptainer itself does not start under it.
    /.singularity.d/runscript is the image's %runscript."""
    script = f'ulimit -v {address_space_mb * 1024} && exec /.singularity.d/runscript "$@"'
    return ["singularity", "exec", image, "bash", "-c", script, "planpilot"] + list(args)


def _write(path, value):
    with open(path, "w") as f:
        f.write(value)


def _read(path):
    with open(path) as f:
        return f.read()


def _run_in_cgroup(cmd, memory_mb, root):
    group = os.path.join(root, f"run-{uuid.uuid4().hex}")
    os.mkdir(group)
    _write(os.path.join(group, "memory.max"), f"{memory_mb * 1024 * 1024}")
    swap_max = os.path.join(group, "memory.swap.max")
    if os.path.exists(swap_max):
        _write(swap_max, "0")

    old_group = "/sys/fs/cgroup" + _read("/proc/self/cgroup").strip().split("::", 1)[1]
    # Move this process in; the command inherits the cgroup.
    _write(os.path.join(group, "cgroup.procs"), str(os.getpid()))
    try:
        returncode = subprocess.call(cmd)
    finally:
        # Leave the cgroup so it can be removed.
        _write(os.path.join(old_group, "cgroup.procs"), str(os.getpid()))

    peak_bytes = int(_read(os.path.join(group, "memory.peak")))
    events = dict(
        line.split() for line in _read(os.path.join(group, "memory.events")).splitlines()
    )
    oom = int(events.get("oom_kill", 0)) > 0
    try:
        os.rmdir(group)
    except OSError:
        pass
    return returncode, peak_bytes / (1024 * 1024), oom


def _run_plain(cmd):
    returncode = subprocess.call(cmd)
    maxrss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    # Linux reports KiB, macOS bytes.
    peak_mb = maxrss / 1024 if sys.platform.startswith("linux") else maxrss / (1024 * 1024)
    return returncode, peak_mb, False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--memory-mb", type=int, required=True)
    parser.add_argument("--cgroup-root")
    parser.add_argument("cmd", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not cmd:
        parser.error("no command given")

    if args.cgroup_root:
        returncode, peak_mb, oom = _run_in_cgroup(cmd, args.memory_mb, args.cgroup_root)
    else:
        returncode, peak_mb, oom = _run_plain(cmd)

    sys.stdout.flush()
    print(f"Peak memory: {peak_mb:.1f} MB")
    print(f"Out of memory: {'yes' if oom else 'no'}")
    sys.exit(returncode)


if __name__ == "__main__":
    main()
