"""Pydantic request models."""
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    emp_code: str
    password: str


class CategoryRequest(BaseModel):
    code: str
    name: str
    limits: dict


class EmployeeRequest(BaseModel):
    emp_code: str
    name: str
    grade: str
    role: str = "EMPLOYEE"
    manager_emp_code: str | None = None
    password: str = "password"


class FxRequest(BaseModel):
    currency: str
    rate_date: str
    inr_per_unit: str


class ClaimRequest(BaseModel):
    period: str


class ItemRequest(BaseModel):
    category: str
    expense_date: str
    currency: str
    amount: str
    description: str
    receipt_ref: str | None = None


class DisallowRequest(BaseModel):
    reason: str


class PayoutRequest(BaseModel):
    period: str
