import pytest

from app.exceptions import PatternNotFoundError
from app.models.pattern import PatternCreate, PatternUpdate


def test_create_and_get_round_trip(repository):
    created = repository.create(PatternCreate(name="Widget", description="A small widget"))

    fetched = repository.get(created.id)

    assert fetched == created
    assert fetched.name == "Widget"


def test_get_missing_pattern_raises(repository):
    with pytest.raises(PatternNotFoundError):
        repository.get("does-not-exist")


def test_update_partial_fields(repository):
    created = repository.create(PatternCreate(name="Widget"))

    updated = repository.update(created.id, PatternUpdate(description="Now with a description"))

    assert updated.name == "Widget"
    assert updated.description == "Now with a description"
    assert updated.updated_at >= created.updated_at


def test_update_missing_pattern_raises(repository):
    with pytest.raises(PatternNotFoundError):
        repository.update("does-not-exist", PatternUpdate(name="X"))


def test_delete_removes_pattern(repository):
    created = repository.create(PatternCreate(name="Widget"))

    repository.delete(created.id)

    with pytest.raises(PatternNotFoundError):
        repository.get(created.id)


def test_delete_missing_pattern_raises(repository):
    with pytest.raises(PatternNotFoundError):
        repository.delete("does-not-exist")


def test_list_returns_created_patterns(repository):
    repository.create(PatternCreate(name="A"))
    repository.create(PatternCreate(name="B"))

    patterns, next_token = repository.list(limit=20)

    assert {pattern.name for pattern in patterns} == {"A", "B"}
    assert next_token is None


def test_list_paginates_with_small_limit(repository):
    for i in range(3):
        repository.create(PatternCreate(name=f"Pattern {i}"))

    first_page, token = repository.list(limit=1)
    assert len(first_page) == 1
    assert token is not None

    second_page, _ = repository.list(limit=10, next_token=token)
    assert len(second_page) == 2
