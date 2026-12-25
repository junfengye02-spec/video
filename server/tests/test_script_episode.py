import json

from fastapi.testclient import TestClient

from server.app.storyboard_generator import SYSTEM_PROMPT, prepare_storyboard_request
from server.tests.test_api import _wait_project_task, create_app


def test_script_instructions_are_opt_in():
    options = dict(title="归途", prompt="最后一班车", model="gpt-5.5")
    default = prepare_storyboard_request(**options)
    assert json.loads(default.content)["messages"][0]["content"] == SYSTEM_PROMPT
    episode = prepare_storyboard_request(**options, script_ratio="16:9")
    system = json.loads(episode.content)["messages"][0]["content"]
    for expected in ("【导演】", "【分镜】", "【资产】", "16:9"):
        assert expected in system


def test_script_draft_skips_chat_and_preserves_ratio(tmp_path):
    app = create_app(db_path=tmp_path / "workbench.db", projects_root=tmp_path / "projects")
    with TestClient(app) as client:
        options = {"title": "夜车", "script_aspect_ratio": "16:9"}
        assert client.post("/api/projects", json=options).status_code == 422
        script = "站台上，一名乘客挥手。"
        draft = client.post("/api/projects", json={**options, "prompt": script}).json()
        project_id = draft["project"]["id"]
        assert draft["creative_workflow"]["ready_to_confirm"]
        submitted = client.post(
            f"/api/projects/{project_id}/storyboard/plan/tasks",
            json={"prompt": script, "prompt_profile": "lianjing"},
        )
        assert submitted.status_code == 202, submitted.text
        task = _wait_project_task(client, project_id, submitted.json()["task_id"], {"complete"})
        assert task["items"][0]["input"]["script_ratio"] == "16:9"
        project = client.get(f"/api/projects/{project_id}").json()
        assert project["creative_workflow"]["phase"] == "plan_review"
        assert project["continuity_plan"]["generation_preferences"]["aspect_ratio"] == "16:9"
