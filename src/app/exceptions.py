class DomainError(Exception):
    """Base class for errors raised by the domain/repository layer."""


class PatternNotFoundError(DomainError):
    def __init__(self, pattern_id: str):
        self.pattern_id = pattern_id
        super().__init__(f"Pattern '{pattern_id}' not found")
