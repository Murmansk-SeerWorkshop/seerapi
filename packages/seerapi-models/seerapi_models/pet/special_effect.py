"""Published, build-time-resolved pet special-effect facts.

These tables are derived when the SeerAPI SQLite release is built. Runtime
consumers read the resulting facts and provenance instead of re-running text
matching against raw skill, soulmark, glossary, and status tables.
"""

from sqlalchemy import ForeignKeyConstraint
from sqlmodel import Field, SQLModel


class PetSpecialEffectORM(SQLModel, table=True):
    """One resolved special effect shown for one pet."""

    __tablename__ = 'pet_special_effect'  # type: ignore[reportAssignmentType]

    pet_id: int = Field(primary_key=True, foreign_key='pet.id')
    effect_key: str = Field(primary_key=True)
    glossary_id: int | None = Field(default=None, foreign_key='glossary_entry.id')
    status_id: int | None = Field(default=None)
    display_in_pet_info: bool = Field(default=True)
    name: str
    description: str | None = Field(default=None)
    sort_id: int | None = Field(default=None)
    sort_kind: str
    primary_rule: str
    updated_at: float


class PetSpecialEffectIconORM(SQLModel, table=True):
    """An independently verified image reference for an effect fact."""

    __tablename__ = 'pet_special_effect_icon'  # type: ignore[reportAssignmentType]
    __table_args__ = (
        ForeignKeyConstraint(
            ['pet_id', 'effect_key'],
            ['pet_special_effect.pet_id', 'pet_special_effect.effect_key'],
        ),
    )

    pet_id: int = Field(primary_key=True)
    effect_key: str = Field(primary_key=True)
    icon_kind: str = Field(primary_key=True)
    icon_asset_key: str = Field(primary_key=True)
    status_id: int | None = Field(default=None)
    variant_value: int | None = Field(default=None)


class PetSpecialEffectSourceORM(SQLModel, table=True):
    """A source record and resolution rule supporting a special-effect fact.

    For ``source_kind == 'glossary_link'``, ``source_id`` is the parent
    glossary ID and ``effect_key`` identifies the child fact for this pet.
    Multiple parents and direct evidence coexist as separate source rows;
    ``primary_rule`` on the fact does not determine whether it has parents.
    """

    __tablename__ = 'pet_special_effect_source'  # type: ignore[reportAssignmentType]

    pet_id: int = Field(primary_key=True, foreign_key='pet.id')
    effect_key: str = Field(primary_key=True)
    source_kind: str = Field(primary_key=True)
    source_id: int = Field(primary_key=True)
    resolution_rule: str = Field(primary_key=True)
    source_detail: str | None = Field(default=None)
    updated_at: float


class PetSpecialEffectIssueORM(SQLModel, table=True):
    """A candidate deliberately not resolved into a special-effect fact."""

    __tablename__ = 'pet_special_effect_issue'  # type: ignore[reportAssignmentType]

    pet_id: int = Field(primary_key=True, foreign_key='pet.id')
    effect_name: str = Field(primary_key=True)
    candidate_kind: str = Field(primary_key=True)
    candidate_id: int = Field(primary_key=True)
    reason: str = Field(primary_key=True)
    context: str | None = Field(default=None)
    updated_at: float


__all__ = [
    'PetSpecialEffectIconORM',
    'PetSpecialEffectIssueORM',
    'PetSpecialEffectORM',
    'PetSpecialEffectSourceORM',
]
