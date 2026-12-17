"""Resolve action questions from session records, never from model prose."""
import re
from pathlib import Path

from app.services.tools import file_system_tools as fs


NO_RESULT = "I couldn't verify that action. No new approval was prepared. Please specify the action and target."
INVALID_CALL = "I received an incomplete tool request. Please try again."
ACTION = re.compile(
    r"\b(?:create|make|write|save|edit|update|replace|rename|move|delete|remove|launch|open|run|execute)\b"
    r".*\b(?:file|folder|directory|app|application|terminal|script|it|this|that|\w+\.\w+)\b"
    r"|^(?:please )?(?:create|launch|open|delete|move|rename|save|execute|run)\b"
    r"|\b(?:approval|do it)\b", re.I | re.S,
)
# Additional defence for unsolicited tool imitations in ordinary conversation.
CLAIM = re.compile(
    r"\b(?:created|deleted|moved|saved|launched|opened|executed|edited|updated|renamed|"
    r"overwritten|ran|wrote|written|succeeded|successfully|approved|approval required|"
    r"successful action|recorded result|tool_calls?|tool_result|(?:create|delete|edit|move|launch)_\w+)\b"
    r"|[\"']success[\"']\s*:|(?:^|\n)\s*(?:done|success|all set|completed)\b"
    r"|\b(?:file|folder|script|application|terminal|it)\b.{0,60}\b(?:ready|exists|running|complete|done)\b",
    re.I,
)


MOVE_SOURCE = re.compile(
    r"""\bmove\s+(?:the\s+)?(?:file\s+)?["']?([^"'\n]+?\.[\w-]+)["']?\s+(?:in(?:to)?|to)\b""", re.I,
)
FILE_COUNT = re.compile(
    r"\b(?:create|make|write|generate)\s+(two|three|four|[2-9])\s+(?:\w+\s+){0,3}(?:scripts|files)\b", re.I,
)


def batch_problem(prompt, requests=(), reason=None):
    """Do not offer a subset as approval for a compound file request."""
    moves = MOVE_SOURCE.findall(prompt)
    count = FILE_COUNT.search(prompt)
    if not moves or (not count and len(moves) < 2):
        return None
    words = {"two": 2, "three": 3, "four": 4}
    expected = int(words.get(count[1].lower(), count[1])) if count else 0
    names = [r["tool_name"] for r in requests]
    issues = []
    if expected and names.count("create_file") != expected:
        issues.append(f"Expected {expected} file proposals, received {names.count('create_file')}.")
    if names.count("move_file") != len(moves):
        issues.append(f"Expected {len(moves)} move proposals for {', '.join(moves)}, received {names.count('move_file')}.")
    if reason:
        issues.append(reason)
    if issues:
        return f"No approval prepared for this request: {prompt}\n" + " ".join(issues)


def search_reply(result):
    if not result.get("success"):
        return "I couldn't verify the workspace search."
    data = result["result"]
    if data["results"]:
        return "I found these workspace files. " + ", ".join(data["results"])
    answer = f"I found no match for {data['query']}."
    if data.get("suggestions"):
        answer += " Possible filename corrections: " + ", ".join(data["suggestions"])
    return answer


def checked_text(prompt, text):
    if problem := batch_problem(prompt):
        return problem
    if not isinstance(text, str) or not text.strip():
        return INVALID_CALL
    if re.search(r"\b(?:actual (?:output|result)|execution (?:output|result)|I (?:ran|executed))\b", text, re.I):
        return NO_RESULT
    if re.search(r"\b(?:we (?:previously )?(?:discussed|talked about)|I remember (?:it|that|our|the)|you mentioned earlier)\b", text, re.I):
        return "I can't verify that reference in this conversation."
    if CLAIM.search(text):
        return NO_RESULT
    if ACTION.search(prompt) and not re.match(r"^(?:how (?:do|can|would) I|how to|explain how)\b", prompt, re.I):
        if text.strip().endswith("?") and re.match(
            r"^(?:what|which|where|could you specify|can you provide)\b", text, re.I
        ):
            return text
        return NO_RESULT
    if re.search(r"\b(?:output|predict|simulate|would .*print)\b", prompt, re.I):
        return "Predicted output only. I haven't run the program.\n" + text
    return text


def can_release(prompt, text):
    """Allow neutral conversation to progress at sentence boundaries."""
    if re.search(r"\b(?:find|locate|search)\b", prompt, re.I):
        return False
    if not (re.search(r"[.!?]\s*$", text) or re.fullmatch(r"[\w-]+", text)):
        return False
    return not ACTION.search(prompt) and checked_text(prompt, text) == text


