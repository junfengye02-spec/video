"""Site-wide defaults for new scripts. Reading the setting never calls a provider."""

from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints
from sqlalchemy import CheckConstraint, String
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from server.app.auth.dependencies import CurrentUser, require_csrf, require_user
from server.app.auth.models import AdminAuditLog
from server.app.db.base import Base, TimestampMixin
from server.app.db.session import get_db
from server.app.provider.dependencies import get_newapi_client
from server.app.provider.newapi import NewApiClient, NewApiError

router = APIRouter(prefix="/api/script-cleanup", tags=["script-cleanup"])
DEFAULT_CLEANUP_MODEL = "gpt-6.3-astra"


class ScriptCleanupSetting(TimestampMixin, Base):
    __tablename__ = "script_cleanup_settings"
    __table_args__ = (CheckConstraint("id = 1", name="ck_script_cleanup_singleton"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    enabled: Mapped[bool]
    model: Mapped[str] = mapped_column(String(200))


class CleanupSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    enabled: StrictBool
    model: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]


def get_cleanup_settings(db: Session) -> CleanupSettings:
    setting = db.get(ScriptCleanupSetting, 1)
    if setting is None:
        return CleanupSettings(enabled=True, model=DEFAULT_CLEANUP_MODEL)
    return CleanupSettings.model_validate(setting)


@router.get("/settings")
def read_cleanup_settings(
    _current: Annotated[CurrentUser, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CleanupSettings:
    return get_cleanup_settings(db)


@router.put("/settings")
def update_cleanup_settings(
    body: CleanupSettings,
    current: Annotated[CurrentUser, Depends(require_csrf)],
    db: Annotated[Session, Depends(get_db)],
    newapi: Annotated[NewApiClient, Depends(get_newapi_client)],
) -> CleanupSettings:
    if current.role != "admin":
        raise HTTPException(403, "Administrator access required")
    before = get_cleanup_settings(db)
    if before == body:
        return before
    # An administrator can always disable the current model during a gateway outage.
    if body.enabled or body.model != before.model:
        try:
            models = newapi.list_models("text")
        except NewApiError:
            raise HTTPException(503, "暂时无法读取文本模型目录。") from None
        if body.model not in models:
            raise HTTPException(422, "请选择目录中可用的文本模型。")
    db.merge(ScriptCleanupSetting(id=1, **body.model_dump()))
    db.add(
        AdminAuditLog(
            id=uuid4().hex,
            admin_user_id=current.id,
            action="script_cleanup.update",
            object_type="script_cleanup_settings",
            object_id="1",
            before_json=before.model_dump_json(),
            after_json=body.model_dump_json(),
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "设置已更新，请刷新后重试。") from None
    return body
