"""Request/response models for the email review API (routes.py)."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class HintsDTO(BaseModel):
    flight_numbers: list[str] = []
    airports: list[str] = []
    dates: list[str] = []
    times: list[str] = []
    booking_reference: str | None = None
    excerpt: list[str] = []


class CandidateDTO(BaseModel):
    id: str
    sender: str | None
    subject: str | None
    email_date: str | None
    hints: HintsDTO
    booking_reference: str | None
    ai_outcome: str | None = None
    ai_reservations: list[dict] | None = None
    ai_warnings: list[str] | None = None
    ai_updated_at: str | None = None
    manual_only: bool = False


class CandidateListDTO(BaseModel):
    items: list[CandidateDTO]
    # Legacy Ollama flight draft availability; retained for API compatibility.
    ai_available: bool
    structured_ai_available: bool = False
    parser_samples_available: bool = False
    ai_consent: bool = False
    ai_mode: str = "disabled"


class CountDTO(BaseModel):
    count: int


class LegDTO(BaseModel):
    flight_number: str = Field(max_length=10)
    departure_airport: str = Field(max_length=3)
    arrival_airport: str = Field(max_length=3)
    # Local time at each airport, "YYYY-MM-DDTHH:MM".
    departure_datetime: str = Field(max_length=25)
    arrival_datetime: str = Field(max_length=25)
    booking_reference: str = Field("", max_length=50)


class DraftLegDTO(LegDTO):
    # Fields left empty because the email does not support the model's guess:
    # {field: what the model guessed}.
    doubts: dict[str, str] = {}


class DraftDTO(BaseModel):
    legs: list[DraftLegDTO]


class ImportRequestDTO(BaseModel):
    legs: list[LegDTO] = Field(max_length=20)


class ImportResultDTO(BaseModel):
    flight_ids: list[str]
    trip_ids: list[str]


class IgnoredSenderDTO(BaseModel):
    domain: str
    created_at: str


class IgnoreResultDTO(BaseModel):
    dismissed: int


class StructuredReservationBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str
    booking_reference: str | None = Field(default=None, max_length=50)


class StructuredFlightDTO(StructuredReservationBase):
    type: Literal["flight"]
    flight_number: str = Field(max_length=10)
    departure_airport: str = Field(max_length=3)
    arrival_airport: str = Field(max_length=3)
    departure_time: str = Field(max_length=25)
    arrival_time: str = Field(max_length=25)
    seat: str | None = Field(default=None, max_length=20)
    cabin: str | None = Field(default=None, max_length=50)
    airline: str | None = Field(default=None, max_length=100)


class StructuredStayDTO(StructuredReservationBase):
    type: Literal["stay"]
    name: str = Field(max_length=200)
    check_in: str = Field(max_length=25)
    check_out: str = Field(max_length=25)
    address: str | None = Field(default=None, max_length=500)
    country_code: str | None = Field(default=None, max_length=2)


StructuredReservationDTO = Annotated[
    StructuredFlightDTO | StructuredStayDTO, Field(discriminator="type")
]


class StructuredReviewDTO(BaseModel):
    outcome: str
    reservations: list[dict] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    retryable: bool = False


class StructuredImportRequestDTO(BaseModel):
    reservations: list[StructuredReservationDTO] = Field(min_length=1, max_length=20)
    trip_id: str | None = Field(default=None, max_length=100)
    attach_parser_sample: bool = False


class StructuredImportResultDTO(BaseModel):
    flight_ids: list[str]
    stay_ids: list[str]
    trip_ids: list[str]
