"""Models: this docstring must never be stored."""
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .util import Helper


class Base:
    def save(self):
        return self.validate()

    def validate(self):
        return True


class User(Base):
    class Meta:
        table = "users"

    @property
    def name(self):
        # a comment that must never be stored
        return os.path.basename("x")

    async def load(self):
        def inner():
            return self.save()
        return inner()
