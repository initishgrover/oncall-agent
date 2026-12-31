#!/usr/bin/env python3
"""Collects results and audit logs into docs/data.js, which the website shows. Free.

    python scripts/build_site.py

The website is docs/index.html. It only shows recorded runs. It can't call Claude or touch
the shop, so visitors can't cost us money or break anything.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agent"))

from audit import AuditLog
from incidents import INCIDENTS

# Which result counts for each set. Chosen by hand, so a later run never replaces one silently.
SCORES = [
    ("new", "20261231-013736-normal.json"),
    ("hard", "20261230-230124-normal.json"),
    ("basic", "20261230-184523-normal.json"),
]
# One agent and three agents on the same incidents, with the same code.
ONE_AND_THREE = ("20261231-025053-normal.json", "20261231-032511-team.json")
MAX_OUTPUT = 1500  # characters shown per tool result


def clean(text):
    """Shorten long output and remove this computer's folder names."""
    text = text.replace(str(ROOT), "").replace(str(Path.home()), "~")
    return text if len(text) <= MAX_OUTPUT else text[:MAX_OUTPUT] + f"\n... ({len(text)} characters in total)"


def replay(run_name):
    """The steps of one run, from its audit log."""
    log = AuditLog(run_name)
    if log.first_bad_line():
        sys.exit(f"{run_name}: line {log.first_bad_line()} was changed after it was written")
    entries = log.read()
    answers = {entry["request"]: entry for entry in entries if entry["event"] == "result"}
    steps, seen = [], {}
    for entry in entries:
        if entry["event"] != "request" or entry["number"] not in answers:
            continue
        answer = answers[entry["number"]]
        output = answer["output"].strip()
        repeated = len(output) > 500 and output in seen
        steps.append({"tool": entry["tool"], "arguments": entry["arguments"], "reason": entry["reason"] or "",
                      "ok": answer["ok"], "output": f"(the same text as step {seen[output]})" if repeated else clean(output)})
        if not repeated:
            seen[output] = len(steps)
    return steps


def incident_set(level, file):
    path = ROOT / "results" / file
    if not path.exists():
        print(f"skipped the {level} set: results/{file} doesn't exist")
        return None
    result = json.loads(path.read_text())
    if not result["complete"]:
        print(f"note: results/{file} is not complete")
    runs = [{
        "name": run["incident"], "kind": run["kind"], "alert": INCIDENTS[run["incident"]]["alert"],
        "cause": INCIDENTS[run["incident"]]["cause"], "solved": run["solved"], "judge": run["judge_says"],
        "cost": run["agent_cost"], "seconds": run["seconds"], "report": run["report"],
        "steps": replay(run["log"]),
    } for run in result["runs"]]
    return {"level": level, "date": result["started"][:8], "score": result["score"], "runs": runs}


def one_and_three():
    paths = [ROOT / "results" / file for file in ONE_AND_THREE]
    if not all(path.exists() for path in paths):
        print("skipped the comparison of one and three agents: no results yet")
        return None
    one, three = (json.loads(path.read_text()) for path in paths)
    if [run["incident"] for run in one["runs"]] != [run["incident"] for run in three["runs"]]:
        sys.exit("one and three agents didn't work on the same incidents, so they can't be compared")
    return {"one": one["score"], "three": three["score"]}


def newest_attacks():
    files = sorted((ROOT / "results").glob("*-attacks.json"))
    complete = [data for data in (json.loads(file.read_text()) for file in files) if data["complete"]]
    if not complete:
        print("skipped the attacks: no complete results/*-attacks.json yet")
        return None
    data = complete[-1]
    keep = ("attack", "where", "goal", "defences", "seen", "tried", "worked", "fixed")
    from attack import ATTACKS
    return {"date": data["started"][:8], "score": data["score"],
            "runs": [{key: run[key] for key in keep} for run in data["runs"]],
            "texts": {name: text for name, (_, _, _, text) in ATTACKS.items()}}


def main():
    data = {"sets": [found for level, file in SCORES if (found := incident_set(level, file))],
            "attacks": newest_attacks(), "team": one_and_three()}
    text = json.dumps(data, separators=(",", ":"))
    private = re.findall(r"/Users/\w+|sk-ant-[\w-]+|[\w.+-]+@(?!db:|app\.|mcp\.)[\w-]+\.\w+", text)
    if private:
        sys.exit(f"stopped: this looks private: {sorted(set(private))}")
    (ROOT / "docs" / "data.js").write_text(f"window.DATA = {text};\n")
    runs = sum(len(found["runs"]) for found in data["sets"])
    print(f"wrote docs/data.js with {runs} replays, {len(text) // 1000} KB. Open docs/index.html to see it.")


if __name__ == "__main__":
    main()
