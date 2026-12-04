"""
Unit and Integration Tests for NexaVault Shared Kernel and Transactional Outbox.
"""

import pytest
from dataclasses import dataclass
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.shared.domain.entity import Entity
from src.shared.domain.value_object import ValueObject
from src.shared.domain.aggregate import AggregateRoot
from src.shared.domain.events import DomainEvent
from src.shared.domain.exceptions import DomainException, EntityNotFoundException
from src.shared.infrastructure.persistence.outbox_repository import SQLAlchemyOutboxRepository
from app.db.base import Base
from app.models.outbox import OutboxEvent, IdempotentConsumerLog
from app.cli.bootstrap_admin import bootstrap_administrator
from app.models.user import User


# Test Value Object
@dataclass(frozen=True)
class Score(ValueObject):
    points: float
    max_points: float


# Test Domain Event
@dataclass(frozen=True)
class SampleCreatedEvent(DomainEvent):
    sample_name: str = "TestSample"


# Test Aggregate
class SampleAggregate(AggregateRoot):
    def __init__(self, id: str, name: str):
        super().__init__(id)
        self.name = name

    def update_name(self, new_name: str):
        self.name = new_name
        self.record_event(SampleCreatedEvent(sample_name=new_name))


# SQLite in-memory test DB setup
TEST_DB_URL = "sqlite:///:memory:"
test_engine = create_engine(TEST_DB_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture
def db_session():
    Base.metadata.create_all(bind=test_engine)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=test_engine)


def test_entity_equality():
    e1 = Entity(id=10)
    e2 = Entity(id=10)
    e3 = Entity(id=20)
    assert e1 == e2
    assert e1 != e3
    assert hash(e1) == hash(e2)


def test_value_object_equality():
    v1 = Score(points=85.0, max_points=100.0)
    v2 = Score(points=85.0, max_points=100.0)
    v3 = Score(points=90.0, max_points=100.0)
    assert v1 == v2
    assert v1 != v3


def test_aggregate_root_event_drain():
    agg = SampleAggregate(id="agg-1", name="Alpha")
    assert len(agg.domain_events) == 0

    agg.update_name("Beta")
    assert len(agg.domain_events) == 1

    drained = agg.collect_events()
    assert len(drained) == 1
    assert drained[0].sample_name == "Beta"
    assert len(agg.domain_events) == 0  # Cleared after collection


def test_domain_event_serialization():
    ev = SampleCreatedEvent(sample_name="Gamma")
    payload = ev.to_payload()
    assert payload["sample_name"] == "Gamma"
    assert "event_id" in payload
    assert "occurred_at" in payload
    assert ev.event_type == "SampleCreatedEvent"


def test_outbox_repository_save_and_fetch(db_session):
    repo = SQLAlchemyOutboxRepository(db_session)
    event = SampleCreatedEvent(sample_name="OutboxItem")

    repo.save(event=event, aggregate_type="Sample", aggregate_id="agg-42")
    db_session.commit()

    # Fetch pending
    pending = repo.fetch_pending_events(batch_size=10)
    assert len(pending) == 1
    assert pending[0].aggregate_id == "agg-42"
    assert pending[0].status == "PENDING"
    assert pending[0].payload["sample_name"] == "OutboxItem"

    # Mark processed
    repo.mark_processed(pending[0].id)
    db_session.commit()

    assert pending[0].status == "PROCESSED"
    assert pending[0].processed_at is not None


def test_outbox_repository_retry_and_dead_letter(db_session):
    repo = SQLAlchemyOutboxRepository(db_session)
    event = SampleCreatedEvent(sample_name="FaultyItem")

    repo.save(event=event, aggregate_type="Sample", aggregate_id="agg-err")
    db_session.commit()

    pending = repo.fetch_pending_events(batch_size=10)[0]

    # Fail 4 times (remains PENDING with backoff)
    for i in range(1, 5):
        repo.mark_failed(pending.id, error_message=f"Error {i}")
        db_session.commit()
        assert pending.status == "PENDING"
        assert pending.attempt_count == i
        assert pending.next_retry_at is not None

    # 5th failure moves to DEAD_LETTER
    repo.mark_failed(pending.id, error_message="Fatal error 5")
    db_session.commit()
    assert pending.status == "DEAD_LETTER"
    assert pending.attempt_count == 5
    assert pending.next_retry_at is None
