"""CLI for Spec-Driven Contract Verifier."""
import argparse
import json
from typing import List, Optional
from .core import SpecContractVerifier

_DEMO_SOURCE = (
    '"""Sample pricing module."""\n\n\n'
    'def compute_discount(price: float, rate: float = 0.1) -> float:\n'
    '    """Compute discounted price."""\n'
    '    if price < 0:\n'
    '        raise ValueError("price must be non-negative")\n'
    '    return round(price * (1.0 - rate), 2)\n'
)

_DEMO_SPEC = {
    "require_module_docstring": True,
    "functions": [
        {
            "name": "compute_discount",
            "params": [
                {"name": "price", "annotation": "float"},
                {"name": "rate", "annotation": "float", "default_required": True},
            ],
            "return_annotation": "float",
            "require_docstring": True,
            "raises": ["ValueError"],
        }
    ],
}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Python AST against declarative JSON behavioral contract")
    parser.add_argument("--source", help="Path to Python source file")
    parser.add_argument("--contract", help="Path to JSON contract file")
    args = parser.parse_args(argv)

    verifier = SpecContractVerifier()
    if args.source and args.contract:
        report = verifier.verify_files(args.source, args.contract)
    elif args.source or args.contract:
        parser.error("Both --source and --contract must be provided together")
        return 2
    else:
        report = verifier.verify_source(_DEMO_SOURCE, _DEMO_SPEC)

    print(json.dumps(report.to_dict(), indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
