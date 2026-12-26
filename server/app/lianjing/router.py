"""Read published instructions. Only administrators can publish new revisions."""

import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.app.auth.dependencies import (
    CurrentUser,
    require_admin,
    require_csrf,
    require_user,
)
from server.app.auth.models import AdminAuditLog
from server.app.db.session import get_db
from server.app.lianjing import builtin, template
from server.app.lianjing.versions import TemplateRevision, using_templates

router = APIRouter(prefix="/api/episode-templates")


def _public(item):
    fields = ("id", "title", "version", "purpose", "inputs", "body", "delivery")
    return {key: item[key] for key in fields}


def _number(key: str):
    if key not in {f"{n:02}" for n in range(1, 23)}:
        raise HTTPException(404, "模板不存在")
    return int(key)


@router.get("")
def episode_templates(
    current: Annotated[CurrentUser, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
):
    with using_templates(db):
        return {
            "templates": [_public(template(n)) for n in range(1, 23)],
            "can_manage": current.role == "admin",
        }


@router.get("/{key}", dependencies=[Depends(require_admin)])
def versions(key: str, db: Annotated[Session, Depends(get_db)]):
    number = _number(key)
    rows = db.scalars(
        select(TemplateRevision)
        .where(TemplateRevision.number == number)
        .order_by(TemplateRevision.revision.desc())
    )
    base = builtin(number)
    return {
        "versions": [
            *(
                {"version": r.version, "body": r.body, "restored_from": r.restored_from}
                for r in rows
            ),
            *(
                [{"version": base["version"], "body": base["body"]}]
                if base["version"] != "1.0"
                else []
            ),
            {"version": "1.0", "body": builtin(number, original=True)["body"]},
        ]
    }


class PublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_version: str = Field(pattern=r"^1\.(?:[0-9]{1,9}|0\.1)$")
    body: str | None = Field(default=None, min_length=1, max_length=10000)
    restore_version: str | None = Field(
        default=None, pattern=r"^1\.(?:[0-9]{1,9}|0\.1)$"
    )

    @model_validator(mode="after")
    def single_operation(self):
        if (self.body is None) == (self.restore_version is None):
            raise ValueError("只能指定新正文或回退版本中的一项")
        return self


@router.post("/{key}", dependencies=[Depends(require_admin)])
def publish(
    key: str,
    payload: PublishRequest,
    current: Annotated[CurrentUser, Depends(require_csrf)],
    db: Annotated[Session, Depends(get_db)],
):
    number = _number(key)
    default = builtin(number)
    head = db.scalar(
        select(TemplateRevision)
        .where(TemplateRevision.number == number)
        .order_by(TemplateRevision.revision.desc())
        .limit(1)
    )
    conflict = "版本已变化，请刷新后核对最新正文。"
    if payload.expected_version != (head.version if head else default["version"]):
        raise HTTPException(409, conflict)
    body = payload.body
    if payload.restore_version:
        if payload.restore_version == "1.0":
            body = builtin(number, original=True)["body"]
        elif payload.restore_version == default["version"]:
            body = default["body"]
        elif payload.restore_version.count(".") != 1:
            raise HTTPException(404, "未找到历史版本")
        else:
            older = db.get(TemplateRevision, (number, int(payload.restore_version[2:])))
            if not older or older.version != payload.restore_version:
                raise HTTPException(404, "未找到历史版本")
            body = older.body
    if not body or "\x00" in body or "**交付**" in body:
        raise HTTPException(422, "仅允许修改提示词正文")
    if number == 1 and not body.startswith(default["body"]):
        raise HTTPException(422, "全局保护规则不可改写，只可追加创作指导。")
    if body == (head.body if head else default["body"]):
        raise HTTPException(409, "正文没有变化。")
    row = TemplateRevision(
        number=number,
        revision=head.revision + 1 if head else 1,
        body=body,
        author=current.id,
        restored_from=payload.restore_version,
    )
    db.add(row)
    db.add(
        AdminAuditLog(
            id=uuid.uuid4().hex,
            admin_user_id=current.id,
            action="template.restore" if row.restored_from else "template.publish",
            object_type="episode_template",
            object_id=key,
            before_json=json.dumps({"version": payload.expected_version}),
            after_json=json.dumps(
                {"version": row.version, "restored_from": row.restored_from}
            ),
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, conflict) from None
    return _public({**default, "version": row.version, "body": body})
