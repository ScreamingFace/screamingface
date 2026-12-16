"""COPIED third-party code: the ZebraLogic authors' grid-puzzle prompt, reply cleaning and JSON
reader.

Do not edit below this header. Copied from WildEval/ZeroEval at commit
8c1485edf12c6efb5f69135a562927c5ad484059, the harness the ZebraLogic paper scores with.
Apache-2.0 (``LICENSE`` beside this file is the authors' file, byte for byte). Sources, at the
pinned commit:

- ``ZEBRA_GRID``: https://github.com/WildEval/ZeroEval/blob/8c1485edf12c6efb5f69135a562927c5ad484059/src/templates/ZEBRA_GRID.py
- ``apply_lgp_grid_template`` (L32-L43): https://github.com/WildEval/ZeroEval/blob/8c1485edf12c6efb5f69135a562927c5ad484059/src/_TEMPLATES.py#L32-L43
- ``extract_last_complete_json`` (L111-L137): https://github.com/WildEval/ZeroEval/blob/8c1485edf12c6efb5f69135a562927c5ad484059/src/evaluation/eval_utils.py#L111-L137
- ``clear_output`` (L110-L122): https://github.com/WildEval/ZeroEval/blob/8c1485edf12c6efb5f69135a562927c5ad484059/src/unified_utils.py#L110-L122

The ONLY changes we made:

1. This header. The authors' files hold more than these pieces (other benchmarks' templates,
   a CLI, model-name tables); only what the Task calls is copied.
2. ``ZEBRA_GRID`` is written as joined string pieces instead of one triple-quoted string: two of
   its lines end in a space (``# Example Puzzle `` and ``# Puzzle to Solve ``), which the repo's
   ``trailing-whitespace`` hook would strip, changing what the Candidate reads.
   ``test_local_task_zebralogic.py`` demands the sha256 of the authors' constant.
3. Whitespace-only lines inside ``extract_last_complete_json`` are emptied, for the same hook; no
   other line of theirs ends in whitespace, so behaviour is unchanged. The same test strips
   trailing whitespace from each function here and demands the sha256 the authors' function
   gives under the same strip.

What is NOT copied, and why: the authors' marking loop lives inside ``eval_model`` in
``src/evaluation/zebra_grid_eval.py`` (L25-L298), a function that also reads files, keeps a
cache, handles best-of-N modes and formats a table, so it cannot be called per Case. Its
single-reply branch is restated in ``..zebralogic`` (``mark_reply``), and the test pins its
results to what the authors' loop returns.

``clear_output`` runs in the authors' harness when a reply is saved, before marking; here it
runs at the start of ``mark_reply``. Its ``model_name`` argument is unused upstream too.

INVARIANT: this file IS the prompt the Candidate reads and how its reply is read. Upstream
quirks stay: only the LAST complete top-level ``{...}`` in the reply is parsed, newlines are
deleted before parsing (so a newline inside a JSON string vanishes rather than failing), and a
reply whose last object does not parse is no answer even when an earlier one would.
"""

import json

ZEBRA_GRID = (
    "\n"
    "# Example Puzzle \n"
    "\n"
    "There are 3 houses, numbered 1 to 3 from left to right, as seen from across the street. "
    "Each house is occupied by a different person. Each house has a unique attribute for each "
    "of the following characteristics:\n"
    " - Each person has a unique name: `Peter`, `Eric`, `Arnold`.\n"
    " - Each person has a unique favorite drink: `tea`, `water`, `milk`\n"
    "\n"
    "## Clues for the Example Puzzle\n"
    "\n"
    "1. Peter is in the second house.\n"
    "2. Arnold is directly left of the one who only drinks water.\n"
    "3. The one who only drinks water is directly left of the person who likes milk.\n"
    "\n"
    "## Answer to the Example Puzzle\n"
    "\n"
    "{\n"
    '    "reasoning": "Given Clue 1, we know Peter is in House 2. According to Clue 2, Arnold is '
    "directly left of the one who only drinks water. The person in House 3 cannot be on the "
    "left of anyone, so Arnold must be in House 1. Thus, Peter drinks water, and Eric lives in "
    'House 3. Then, according to Clue 3, Eric drinks milk. Therefore, Arnold drinks tea.",\n'
    '    "solution": {\n'
    '        "House 1": {\n'
    '            "Name": "Arnold",\n'
    '            "Drink": "tea"\n'
    "        },\n"
    '        "House 2": {\n'
    '            "Name": "Peter",\n'
    '            "Drink": "water"\n'
    "        },\n"
    '        "House 3": {\n'
    '            "Name": "Eric",\n'
    '            "Drink": "milk"\n'
    "        }\n"
    "    }\n"
    "}\n"
    "\n"
    "# Puzzle to Solve \n"
    "\n"
    "{puzzle}\n"
    "\n"
    "\n"
    "# Instruction\n"
    "\n"
    "Now please solve the above puzzle. Present your reasoning and solution in the following "
    "json format:\n"
    "\n"
    "{json_template}\n"
    "\n"
)


def apply_lgp_grid_template(item):
    prompt_str = ZEBRA_GRID[:]
    prompt_str = prompt_str.replace("{puzzle}", item["puzzle"])
    num_houses = len(item["solution"]["rows"])
    columns = item["solution"]["header"]
    assert columns[0] == "House"
    json_template = {"reasoning": "___", "solution": {}}
    for i in range(num_houses):
        json_template["solution"][f'House {i+1}'] = {columns[j]: "___" for j in range(1, len(columns))}
    json_str = json.dumps(json_template, indent=4)
    prompt_str = prompt_str.replace("{json_template}", json_str)
    return prompt_str


def extract_last_complete_json(s):
    # Stack to keep track of opening and closing braces
    stack = []
    last_json_start = None
    last_json_str = None

    for i, char in enumerate(s):
        if char == '{':
            stack.append(i)
            if last_json_start is None:
                last_json_start = i
        elif char == '}':
            if stack:
                start = stack.pop()
                if not stack:
                    # Complete JSON object found
                    last_json_str = s[last_json_start:i+1]
                    last_json_start = None

    # Load the last JSON object
    if last_json_str:
        try:
            return json.loads(last_json_str.replace("\n", ""))
        except json.JSONDecodeError:
            pass

    return None


def clear_output(output, model_name):
    """
    You can customize the output clearing logic here based on the model_name.
    """
    if isinstance(output, list):
        output = output[0]
    assert isinstance(output, str), f"the type of output is {type(output)}"
    # print(f"the output is {output}")
    output = output.replace("<|endoftext|>", " ")
    output = output.replace("<pad>", " ")
    output = output.replace("<end_of_turn>", " ")
    output = output.strip()
    return output
