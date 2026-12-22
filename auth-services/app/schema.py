from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6)
    name: str = Field(..., min_length=1)
    age: int = Field(..., ge=0, le=100)
    weight: float = Field(..., gt=0, description="Weight in kg")
    height: float = Field(..., gt=0, description="Height in cm")
    gender: Literal["Male", "Female"]


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(validation_alias="userid")
    email: EmailStr = Field(validation_alias="email_id")
    name: Optional[str] = None
    age: Optional[int] = None
    weight: Optional[float] = None
    height: Optional[float] = None
    gender: Optional[str] = None


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


if __name__ == "__main__":
    valid_user = UserCreate(
        email="gopi@example.com",
        password="securepassword",
        name="Gopi",
        age=31,
        weight=68.5,
        height=172.0,
        gender="Male",
    )
    print("Validated payload:", valid_user.model_dump())
