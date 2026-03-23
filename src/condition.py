"""Condition evaluator for conditional step execution in workflows.

Provides safe expression evaluation for workflow step conditions,
supporting template resolution and comparison operators.
"""

import operator
import re
from typing import Any


# Supported comparison operators
COMPARISON_OPS = {
    "<": operator.lt,
    ">": operator.gt,
    "<=": operator.le,
    ">=": operator.ge,
    "==": operator.eq,
    "!=": operator.ne,
}


class ConditionEvaluator:
    """Safely evaluate condition expressions against workflow context.

    Supports:
        - Template resolution: {{ steps.X.outputs.Y }}
        - Comparisons: <, >, <=, >=, ==, !=
        - Logical operators: and, or
        - Truthy evaluation for simple values

    Example conditions:
        "{{ steps.dft.outputs.accuracy }} > 0.95"
        "{{ steps.screening.outputs.passed }} == True"
        "{{ steps.quantum.outputs.skipped }} != true and {{ parameters.run_quantum }} == true"
    """

    def __init__(self, context: dict):
        """Initialize with workflow execution context.

        Args:
            context: Dict containing 'parameters' and 'steps' with their outputs
        """
        self.context = context

    def evaluate(self, expression: str) -> tuple[bool, str]:
        """Evaluate a condition expression.

        Args:
            expression: Condition string like "{{ steps.dft.outputs.accuracy }} > 0.95"

        Returns:
            Tuple of (result: bool, reason: str explaining evaluation)
        """
        try:
            # Resolve all template references first
            resolved = self._resolve_templates(expression)

            # Parse and evaluate
            result, reason = self._evaluate_expression(resolved)
            return result, reason
        except Exception as e:
            # Fail-safe: if we can't evaluate, execute the step (conservative)
            return True, f"Condition evaluation failed ({e}), defaulting to execute"

    def _resolve_templates(self, expr: str) -> str:
        """Replace {{ path }} with actual values from context."""
        pattern = r"\{\{\s*([^}]+?)\s*\}\}"

        def replace(match: re.Match) -> str:
            path = match.group(1).strip().split(".")
            value = self._resolve_path(path)
            if value is None:
                return "None"
            # Preserve type information in string representation
            if isinstance(value, bool):
                return str(value)
            if isinstance(value, str):
                return repr(value)
            return str(value)

        return re.sub(pattern, replace, expr)

    def _resolve_path(self, path: list[str]) -> Any:
        """Resolve dot-separated path in context.

        Args:
            path: List of keys like ["steps", "neutronics", "outputs", "tbr"]

        Returns:
            Resolved value or None if not found
        """
        value = self.context
        for key in path:
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return None
        return value

    def _evaluate_expression(self, expr: str) -> tuple[bool, str]:
        """Evaluate resolved expression safely.

        Args:
            expr: Expression with templates already resolved

        Returns:
            Tuple of (result, reason)
        """
        expr = expr.strip()

        # Handle logical 'and' (split and evaluate parts)
        if " and " in expr:
            parts = expr.split(" and ")
            results = [self._evaluate_expression(p.strip()) for p in parts]
            combined = all(r[0] for r in results)
            reason = " AND ".join(f"({r[1]})" for r in results)
            return combined, f"{reason} = {combined}"

        # Handle logical 'or'
        if " or " in expr:
            parts = expr.split(" or ")
            results = [self._evaluate_expression(p.strip()) for p in parts]
            combined = any(r[0] for r in results)
            reason = " OR ".join(f"({r[1]})" for r in results)
            return combined, f"{reason} = {combined}"

        # Handle comparison operators
        for op_str in ["<=", ">=", "==", "!=", "<", ">"]:
            if op_str in expr:
                parts = expr.split(op_str, 1)
                if len(parts) == 2:
                    left = self._parse_value(parts[0].strip())
                    right = self._parse_value(parts[1].strip())

                    try:
                        result = COMPARISON_OPS[op_str](left, right)
                        return result, f"{left} {op_str} {right} = {result}"
                    except TypeError:
                        # Can't compare these types
                        return False, f"Cannot compare {type(left).__name__} with {type(right).__name__}"

        # Truthy evaluation for simple values
        value = self._parse_value(expr)
        result = bool(value)
        return result, f"bool({value}) = {result}"

    def _parse_value(self, s: str) -> Any:
        """Parse a string value to appropriate Python type.

        Args:
            s: String representation of a value

        Returns:
            Parsed value (bool, int, float, None, or string)
        """
        s = s.strip()

        # Handle None
        if s == "None":
            return None

        # Handle booleans (case-insensitive)
        if s.lower() == "true":
            return True
        if s.lower() == "false":
            return False

        # Handle quoted strings
        if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
            return s[1:-1]

        # Try numeric parsing
        try:
            if "." in s:
                return float(s)
            return int(s)
        except ValueError:
            pass

        # Return as string
        return s
