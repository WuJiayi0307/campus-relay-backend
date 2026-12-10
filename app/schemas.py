from datetime import date
from typing import Annotated, Literal

from pydantic import (BaseModel, ConfigDict, Field, AwareDatetime,
                      model_validator, StringConstraints)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


NonBlank = Annotated[str, StringConstraints(min_length=1)]
StudentId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,20}$")]
PositiveId = Annotated[int, Field(strict=True, gt=0)]
RewardAmount = Annotated[int, Field(strict=True, gt=0, le=1_000_000)]


class ContactUpdate(Input):
    contact: Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[^\r\n]+$")]


class Register(ContactUpdate):
    student_id: StudentId
    name: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    password: Annotated[str, StringConstraints(min_length=8, max_length=128, strip_whitespace=False)]


class Login(Input):
    username: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=128, strip_whitespace=False)]
    role: Literal["student", "admin"] = "student"


class ItemInput(Input):
    item_id: PositiveId | None = None
    name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    category: Annotated[str, StringConstraints(min_length=1, max_length=32)]
    quantity: Annotated[int, Field(strict=True, gt=0, le=10000)] = 1
    description: Annotated[str, Field(max_length=4000)] | None = None
    precautions: Annotated[str, Field(max_length=2000)] | None = None
    location_detail: Annotated[str, Field(max_length=2000)] | None = None


class PickupWindow(Input):
    date: date
    start_minute: Annotated[int, Field(strict=True, ge=0, le=1410, multiple_of=30)]


class TaskCreate(Input):
    campus: Literal["zhongguancun", "tongzhou"] = "zhongguancun"
    title: Annotated[str, StringConstraints(min_length=1, max_length=150)]
    description: Annotated[str, Field(max_length=4000)] | None = None
    reward: RewardAmount
    pickup_location_id: PositiveId
    pickup_detail: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    delivery_location_id: PositiveId
    delivery_detail: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    available_from: AwareDatetime | None = None
    deadline: AwareDatetime
    package_name: Annotated[str, Field(max_length=100)] | None = None
    package_description: Annotated[str, Field(max_length=4000)] | None = None
    items: Annotated[list[ItemInput], Field(min_length=1, max_length=50)]
    pickup_windows: Annotated[list[PickupWindow], Field(max_length=96)] = Field(default_factory=list)

    @model_validator(mode="after")
    def dates_in_order(self):
        if self.available_from is not None and self.available_from >= self.deadline:
            raise ValueError("最早领取时间必须早于截止时间")
        return self


class Reason(Input):
    reason: Annotated[str, StringConstraints(min_length=1, max_length=2000)]


class ContactDecision(Input):
    decision: Literal["APPROVE", "REJECT"]


class RewardChange(Input):
    reward: RewardAmount


class ReviewCreate(Input):
    rating: Literal["GOOD", "NEUTRAL", "BAD"]
    content: Annotated[str, Field(max_length=4000)] | None = None


class AppealCreate(Input):
    task_id: PositiveId
    reason: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    evidence: Annotated[str, Field(max_length=4000)] | None = None


class AppealDecision(Input):
    decision: Literal["APPROVE", "REJECT"]
    resolution: Annotated[str, StringConstraints(min_length=1, max_length=2000)]


class CreditAdjustment(Input):
    student_id: StudentId
    delta: Annotated[int, Field(strict=True, ge=-2147483647, le=2147483647)]
    reason: Annotated[str, StringConstraints(min_length=1, max_length=500)]


class SystemMessageCreate(Input):
    title: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    body: Annotated[str, StringConstraints(min_length=1, max_length=500)]
