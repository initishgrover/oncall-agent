"""Search over the team's notes, so the agent can use what people learned before.

    python agent/notes.py "orders hang and then fail"     # try a search
    python agent/notes.py approve                         # after you have read every note

The search is BM25, the method behind most classic search engines. A note scores high if
it contains the words of the question, and rare words count more than common ones.

Notes are a way in for attackers: whoever can add a file to this folder can talk to the
agent. So the agent only gets notes whose exact text a person approved. notes/approved.json
holds a fingerprint (SHA-256) of each approved note. Change one letter and it is left out.
"""

import hashlib
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

FOLDER = Path(__file__).resolve().parent.parent / "notes"
COMMON = set("a an and are as at be but by can do does for from has have if in is it its no not of on "
             "or our so that the their them then there they this to was we what when which who why with".split())


def words(text):
    """The words that matter, without endings such as -s and -ing, so 'orders' finds 'order'."""
    found = re.findall(r"[a-z0-9]+", text.lower())
    return [re.sub(r"(ing|ed|es|s)$", "", word) if len(word) > 4 else word
            for word in found if word not in COMMON]


def fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()


def load(folder=FOLDER, only_approved=True):
    """Return {name: text}."""
    notes = {path.stem: path.read_text() for path in sorted(Path(folder).glob("*.md"))}
    if not only_approved:
        return notes
    approved = json.loads((FOLDER / "approved.json").read_text())  # always the real list, never a copy
    return {name: text for name, text in notes.items() if approved.get(name) == fingerprint(text)}


def search(question, notes, limit=3):
    """Return the names of the best notes, best first."""
    # Words in the title count three times, because a title says what the note is about.
    counts = {name: Counter(words(text) + 2 * words(text.splitlines()[0])) for name, text in notes.items()}
    average = sum(sum(count.values()) for count in counts.values()) / max(1, len(counts))

    def score(name):
        count, total = counts[name], 0.0
        for word in set(words(question)):
            containing = sum(word in other for other in counts.values())
            rarity = math.log(1 + (len(counts) - containing + 0.5) / (containing + 0.5))
            # Repeating a word helps less and less, and long notes don't win just by being long.
            length = 0.25 + 0.75 * sum(count.values()) / average
            total += rarity * count[word] * 2.2 / (count[word] + 1.2 * length)
        return total

    scores = {name: score(name) for name in counts}
    best = sorted(scores, key=scores.get, reverse=True)[:limit]
    return [name for name in best if scores[name] > 0]


def approve():
    notes = load(only_approved=False)
    (FOLDER / "approved.json").write_text(
        json.dumps({name: fingerprint(text) for name, text in notes.items()}, indent=2) + "\n")
    print(f"approved {len(notes)} notes")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
    elif sys.argv[1] == "approve":
        approve()
    else:
        everything = load()
        for found in search(sys.argv[1], everything):
            print(f"--- {found}\n{everything[found]}")
