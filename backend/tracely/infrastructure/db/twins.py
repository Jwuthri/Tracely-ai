"""One isolated simulation profile per workspace agent."""

from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from tracely.infrastructure.db.base import Base


class Twin(Base):
    __tablename__ = "agent_twins"
    __table_args__ = (UniqueConstraint("project_id", "agent_id", name="uq_twin_agent"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column()
    data: Mapped[dict] = mapped_column(JSON)

    __mapper_args__ = {"version_id_col": revision}
