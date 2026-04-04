# LLM + Polaris Demo

A simple example showing LLM-driven computation routing to HPC.

## What It Does

1. Takes a natural language request
2. LLM analyzes the request and chooses one of 3 computations
3. Submits the chosen function to Polaris via Globus Compute
4. Returns the result

## Available Computations

| Choice | Function | Use Case |
|--------|----------|----------|
| `primes` | Count prime numbers | Math/number questions |
| `energy` | Molecular energy calculation | Chemistry questions |
| `trajectory` | MD simulation | Physics/dynamics questions |

## Usage

```bash
python examples/llm_polaris_demo.py "Calculate the energy of a water molecule"
python examples/llm_polaris_demo.py "How many prime numbers are below 1000?"
python examples/llm_polaris_demo.py "Simulate argon gas dynamics"
```

## Requirements

- Globus Compute authentication for Polaris
- One of: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or Argonne Globus tokens

## How It Works

```
User Request
     │
     ▼
┌─────────┐
│   LLM   │  ◄── Analyzes request, outputs JSON
└────┬────┘      {"choice": "energy", "params": {"molecule": "H2O"}}
     │
     ▼
┌─────────────┐
│ Task Router │  ◄── Maps choice to Python function
└──────┬──────┘
       │
       ▼
┌──────────────┐
│ Globus       │  ◄── Submits function to Polaris
│ Compute      │
└──────┬───────┘
       │
       ▼
┌──────────────┐
│   Polaris    │  ◄── Executes computation on HPC
│    (HPC)     │
└──────┬───────┘
       │
       ▼
    Result
```

## LLM Fallback Chain

The `llm_fallback` module (`src/llm_fallback.py`) provides automatic provider selection:

1. **OpenAI** - if `OPENAI_API_KEY` is set
2. **Anthropic** - if `ANTHROPIC_API_KEY` is set
3. **Argonne ALCF** - if Globus tokens are available at `~/.globus/app/.../tokens.json`
4. **Mock** - fallback for testing without API access

```python
from src.llm_fallback import create_llm

llm = create_llm()  # Automatically picks best available provider
response = llm.complete(
    system="You are helpful.",
    user="What is 2+2?",
    max_tokens=100
)
```

## Configuration

Edit these in the script if needed:

```python
POLARIS_ENDPOINT = "9a947ba5-f537-4681-acf3-cc66485aadec"
POLARIS_CONFIG = {
    'account': 'AuroraGPT',
    'queue': 'debug',
    'config_key': 'module load conda; conda activate base; which python'
}
```
