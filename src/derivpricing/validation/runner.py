"""Composable validation registry and machine-readable report runner."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from .schema import ValidationResult

ValidationFunction = Callable[[], Iterable[ValidationResult] | ValidationResult]


class ValidationRunner:
    def __init__(self) -> None:
        self._validators: dict[str, ValidationFunction] = {}

    def register(self, name: str, function: ValidationFunction) -> None:
        key = str(name).strip()
        if not key:
            raise ValueError("validator name is required")
        if key in self._validators:
            raise ValueError(f"Validator {key!r} is already registered")
        self._validators[key] = function

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._validators)

    def run(self, selected: Iterable[str] | None = None) -> list[ValidationResult]:
        names = tuple(selected) if selected is not None else self.names
        unknown = set(names).difference(self._validators)
        if unknown:
            raise KeyError(f"Unknown validators: {sorted(unknown)}")
        rows: list[ValidationResult] = []
        for name in names:
            result = self._validators[name]()
            values = (result,) if isinstance(result, ValidationResult) else result
            for item in values:
                if not isinstance(item, ValidationResult):
                    raise TypeError(
                        f"Validator {name!r} returned {type(item).__name__}, "
                        "expected ValidationResult"
                    )
                rows.append(item)
        return rows


default_runner = ValidationRunner()
