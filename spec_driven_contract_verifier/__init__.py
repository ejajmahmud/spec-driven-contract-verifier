"""Spec-Driven Contract Verifier for Python AST vs JSON behavioral specs."""
from .core import (
    ClassContract,
    ContractViolation,
    ContractVerificationReport,
    FunctionContract,
    ParamContract,
    SpecContractVerifier,
)

__version__ = "0.1.0"
__all__ = [
    "ClassContract",
    "ContractViolation",
    "ContractVerificationReport",
    "FunctionContract",
    "ParamContract",
    "SpecContractVerifier",
]
