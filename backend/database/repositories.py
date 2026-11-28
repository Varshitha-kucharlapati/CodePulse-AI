from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database.models import TenantRecord


class OrganizationRepository[RecordType: TenantRecord]:
    """Tenant-scoped persistence for organization-owned models."""

    def __init__(self, session: Session, model: type[RecordType]):
        self.session = session
        self.model = model
        self.organization_id: UUID = session.info["organization_id"]

    def _query(self):
        return select(self.model).where(self.model.organization_id == self.organization_id)

    def get(self, record_id: UUID) -> RecordType | None:
        return self.session.scalar(self._query().where(self.model.id == record_id))

    def list(self, *, limit: int = 100, after: UUID | None = None) -> list[RecordType]:
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        query = self._query()
        if after is not None:
            query = query.where(self.model.id > after)
        return list(self.session.scalars(query.order_by(self.model.id).limit(limit)))

    def add(self, record: RecordType) -> RecordType:
        if not isinstance(record, self.model):
            raise TypeError("Record type does not match this repository")
        if record.organization_id not in (None, self.organization_id):
            raise ValueError("Record belongs to another organization")
        record.organization_id = self.organization_id
        self.session.add(record)
        self.session.flush()
        return record
