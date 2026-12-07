"""AST-based behavioral contract verifier against declarative JSON specs."""
import ast
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union


def _normalize_annotation(text: Optional[str]) -> Optional[str]:
    if text is None:
        return None
    cleaned = re.sub(r"\s+", "", text.strip())
    # Strip common typing. prefix so typing.Optional[int] matches Optional[int]
    cleaned = re.sub(r"\btyping\.", "", cleaned)
    return cleaned


def _unparse_node(node: Optional[ast.AST]) -> Optional[str]:
    if node is None:
        return None
    return ast.unparse(node)


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _call_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


def _raised_exception_name(node: ast.Raise) -> Optional[str]:
    if node.exc is None:
        return None
    if isinstance(node.exc, ast.Call):
        return _call_name(node.exc.func).split(".")[-1]
    if isinstance(node.exc, ast.Name):
        return node.exc.id
    if isinstance(node.exc, ast.Attribute):
        return node.exc.attr
    return None


@dataclass
class ParamContract:
    """Expected parameter signature in a function or method."""

    name: str
    annotation: Optional[str] = None
    default_required: Optional[bool] = None
    kind: Optional[str] = None  # posonly, arg, kwonly, vararg, kwarg

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ParamContract":
        return cls(
            name=str(data["name"]),
            annotation=data.get("annotation"),
            default_required=data.get("default_required"),
            kind=data.get("kind"),
        )


@dataclass
class FunctionContract:
    """Expected contract for a function or class method."""

    name: str
    async_required: Optional[bool] = None
    params: List[ParamContract] = field(default_factory=list)
    allow_extra_params: bool = False
    return_annotation: Optional[str] = None
    require_docstring: bool = False
    raises: List[str] = field(default_factory=list)
    forbidden_calls: List[str] = field(default_factory=list)
    min_statements: int = 0

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FunctionContract":
        return cls(
            name=str(data["name"]),
            async_required=data.get("async_required"),
            params=[ParamContract.from_dict(p) for p in data.get("params", [])],
            allow_extra_params=bool(data.get("allow_extra_params", False)),
            return_annotation=data.get("return_annotation"),
            require_docstring=bool(data.get("require_docstring", False)),
            raises=[str(r) for r in data.get("raises", [])],
            forbidden_calls=[str(c) for c in data.get("forbidden_calls", [])],
            min_statements=int(data.get("min_statements", 0)),
        )


@dataclass
class ClassContract:
    """Expected contract for a class definition."""

    name: str
    bases: List[str] = field(default_factory=list)
    require_docstring: bool = False
    attributes: List[str] = field(default_factory=list)
    methods: List[FunctionContract] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ClassContract":
        return cls(
            name=str(data["name"]),
            bases=[str(b) for b in data.get("bases", [])],
            require_docstring=bool(data.get("require_docstring", False)),
            attributes=[str(a) for a in data.get("attributes", [])],
            methods=[FunctionContract.from_dict(m) for m in data.get("methods", [])],
        )


@dataclass
class ContractViolation:
    """Single mismatch between AST module and behavioral contract."""

    code: str
    symbol: str
    message: str
    expected: str = ""
    actual: str = ""
    line_no: int = 1
    severity: str = "error"


@dataclass
class ContractVerificationReport:
    """Summary of contract verification across functions, classes, and invariants."""

    passed: bool
    checks_total: int
    checks_passed: int
    compliance_score: float
    violations: List[ContractViolation] = field(default_factory=list)
    discovered_functions: List[str] = field(default_factory=list)
    discovered_classes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "checks_total": self.checks_total,
            "checks_passed": self.checks_passed,
            "compliance_score": self.compliance_score,
            "discovered_functions": list(self.discovered_functions),
            "discovered_classes": list(self.discovered_classes),
            "violations": [
                {
                    "code": v.code,
                    "symbol": v.symbol,
                    "message": v.message,
                    "expected": v.expected,
                    "actual": v.actual,
                    "line_no": v.line_no,
                    "severity": v.severity,
                }
                for v in self.violations
            ],
        }


