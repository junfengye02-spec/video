"""Conservative, text-only repairs of an unconfirmed initial episode plan."""

import hashlib
import json
from collections import Counter, defaultdict
from copy import deepcopy

from server.app.consistency import review_script
from server.app.lianjing import template_versions
from server.app.script_dialogue import analyze_script, speaker_identity
from server.app.storyboard_generator import _history_entry
from server.app.tasks.schemas import TaskItemSubmit, TaskSubmitRequest

MAX_REPAIRS = 2
RECEIPT = "storyboard_plan_task.json"


def fingerprint(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def plan_token(store, pid):
    return fingerprint(
        [
            store.read_artifact(pid, name)
            for name in (
                "episode_storyboard.json",
                "creative_workflow.json",
                "series_bible.json",
            )
        ]
    )


def blocking(issue):
    return issue["severity"] == "error" or issue["code"] in (
        "missing_dialogue",
        "unmapped_paragraph",
    )


def _targets(script, shots, issues):
    targets = defaultdict(dict)
    speech = analyze_script(script)
    texts = Counter(i for s in shots for i in s.get("source_paragraphs", []))
    by_id = {s["id"]: s for s in shots}
    corrections = {}
    for issue in issues:
        code, sid = issue["code"], issue["shot_id"]
        if not blocking(issue) or code == "missing_dialogue":
            continue
        shot = by_id.get(sid)
        if (
            not shot
            or shot.get("locked")
            or shot.get("output_path")
            or shot.get("output_url")
        ):
            return {}
        if code == "duration_out_of_range":
            targets[sid]["duration"] = True
        elif code == "dialogue_time":
            targets[sid]["timing"] = True
        elif code == "dialogue_mismatch":
            # Only a whole speaker-labelled paragraph with one potential recipient.
            indices = shot.get("source_paragraphs", [])
            lines = shot["dialogue"]
            if len(indices) != 1 or texts[indices[0]] != 1 or len(lines) != 1:
                return {}
            index = indices[0]
            phrases = speech.get(index, [])
            if len(phrases) != 1 or phrases[0].ambiguous or not phrases[0].speaker:
                return {}
            if speaker_identity(phrases[0].speaker) != speaker_identity(
                lines[0]["speaker"]
            ):
                return {}
            exact = phrases[0].text
            if any(c in exact for c in "：:“”「」【】（）()"):
                return {}
            targets[sid]["exact"] = exact
            corrections[sid] = exact
        else:
            return {}
    if any(i["code"] == "missing_dialogue" for i in issues):
        if not corrections:
            return {}
        corrected = deepcopy(shots)
        for shot in corrected:
            if shot["id"] in corrections:
                shot["dialogue"][0]["text"] = corrections[shot["id"]]
        if any(
            i["code"] == "missing_dialogue" for i in review_script(script, corrected)
        ):
            return {}
    return dict(targets)


def submission(store, row, board, workflow, text_model):
    from server.app.tasks.storyboard_plans import STORYBOARD_PLAN_TASK_TYPE

    pid = row.project_id
    receipt = store.read_artifact(pid, RECEIPT) or {}
    attempt = receipt.get("repair_attempts", 0) + 1
    if (
        attempt > MAX_REPAIRS
        or receipt.get("repair_stopped")
        or workflow.get("phase") != "plan_review"
        or workflow.get("revision_session")
        or any(s["status"] != "pending" for s in workflow["plan_sections"].values())
        or receipt.get("plan_token") != plan_token(store, pid)
    ):
        return None
    script = row.script.strip()
    if store.read_artifact(pid, "series_bible.json").get("project_brief") != script:
        return None
    shots = board["shots"]
    issues = review_script(script, shots)
    targets = _targets(script, shots, issues)
    if not targets or len(targets) > 60:
        return None
    context = {
        "问题": issues,
        "允许调整": targets,
        "镜头": [
            {
                key: s.get(key)
                for key in (
                    "id",
                    "prompt",
                    "source_paragraphs",
                    "dialogue",
                    "recommended_duration_seconds",
                    "duration_range_seconds",
                )
            }
            for s in shots
            if s["id"] in targets
        ],
    }
    prompt = (
        "只返回所列问题镜头，保留原镜号。duration 只调整 recommended_duration_seconds 到原范围内，"
        "timing 只调整 dialogue 中起止时间，exact 仅将该句 text 还原为指定原文。"
        "禁止增删对白、改变人物或画面。\n" + json.dumps(context, ensure_ascii=False)
    )
    payload = {
        "repair": {
            "plan_token": receipt["plan_token"],
            "attempt": attempt,
            "targets": targets,
        },
        "template_versions": template_versions(18, 10),
        "prompt": prompt,
        "shot_count": len(targets),
        "text_model": text_model,
        "project_type": "single_video",
    }
    key = fingerprint([pid, payload])
    payload["request_fingerprint"] = key
    return TaskSubmitRequest(
        task_type=STORYBOARD_PLAN_TASK_TYPE,
        project_version=1,
        idempotency_key=f"script-repair:{pid}:{attempt}",
        snapshot={"purpose": "script_repair", "request_fingerprint": key},
        items=[
            TaskItemSubmit(
                idempotency_key=f"repair:{key}",
                input=payload,
                model=text_model,
                max_attempts=1,
                settlement_key=key[:32],
            )
        ],
    )


def _apply(shot, proposed, allowed):
    duration = proposed.get("recommended_duration_seconds")
    if allowed.get("duration") and duration:
        lo, hi = shot["duration_range_seconds"]
        if lo <= duration <= hi:
            shot["recommended_duration_seconds"] = duration
    lines = shot.get("dialogue", [])
    replacements = proposed.get("dialogue", [])
    if len(lines) != len(replacements):
        return
    for line, replacement in zip(lines, replacements, strict=True):
        if line["speaker"] != replacement["speaker"]:
            continue
        if replacement["text"] == allowed.get("exact"):
            line["text"] = allowed["exact"]
        if allowed.get("timing") and replacement["text"] == line["text"]:
            start, end = (
                replacement.get("start_seconds"),
                replacement.get("end_seconds"),
            )
            original_end = line.get("end_seconds")
            limit = shot.get("recommended_duration_seconds")
            if (
                original_end is not None
                and (
                    original_end <= (line.get("start_seconds") or 0)
                    or (limit and original_end > limit)
                )
                and start is not None
                and end is not None
                and start < end
                and (not limit or end <= limit)
            ):
                line.update(start_seconds=start, end_seconds=end)


def improve(script, board, generated, targets):
    shots = board["shots"]
    before = review_script(script, shots)
    if targets != _targets(script, shots, before):
        return None
    proposals = {s["id"]: s for s in generated["shots"]}
    if len(proposals) != len(generated["shots"]):
        return None
    updated = deepcopy(board)
    for shot in updated["shots"]:
        sid = shot["id"]
        if sid not in targets or sid not in proposals:
            continue
        original = deepcopy(shot)
        _apply(shot, proposals[sid], targets[sid])
        if original != shot:
            shot["version"] += 1
            shot["history"].append(
                {
                    **_history_entry(shot),
                    "version": shot["version"],
                    "source": "prompt_edit",
                }
            )
    after = review_script(script, updated["shots"])

    def counts(issues):
        return Counter((i["shot_id"], i["code"], i["message"]) for i in issues)

    if not counts(after) < counts(before):
        return None
    updated["review_issues"] = after
    updated["template_versions"].update(generated["template_versions"])
    return updated
