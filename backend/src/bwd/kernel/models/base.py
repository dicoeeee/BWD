from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, Text
from sqlalchemy.dialects.postgresql import ARRAY, DOUBLE_PRECISION
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    type_annotation_map = {
        str: Text(),
        datetime: DateTime(timezone=True),
        float: DOUBLE_PRECISION(),
        list[str]: ARRAY(Text()),
    }


def allowed(column: str, enum: type[StrEnum], *, nullable: bool = False) -> CheckConstraint:
    """Emit the contract's TEXT check from the serialized enum, without a PG enum type."""
    values = ", ".join(f"'{item.value}'" for item in enum)
    prefix = f"{column} IS NULL OR " if nullable else ""
    return CheckConstraint(f"{prefix}{column} IN ({values})")