@dataclass
class _ExtractedParam:
    name: str
    annotation: Optional[str]
    has_default: bool
    kind: str


def _extract_params(fn_node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> List[_ExtractedParam]:
    args = fn_node.args
    extracted: List[_ExtractedParam] = []

    positional = list(args.posonlyargs) + list(args.args)
    pos_defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    for idx, (arg_node, default_node) in enumerate(zip(positional, pos_defaults)):
        kind = "posonly" if idx < len(args.posonlyargs) else "arg"
        extracted.append(
            _ExtractedParam(
                name=arg_node.arg,
                annotation=_unparse_node(arg_node.annotation),
                has_default=default_node is not None,
                kind=kind,
            )
        )
    if args.vararg is not None:
        extracted.append(
            _ExtractedParam(
                name=args.vararg.arg,
                annotation=_unparse_node(args.vararg.annotation),
                has_default=False,
                kind="vararg",
            )
        )
    for arg_node, default_node in zip(args.kwonlyargs, args.kw_defaults):
        extracted.append(
            _ExtractedParam(
                name=arg_node.arg,
                annotation=_unparse_node(arg_node.annotation),
                has_default=default_node is not None,
                kind="kwonly",
            )
        )
    if args.kwarg is not None:
        extracted.append(
            _ExtractedParam(
                name=args.kwarg.arg,
                annotation=_unparse_node(args.kwarg.annotation),
                has_default=False,
                kind="kwarg",
            )
        )
    return extracted


def _collect_raises_and_calls(
    fn_node: Union[ast.FunctionDef, ast.AsyncFunctionDef]
) -> Tuple[Set[str], List[Tuple[str, int]]]:
    raises: Set[str] = set()
    calls: List[Tuple[str, int]] = []
    # Do not descend into nested inner defs/classes when inspecting this function's invariants
    stack: List[ast.AST] = list(fn_node.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Raise):
            exc_name = _raised_exception_name(node)
            if exc_name:
                raises.add(exc_name)
        elif isinstance(node, ast.Call):
            cname = _call_name(node.func)
            if cname:
                calls.append((cname, getattr(node, "lineno", fn_node.lineno)))
        stack.extend(ast.iter_child_nodes(node))
    return raises, calls


class SpecContractVerifier:
    """Verifies Python AST declarations against a JSON behavioral contract."""

    def _verify_function(
        self,
        fn_node: Union[ast.FunctionDef, ast.AsyncFunctionDef],
        contract: FunctionContract,
        symbol_prefix: str = "",
        skip_first_param: bool = False,
    ) -> Tuple[int, List[ContractViolation]]:
        sym = f"{symbol_prefix}{contract.name}"
        violations: List[ContractViolation] = []
        checks = 0

        # 1. Async check
        if contract.async_required is not None:
            checks += 1
            is_async = isinstance(fn_node, ast.AsyncFunctionDef)
            if is_async != contract.async_required:
                violations.append(
                    ContractViolation(
                        code="ASYNC_MISMATCH",
                        symbol=sym,
                        message=f"Async expectation mismatch for {sym}",
                        expected="async def" if contract.async_required else "def",
                        actual="async def" if is_async else "def",
                        line_no=fn_node.lineno,
                    )
                )

        # 2. Docstring check
        if contract.require_docstring:
            checks += 1
            if not ast.get_docstring(fn_node):
                violations.append(
                    ContractViolation(
                        code="MISSING_DOCSTRING",
                        symbol=sym,
                        message=f"Missing docstring on {sym}",
                        expected="non-empty docstring",
                        actual="None",
                        line_no=fn_node.lineno,
                    )
                )

        # 3. Return annotation
        if contract.return_annotation is not None:
            checks += 1
            actual_ret = _unparse_node(fn_node.returns)
            if _normalize_annotation(actual_ret) != _normalize_annotation(contract.return_annotation):
                violations.append(
                    ContractViolation(
                        code="RETURN_TYPE_MISMATCH",
                        symbol=sym,
                        message=f"Return annotation mismatch on {sym}",
                        expected=contract.return_annotation,
                        actual=str(actual_ret),
                        line_no=fn_node.lineno,
                    )
                )

        # 4. Parameters
        if contract.params or not contract.allow_extra_params:
            actual_params = _extract_params(fn_node)
            if skip_first_param and actual_params and actual_params[0].name in {"self", "cls"}:
                actual_params = actual_params[1:]
            if contract.params:
                checks += 1
                if not contract.allow_extra_params and len(actual_params) != len(contract.params):
                    violations.append(
                        ContractViolation(
                            code="PARAM_COUNT_MISMATCH",
                            symbol=sym,
                            message=f"Parameter count mismatch on {sym}",
                            expected=str([p.name for p in contract.params]),
                            actual=str([p.name for p in actual_params]),
                            line_no=fn_node.lineno,
                        )
                    )
                actual_by_name = {p.name: p for p in actual_params}
                for idx, expected_p in enumerate(contract.params):
                    checks += 1
                    matched = actual_by_name.get(expected_p.name)
                    if matched is None:
                        violations.append(
                            ContractViolation(
                                code="MISSING_PARAM",
                                symbol=f"{sym}.{expected_p.name}",
                                message=f"Missing required parameter '{expected_p.name}' in {sym}",
                                expected=expected_p.name,
                                actual=str([p.name for p in actual_params]),
                                line_no=fn_node.lineno,
                            )
                        )
                        continue
                    if not contract.allow_extra_params and idx < len(actual_params) and actual_params[idx].name != expected_p.name:
                        violations.append(
                            ContractViolation(
                                code="PARAM_ORDER_MISMATCH",
                                symbol=f"{sym}.{expected_p.name}",
                                message=f"Parameter '{expected_p.name}' at wrong position in {sym}",
                                expected=f"index {idx}",
                                actual=actual_params[idx].name,
                                line_no=fn_node.lineno,
                            )
                        )
                    if expected_p.annotation is not None:
                        checks += 1
                        if _normalize_annotation(matched.annotation) != _normalize_annotation(expected_p.annotation):
                            violations.append(
                                ContractViolation(
                                    code="PARAM_TYPE_MISMATCH",
                                    symbol=f"{sym}.{expected_p.name}",
                                    message=f"Annotation mismatch on parameter '{expected_p.name}'",
                                    expected=expected_p.annotation,
                                    actual=str(matched.annotation),
                                    line_no=fn_node.lineno,
                                )
                            )
                    if expected_p.default_required is not None:
                        checks += 1
                        if matched.has_default != expected_p.default_required:
                            violations.append(
                                ContractViolation(
                                    code="PARAM_DEFAULT_MISMATCH",
                                    symbol=f"{sym}.{expected_p.name}",
                                    message=f"Default value mismatch on parameter '{expected_p.name}'",
                                    expected=str(expected_p.default_required),
                                    actual=str(matched.has_default),
                                    line_no=fn_node.lineno,
                                )
                            )
                    if expected_p.kind is not None:
                        checks += 1
                        if matched.kind != expected_p.kind:
                            violations.append(
                                ContractViolation(
                                    code="PARAM_KIND_MISMATCH",
                                    symbol=f"{sym}.{expected_p.name}",
                                    message=f"Parameter kind mismatch on '{expected_p.name}'",
                                    expected=expected_p.kind,
                                    actual=matched.kind,
                                    line_no=fn_node.lineno,
                                )
                            )

        # 5. Raises & forbidden calls
        raised_set, calls = _collect_raises_and_calls(fn_node)
        for req_exc in contract.raises:
            checks += 1
            short_exc = req_exc.split(".")[-1]
            if short_exc not in raised_set:
                violations.append(
                    ContractViolation(
                        code="MISSING_RAISE_INVARIANT",
                        symbol=sym,
                        message=f"Function {sym} does not raise required exception '{req_exc}'",
                        expected=req_exc,
                        actual=str(sorted(raised_set)),
                        line_no=fn_node.lineno,
                    )
                )

        if contract.forbidden_calls:
            checks += 1
            for cname, lineno in calls:
                if cname in contract.forbidden_calls or cname.split(".")[-1] in contract.forbidden_calls:
                    violations.append(
                        ContractViolation(
                            code="FORBIDDEN_CALL",
                            symbol=sym,
                            message=f"Forbidden call '{cname}' inside {sym}",
                            expected="not called",
                            actual=cname,
                            line_no=lineno,
                        )
                    )

        if contract.min_statements > 0:
            checks += 1
            stmt_count = len(fn_node.body)
            if stmt_count < contract.min_statements:
                violations.append(
                    ContractViolation(
                        code="MIN_STATEMENTS_UNMET",
                        symbol=sym,
                        message=f"Function {sym} has fewer statements than required",
                        expected=str(contract.min_statements),
                        actual=str(stmt_count),
                        line_no=fn_node.lineno,
                    )
                )

        return checks, violations

    def verify_source(
        self, source: str, spec: Dict[str, Any]
    ) -> ContractVerificationReport:
        """Verify Python source string against a contract dictionary."""
        violations: List[ContractViolation] = []
        checks_total = 0

        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            violations.append(
                ContractViolation(
                    code="SYNTAX_ERROR",
                    symbol="<module>",
                    message=f"Python syntax error: {exc.msg}",
                    expected="valid Python syntax",
                    actual=str(exc.msg),
                    line_no=exc.lineno or 1,
                )
            )
            return ContractVerificationReport(
                passed=False,
                checks_total=1,
                checks_passed=0,
                compliance_score=0.0,
                violations=violations,
            )

        top_funcs: Dict[str, Union[ast.FunctionDef, ast.AsyncFunctionDef]] = {}
        top_classes: Dict[str, ast.ClassDef] = {}
        top_exports: Optional[List[str]] = None

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                top_funcs[node.name] = node
            elif isinstance(node, ast.ClassDef):
                top_classes[node.name] = node
            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple)):
                        top_exports = [
                            elt.value
                            for elt in node.value.elts
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                        ]

        if spec.get("require_module_docstring"):
            checks_total += 1
            if not ast.get_docstring(tree):
                violations.append(
                    ContractViolation(
                        code="MISSING_MODULE_DOCSTRING",
                        symbol="<module>",
                        message="Module docstring is required by contract",
                        expected="module docstring",
                        actual="None",
                        line_no=1,
                    )
                )

        required_exports = [str(x) for x in spec.get("required_exports", [])]
        if required_exports:
            checks_total += 1
            available = set(top_exports) if top_exports is not None else (set(top_funcs) | set(top_classes))
            for exp in required_exports:
                if exp not in available:
                    violations.append(
                        ContractViolation(
                            code="MISSING_EXPORT",
                            symbol=exp,
                            message=f"Required export '{exp}' missing from module",
                            expected=exp,
                            actual=str(sorted(available)),
                            line_no=1,
                        )
                    )

        for raw_fn in spec.get("functions", []):
            fn_contract = FunctionContract.from_dict(raw_fn)
            checks_total += 1
            fn_node = top_funcs.get(fn_contract.name)
            if fn_node is None:
                violations.append(
                    ContractViolation(
                        code="MISSING_FUNCTION",
                        symbol=fn_contract.name,
                        message=f"Required function '{fn_contract.name}' not found",
                        expected=fn_contract.name,
                        actual="missing",
                        line_no=1,
                    )
                )
                continue
            c_sub, v_sub = self._verify_function(fn_node, fn_contract)
            checks_total += c_sub
            violations.extend(v_sub)

        for raw_cls in spec.get("classes", []):
            cls_contract = ClassContract.from_dict(raw_cls)
            checks_total += 1
            cls_node = top_classes.get(cls_contract.name)
            if cls_node is None:
                violations.append(
                    ContractViolation(
                        code="MISSING_CLASS",
                        symbol=cls_contract.name,
                        message=f"Required class '{cls_contract.name}' not found",
                        expected=cls_contract.name,
                        actual="missing",
                        line_no=1,
                    )
                )
                continue

            if cls_contract.require_docstring:
                checks_total += 1
                if not ast.get_docstring(cls_node):
                    violations.append(
                        ContractViolation(
                            code="MISSING_DOCSTRING",
                            symbol=cls_contract.name,
                            message=f"Class '{cls_contract.name}' is missing a docstring",
                            expected="non-empty docstring",
                            actual="None",
                            line_no=cls_node.lineno,
                        )
                    )

            actual_bases = [_call_name(b).split(".")[-1] for b in cls_node.bases]
            for req_base in cls_contract.bases:
                checks_total += 1
                if req_base.split(".")[-1] not in actual_bases:
                    violations.append(
                        ContractViolation(
                            code="MISSING_BASE_CLASS",
                            symbol=cls_contract.name,
                            message=f"Class '{cls_contract.name}' does not inherit from '{req_base}'",
                            expected=req_base,
                            actual=str(actual_bases),
                            line_no=cls_node.lineno,
                        )
                    )

            cls_attrs: Set[str] = set()
            cls_methods: Dict[str, Union[ast.FunctionDef, ast.AsyncFunctionDef]] = {}
            for item in cls_node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    cls_methods[item.name] = item
                elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    cls_attrs.add(item.target.id)
                elif isinstance(item, ast.Assign):
                    for tgt in item.targets:
                        if isinstance(tgt, ast.Name):
                            cls_attrs.add(tgt.id)

            for req_attr in cls_contract.attributes:
                checks_total += 1
                if req_attr not in cls_attrs:
                    violations.append(
                        ContractViolation(
                            code="MISSING_CLASS_ATTR",
                            symbol=f"{cls_contract.name}.{req_attr}",
                            message=f"Class attribute '{req_attr}' missing on {cls_contract.name}",
                            expected=req_attr,
                            actual=str(sorted(cls_attrs)),
                            line_no=cls_node.lineno,
                        )
                    )

            for m_contract in cls_contract.methods:
                checks_total += 1
                m_node = cls_methods.get(m_contract.name)
                if m_node is None:
                    violations.append(
                        ContractViolation(
                            code="MISSING_METHOD",
                            symbol=f"{cls_contract.name}.{m_contract.name}",
                            message=f"Required method '{m_contract.name}' missing on {cls_contract.name}",
                            expected=m_contract.name,
                            actual="missing",
                            line_no=cls_node.lineno,
                        )
                    )
                    continue
                is_static = any(_call_name(d) == "staticmethod" for d in m_node.decorator_list)
                c_sub, v_sub = self._verify_function(
                    m_node,
                    m_contract,
                    symbol_prefix=f"{cls_contract.name}.",
                    skip_first_param=not is_static,
                )
                checks_total += c_sub
                violations.extend(v_sub)

        checks_total = max(1, checks_total)
        failed_checks = min(checks_total, len(violations))
        checks_passed = checks_total - failed_checks
        score = round(100.0 * (checks_passed / checks_total), 2)

        return ContractVerificationReport(
            passed=len(violations) == 0,
            checks_total=checks_total,
            checks_passed=checks_passed,
            compliance_score=score,
            violations=violations,
            discovered_functions=sorted(top_funcs.keys()),
            discovered_classes=sorted(top_classes.keys()),
        )

    def verify_files(self, source_path: str, contract_path: str) -> ContractVerificationReport:
        with open(source_path, "r", encoding="utf-8") as fh:
            source = fh.read()
        with open(contract_path, "r", encoding="utf-8") as fh:
            spec = json.load(fh)
        return self.verify_source(source, spec)
