# Sample Output

This directory contains example output from each Splash execution mode, progressing from simple workflow execution to fully autonomous optimization.

---

## Mode 1: Simple Workflow Example

**Command:** `python -m src.main`

Run a predefined workflow composition from a JSON file. The Orchestrator launches domain agents, resolves dependencies, and executes steps in order. No LLM involvement—purely mechanical execution.

```mermaid
flowchart LR
    A[Composition JSON] --> B[Orchestrator]
    B --> C[Neutronics Agent]
    B --> D[Chemistry Agent]
    C --> E[Results]
    D --> E
    E --> F[TBR Calculation]
```

**Use when:** You have a specific workflow defined and want to execute it with known parameters.

**Details:** [standard-execution.md](standard-execution.md)

---

## Mode 2: Planning Mode

**Command:** `python -m src.main --plan "maximize TBR for Li4SiO4 blanket"`

Describe your objective in natural language and let the LLM design the workflow. The Director queries the Data service for available materials, then generates a composition JSON tailored to your goal.

```mermaid
flowchart LR
    A[Objective] --> B[Director]
    B --> C[Data Service]
    C -->|Available Materials| B
    B --> D[LLM Reasoning]
    D --> E[Generated Composition]
```

**Use when:** You know what you want to achieve but not the exact steps to get there.

**Details:** [planning-mode.md](planning-mode.md)

---

## Mode 3: Execution with Analysis

**Command:** `python -m src.main --analyze`

Run a workflow and then have the LLM interpret the results scientifically. After execution, the Director examines outputs and provides plain-language findings, assessment of objectives, and recommendations for improvement.

```mermaid
flowchart LR
    A[Composition] --> B[Orchestrator]
    B --> C[Execute Workflow]
    C --> D[Results]
    D --> E[Director]
    E --> F[LLM Analysis]
    F --> G[Findings & Recommendations]
```

**Use when:** You want expert-level interpretation of simulation results without manual analysis.

**Details:** [analysis-mode.md](analysis-mode.md)

---

## Mode 4: Autonomous Campaign

**Command:** `python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5`

Fully autonomous optimization loop. The Director queries available materials, plans a workflow, executes it, analyzes results, and decides what to try next—repeating until the objective is achieved or iteration limit reached. Campaign state is persisted for resumption.

```mermaid
flowchart TB
    A[Objective] --> B[Director]
    B --> C[Query Data Service]
    C --> D[Plan Iteration]
    D --> E[Execute via Orchestrator]
    E --> F[Analyze Results]
    F --> G{Objective Met?}
    G -->|No| H[Adjust Parameters]
    H --> D
    G -->|Yes| I[Campaign Complete]
```

**Use when:** You want the system to autonomously find optimal parameters without manual intervention.

**Details:** [campaign-mode.md](campaign-mode.md)

---

## Quick Reference

```bash
# Mode 1: Simple workflow
python -m src.main

# Mode 2: Planning
python -m src.main --plan "maximize TBR for Li4SiO4"

# Mode 3: Analysis
python -m src.main --analyze

# Mode 4: Campaign
python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5
```

## Notes

- Sample outputs are illustrative and may vary based on LLM provider and random simulation noise
- The dummy agents simulate physics but don't run real simulations
- Campaign state files are saved to `campaigns/` directory
