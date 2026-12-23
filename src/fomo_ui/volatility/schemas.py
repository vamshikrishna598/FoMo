"""Input contracts for the volatility diagnostics backend."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

VolatilityModelName = Literal["svi", "heston", "dupire", "local_vol"]


class VolatilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    model: VolatilityModelName


class VolatilityGridRequest(VolatilityRequest):
    days: list[float] | None = Field(default=None, min_length=1)
    strikes: list[float] | None = Field(default=None, min_length=1)
    log_moneyness: list[float] | None = Field(default=None, min_length=1)
    points_per_smile: int = Field(default=41, ge=3, le=501)

    @model_validator(mode="after")
    def validate_axes(self):
        if self.strikes is not None and self.log_moneyness is not None:
            raise ValueError("Specify either strikes or log_moneyness, not both.")
        if self.strikes is not None and any(value <= 0 for value in self.strikes):
            raise ValueError("strikes must be positive.")
        if self.days is not None and any(value <= 0 for value in self.days):
            raise ValueError("days must be positive.")
        return self


class CalibrationSummaryRequest(VolatilityGridRequest):
    model: VolatilityModelName = "svi"
    include_grid: bool = True
    enforce_feller: bool = False
    max_spread: float = Field(default=0.50, gt=0, le=1)
    min_days: int = Field(default=7, gt=0)


class HestonParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    v0: float = Field(gt=0)
    kappa: float = Field(gt=0)
    theta: float = Field(gt=0)
    xi: float = Field(ge=0)
    rho: float = Field(ge=-1, le=1)


class SVIParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    days: float = Field(gt=0)
    a: float
    b: float = Field(ge=0)
    rho: float = Field(ge=-1, le=1)
    m: float
    sigma: float = Field(gt=0)


class ModelPlaygroundRequest(VolatilityGridRequest):
    parameters: HestonParameters | SVIParameters | list[SVIParameters] | dict[str, float]

    @model_validator(mode="after")
    def validate_parameters(self):
        if self.model == "heston" and not isinstance(
            self.parameters, (HestonParameters, dict)
        ):
            raise ValueError("Heston playground parameters must be a parameter mapping.")
        if self.model in {"svi", "dupire", "local_vol"} and isinstance(
            self.parameters, HestonParameters
        ):
            raise ValueError("SVI/Dupire playground parameters must describe SVI smiles.")
        return self


class HoldoutValidationRequest(VolatilityRequest):
    model: Literal["svi", "heston"] = "heston"
    holdout_days: list[int] = Field(min_length=1)
    enforce_feller: bool = False
    max_spread: float = Field(default=0.50, gt=0, le=1)
    min_days: int = Field(default=7, gt=0)

    @model_validator(mode="after")
    def validate_holdouts(self):
        if any(day <= 0 for day in self.holdout_days):
            raise ValueError("holdout_days must be positive.")
        if len(set(self.holdout_days)) != len(self.holdout_days):
            raise ValueError("holdout_days must be distinct.")
        return self


class VolatilityPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    days: float = Field(gt=0)
    strike: float = Field(gt=0)
    volatility: float | None = Field(default=None, gt=0)
    forward: float | None = Field(default=None, gt=0)
    log_moneyness: float | None = None
    error: str | None = None


class VolatilityTrace(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    name: str
    model: str
    days: float | None = None
    log_moneyness: float | None = None
    x: list[float]
    y: list[float | None]
    mode: Literal["lines", "markers"]
    metadata: dict[str, float | int | str | bool | None] = Field(default_factory=dict)
