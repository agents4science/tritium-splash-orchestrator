#!/usr/bin/env python3
"""
Simple demo: LLM chooses which computation to run on Polaris.

Usage:
    python examples/llm_polaris_demo.py "Calculate the energy of a water molecule"
    python examples/llm_polaris_demo.py "How many prime numbers are below 1000?"
    python examples/llm_polaris_demo.py "What is the MD trajectory of argon gas?"
"""

import sys
import json
sys.path.insert(0, '.')

from src.llm_fallback import create_llm
from globus_compute_sdk import Executor
from globus_compute_sdk.serialize import ComputeSerializer, CombinedCode

# Polaris endpoint
POLARIS_ENDPOINT = "9a947ba5-f537-4681-acf3-cc66485aadec"
POLARIS_CONFIG = {
    'account': 'AuroraGPT',
    'queue': 'debug',
    'config_key': 'module load conda; conda activate base; which python'
}

# === Three computation functions that can run on Polaris ===

def compute_primes(n: int = 1000) -> dict:
    """Count prime numbers up to n."""
    def is_prime(x):
        if x < 2:
            return False
        for i in range(2, int(x**0.5) + 1):
            if x % i == 0:
                return False
        return True

    primes = [x for x in range(2, n + 1) if is_prime(x)]
    return {
        "task": "prime_count",
        "n": n,
        "count": len(primes),
        "largest": primes[-1] if primes else None,
        "first_10": primes[:10]
    }

def compute_energy(molecule: str = "H2O") -> dict:
    """Simulate molecular energy calculation."""
    import random
    # Simplified - real version would use PySCF or similar
    energies = {
        "H2O": -76.4,
        "CO2": -188.5,
        "CH4": -40.5,
        "N2": -109.5,
    }
    base_energy = energies.get(molecule, -50.0)
    noise = random.uniform(-0.1, 0.1)
    return {
        "task": "energy_calculation",
        "molecule": molecule,
        "energy_hartree": base_energy + noise,
        "method": "surrogate_dft",
        "basis": "cc-pVDZ"
    }

def compute_trajectory(n_atoms: int = 27, n_steps: int = 100) -> dict:
    """Simulate MD trajectory."""
    import random
    # Simplified - real version would use OpenMM
    temperatures = [300 + random.uniform(-20, 20) for _ in range(n_steps)]
    return {
        "task": "md_simulation",
        "n_atoms": n_atoms,
        "n_steps": n_steps,
        "avg_temperature": sum(temperatures) / len(temperatures),
        "final_temperature": temperatures[-1],
        "status": "completed"
    }

# === LLM chooser ===

CHOOSER_PROMPT = """You are a task router. Given a user request, choose which computation to run.

Available computations:
1. "primes" - Count prime numbers (for math/number questions)
2. "energy" - Calculate molecular energy (for chemistry/molecule questions)
3. "trajectory" - Run MD simulation (for physics/dynamics/trajectory questions)

Respond with ONLY a JSON object like:
{{"choice": "primes", "params": {{"n": 1000}}}}
or
{{"choice": "energy", "params": {{"molecule": "H2O"}}}}
or
{{"choice": "trajectory", "params": {{"n_atoms": 27, "n_steps": 100}}}}

User request: {request}
"""

def choose_computation(request: str, provider: str = None) -> dict:
    """Use LLM to choose which computation to run."""
    llm = create_llm(verbose=True, provider=provider)

    response = llm.complete(
        system="You are a precise task router. Output only valid JSON.",
        user=CHOOSER_PROMPT.format(request=request),
        max_tokens=200
    )

    # Parse JSON from response
    try:
        # Handle potential markdown code blocks
        text = response.strip()
        if "```" in text:
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        return json.loads(text.strip())
    except json.JSONDecodeError:
        print(f"Failed to parse LLM response: {response}")
        return {"choice": "primes", "params": {"n": 100}}

def run_on_polaris(choice: str, params: dict) -> dict:
    """Execute chosen computation on Polaris."""

    functions = {
        "primes": compute_primes,
        "energy": compute_energy,
        "trajectory": compute_trajectory,
    }

    func = functions.get(choice, compute_primes)

    print(f"\n[Polaris] Submitting {choice} with params: {params}")

    serializer = ComputeSerializer(strategy_code=CombinedCode())

    with Executor(
        endpoint_id=POLARIS_ENDPOINT,
        user_endpoint_config=POLARIS_CONFIG,
        serializer=serializer
    ) as executor:
        future = executor.submit(func, **params)
        result = future.result()
        return result

def main():
    import argparse

    parser = argparse.ArgumentParser(description="LLM + Polaris Demo")
    parser.add_argument("request", nargs="*", default=["How many prime numbers are there below 500?"],
                        help="Natural language request")
    parser.add_argument("--provider", "-p", choices=["openai", "anthropic", "argonne", "mock"],
                        help="Force specific LLM provider")
    args = parser.parse_args()

    request = " ".join(args.request)

    print(f"\n{'='*60}")
    print(f"Request: {request}")
    print('='*60)

    # Step 1: LLM chooses computation
    print("\n[LLM] Analyzing request...")
    decision = choose_computation(request, provider=args.provider)
    print(f"[LLM] Decision: {decision}")

    # Step 2: Run on Polaris
    choice = decision.get("choice", "primes")
    params = decision.get("params", {})

    result = run_on_polaris(choice, params)

    # Step 3: Display result
    print(f"\n{'='*60}")
    print("RESULT FROM POLARIS:")
    print('='*60)
    for key, value in result.items():
        print(f"  {key}: {value}")

    return result

if __name__ == "__main__":
    main()