def capabilities(query, registry):
    tools = registry.list_tools()
    launcher = registry.get("launch_application")
    protected = [t["name"].replace("_", " ") for t in tools if t["requires_confirmation"]]
    reads = [t["name"].replace("_", " ") for t in tools if not t["requires_confirmation"]]
    general = re.search(r"\bcapabilities\b|what (?:else )?can you do\b|what tools", query)
    if general or re.search(r"(?:which|what).*(?:require|need).*approval", query):
        summary = f"Without approval I can {', '.join(reads) or 'use no tools'}. "
        summary += f"Actions requiring approval include {', '.join(protected) or 'none'}."
        if not general:
            return summary
        return summary + " I can't execute scripts or control application interfaces."
    if re.search(
        r"(?:what|which) (?:workspace|folder|directory).*(?:access|control|work|use)"
        r"|where can you create files|can you access .*computer|what is your workspace", query
    ):
        files = [name for name in reads + protected if re.search(r"file|folder|directory", name)]
        if not files:
            return "I have no workspace tools available."
        changes = [name for name in protected if name in files]
        return (f"My file access is limited to {fs.WORKSPACE.resolve()}. "
                f"Available operations include {', '.join(files)}."
                + (f" Approval is required for {', '.join(changes)}." if changes else ""))
    if re.search(
        r"(?:can you|what|which).*(?:applications\b|apps\b|(?:control|interact with|automate).*terminal)", query
    ) or re.search(r"can you (?:control|interact with|automate) (?:the |an )?(?:app|application)\b", query):
        if not launcher:
            return "I can't launch or control applications."
        apps = launcher.available_applications()
        permission = " with your approval" if launcher.requires_confirmation else ""
        available = f"I can launch {', '.join(apps)}{permission}." if apps else "No supported launcher targets were found."
        return available + " I can't type commands or control their interfaces."


def action_status(record, index):
    result = record.result or {}
    if record.tool_name == "batch" and result:
        result = result["result"][index]
        if result.get("skipped"):
            return "skipped"
        return "succeeded" if result.get("success") is True else "failed"
    if record.status == "executing" or (record.status == "succeeded" and result.get("success") is not True):
        return "unconfirmed"
    return record.status


def verify_path(action, executor):
    relative = action.arguments.get("destination") or action.arguments["path"]
    path = fs.resolve_workspace_path(relative)
    expected = action.action_details.get("destination") or action.action_details.get("path")
    if path != Path(expected):
        raise ValueError("Workspace changed")
    parent = path.parent.relative_to(fs.WORKSPACE.resolve())
    listing = executor.execute("list_directory", {"path": str(parent)})
    if not listing["success"]:
        raise ValueError("Listing unavailable")
    kind = "directory" if action.tool_name == "create_folder" else "file"
    present = any(Path(entry["name"]) == Path(path.name) and entry["type"] == kind
                  for entry in listing["result"]["entries"])
    return path, present


def matching_actions(records, query, run, pending_only):
    """Newest record per target. Never guess between different destinations."""
    candidates = {}
    for record in records:
        for i, action in enumerate(record.actions()):
            target = action.arguments.get("destination") or action.arguments.get("path") or action.arguments.get("app_name")
            if not target:
                continue
            if (run or re.search(r"\bfile\b", query)) and not action.tool_name.endswith("_file"):
                continue
            if "folder" in query and action.tool_name != "create_folder":
                continue
            if ("create" in query or "make" in query) and not action.tool_name.startswith("create_"):
                continue
            if pending_only and record.status != "pending":
                continue
            candidates.setdefault(Path(target), (record, i, action))
    named = {
        p: item for p, item in candidates.items()
        if re.search(r"(?<![\w.-])" + re.escape(p.name.casefold()) + r"(?![\w.-])", query)
    }
    if named:
        candidates = named
    elif re.search(r"\b[\w-]+\.\w+\b", query):
        candidates.clear()
    return candidates


