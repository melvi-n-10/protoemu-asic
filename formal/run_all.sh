#!/usr/bin/env bash
# Run every formal proof in this folder and print one line per task.
# Needs Yosys, SymbiYosys (sby), ABC (yosys-abc) and Z3. Used: Yosys 0.33, SymbiYosys at tag
# yosys-0.33, Z3 4.8.12.
set -u
cd "$(dirname "$0")"
fail=0
for job in fifo events core_pins host_pop; do
  out=$(sby -f "$job.sby" 2>&1)
  echo "$out" | grep -oE "\[[a-z_]+\] DONE \([A-Z]+, rc=[0-9]+\)"
  # rc=0 means the task met its expectation (pass, or the expected fail of a reachability task)
  if echo "$out" | grep -qE "DONE \([A-Z]+, rc=[1-9]"; then fail=1; fi
  if ! echo "$out" | grep -q "DONE"; then echo "$job: did not run"; fail=1; fi
done
if [ $fail -eq 0 ]; then echo "all formal checks pass"; else echo "SOME FORMAL CHECKS FAILED"; exit 1; fi