def resolve_action(message, history, session, approvals):
    query = " ".join(message.casefold().replace("’", "'").split()).rstrip(".!?")
    executor = approvals.executor
    if answer := capabilities(query, executor.registry):
        return answer
    previous = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
    affirmative = query in {"yes", "yes please", "sure", "ok", "okay", "do it", "go ahead", "i approve", "approve"}
    if affirmative and re.search(r"\bor\b|which (?:one|would)", previous, re.I):
        return "Which option would you like? Please name it."
    if affirmative and previous.endswith("Would you like me to open Windows Terminal?"):
        try:
            return approvals.prepare(session, "launch_application", {"app_name": "terminal"})
        except (ValueError, OSError, RuntimeError):
            return "I couldn't prepare a Terminal launch."
    pending = bool(re.search(r"pending approvals|waiting .*approve|awaiting approval", query))
    run = bool(re.search(r"\b(?:run|execute)\b.*\b(?:it|file|script|python|code|program|py)\b", query))
    retry = bool(re.fullmatch(r"(?:please )?(?:try again|retry|do it|go ahead|create (?:it|that file|the file(?: we .+)?))", query))
    status = re.search(
        r"\b(?:did you|have you|where (?:is|did)|where's|what happened to|was (?:it|the file)|"
        r"(?:file|folder|it|\.py)\b.*(?:missing|isn't|not |doesn't|gone)|can't (?:find|see))\b", query)
    if status and not re.search(
        r"\b(?:it|that|file|folder|request|action|create|delete|launch|open|move|edit|save|script|terminal|missing|[\w-]+\.\w+)\b", query
    ):
        status = None
    if query in {"skip", "later"} and previous.startswith("Approval required."):
        if any(r.status == "pending" for r in approvals.records(session)):
            return "I'll leave the request pending until it expires."
        return "There are no pending approvals here."
    if affirmative and previous.endswith("Would you like to create it again?"):
        query, retry = "create that file", True
    if not (pending or run or retry or status or affirmative):
        return

    records = approvals.records(session)
    if affirmative and not retry and previous and not previous.startswith(
        ("Approval required.", "Awaiting approval.", "That request is still awaiting approval.")
    ):
        return
    if pending:
        prompts = [r.prompt() for r in records if r.status == "pending"]
        return "Awaiting approval. " + "\n".join(prompts) if prompts else "There are no pending approvals here."

    limitation = "I can't execute scripts directly. " if run else ""
    if run and re.search(r"\b(?:files|scripts|programs)\b", query):
        return limitation.strip()
    candidates = matching_actions(records, query, run, affirmative and not retry)
    if not candidates:
        if retry and "file" in query:
            return discussed_file(session, previous, approvals)
        if status and re.search(r"\b(?:file|folder|it|create|delete|open|launch|move|request)\b", query):
            return "I have no matching action record in this conversation. Which target should I check?"
        if run:
            return limitation + "I need a verified workspace script path to give you a command."
        if records and (retry or affirmative):
            return "I couldn't match that to an action in this conversation. Which target do you mean?"
        return
    if len(candidates) > 1 and len({r.approval_id for r, _, _ in candidates.values()}) == 1:
        group = next(iter(candidates.values()))[0]
        if group.status == "pending" and (retry or affirmative):
            return group
    if len(candidates) > 1:
        return "Which action do you mean? " + ", ".join(map(str, candidates))
    return describe_action(session, approvals, *next(iter(candidates.items())), retry or affirmative, run)


def describe_action(session, approvals, target, match, retry, run):
    executor = approvals.executor
    limitation = "I can't execute scripts directly. " if run else ""
    record, index, action = match
    state = action_status(record, index)
    if state == "pending":
        if retry:
            return record
        return limitation + f"That request is still awaiting approval. {record.prompt()}"
    label = action.tool_name.replace("_", " ")
    summary = limitation + f"The earlier request to {label} {target} {state}."
    if state in ("unconfirmed", "skipped", "rejected"):
        summary = limitation + f"The request to {label} {target} was {state}."
    if state == "unconfirmed":
        summary += " It may still be running. I won't repeat it."
    if state in ("expired", "rejected", "failed", "skipped"):
        summary += " Trying again requires fresh approval."
    if retry and state not in ("unconfirmed", "succeeded"):
        return renew(session, action, state, approvals)
    if action.tool_name == "launch_application":
        return summary
    try:
        path, present = verify_path(action, executor)
    except (ValueError, OSError, RuntimeError):
        return summary + " I couldn't verify the current location."
    if not present:
        summary += f" I checked the folder. {path} is missing."
        if action.tool_name == "create_file" and state == "succeeded":
            if retry:
                return renew(session, action, state, approvals)
            summary += " I still have the contents. Would you like to create it again?"
        return summary
    if run and state == "unconfirmed":
        return summary + f" I found a file at {path}. Please check its contents first."
    if run and path.suffix.lower() == ".py" and path.is_file():
        if re.search(r"[\u2018-\u201b]", str(path)):
            return limitation + f"Open the script at {path} in your editor."
        quoted = str(path).replace("'", "''")
        summary = limitation + f"\nRun this in PowerShell.\n```powershell\npython '{quoted}'\n```"
        launcher = executor.registry.get("launch_application")
        if launcher and "terminal" in launcher.available_applications():
            summary += "\nWould you like me to open Windows Terminal?"
    elif state == "succeeded" and not run and not retry and action.tool_name in ("create_file", "create_folder"):
        summary = f"I created {target.name}. I found it at {path}."
    else:
        summary += f" I found it at {path}."
    return summary


def discussed_file(session, previous, approvals):
    """A single named fenced example can seed a proposal, never an outcome."""
    blocks = re.findall(r"```[^\n]*\n(.*?)```", previous, re.S)
    description = re.sub(r"```.*?```", "", previous, flags=re.S)
    names = set(re.findall(r"(?<![\w.:/\\-])[\w/-]+\.[a-zA-Z]+", description))
    if len(names) > 1:
        return "Which file would you like to create?"
    if len(blocks) != 1 or len(names) != 1:
        return None
    arguments = {"path": names.pop(), "content": blocks[0]}
    try:
        return approvals.prepare(session, "create_file", arguments)
    except (ValueError, OSError, RuntimeError):
        return "I couldn't prepare that file. Please check the workspace path."


def renew(session, action, state, approvals):
    try:
        proposal = approvals.prepare(session, action.tool_name, action.arguments)
    except (ValueError, OSError, RuntimeError):
        proposal = None
    if not proposal:
        return f"The earlier request is {state}. I couldn't prepare it again. Please check the target."
    proposal.action_details["previous_status"] = state
    return proposal
