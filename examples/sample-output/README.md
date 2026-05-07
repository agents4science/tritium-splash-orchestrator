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

Describe your objective in natural language and let the legacy Director planning path design a workflow. This compatibility mode queries the Data service for available materials, then generates a composition JSON tailored to your goal.

```mermaid
flowchart LR
    A[Objective] --> B[Legacy Director planner]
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

Run a workflow and then have the Evaluator interpret the results scientifically. After execution, `EvaluatorAgent` examines outputs and provides plain-language findings, assessment of objectives, and recommendations for improvement.

```mermaid
flowchart LR
    A[Composition] --> B[Orchestrator]
    B --> C[Execute Workflow]
    C --> D[Results]
    D --> E[EvaluatorAgent]
    E --> F[LLM Analysis]
    F --> G[Findings & Recommendations]
```

**Use when:** You want expert-level interpretation of simulation results without manual analysis.

**Details:** [analysis-mode.md](analysis-mode.md)

---

## Mode 4: Autonomous Campaign

**Command:** `python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5`

Fully autonomous optimization loop. `CoordinatorAgent` manages campaign state, `ExpGenerationAgent` proposes parameters and launches flows, and `EvaluatorAgent` analyzes results and decides what to try next. Campaign state is persisted for resumption.

```mermaid
flowchart TB
    A[Objective] --> B[CoordinatorAgent]
    B --> C[ExpGenerationAgent]
    C --> D[FlowRunnerClient]
    D --> E[Orchestrator + Topical Agents]
    E --> F[EvaluatorAgent]
    F --> G{continue / converge / fail}
    G -->|continue| C
    G -->|converge| I[Campaign Complete]
```

**Use when:** You want the system to autonomously find optimal parameters without manual intervention.

**Details:** [campaign-mode.md](campaign-mode.md)

---

## Mode 5: BECK Campaign (Campaign Coordination Layer)

**Command:** `python -m src.main --beck --max-cycles 10`

The primary Splash demonstration. A three-agent campaign coordination layer drives parallel inner-loop runs of Beck's tritium optimization pipeline. This mode uses the full campaign architecture: `CoordinatorAgent` manages overall state, `ExpGenerationAgent` selects parameter sets via VISTA-Backend or fallback sampling and launches them in parallel through `FlowRunnerClient`, and `EvaluatorAgent` scores results and decides whether to continue or converge.

```mermaid
flowchart TB
    A[Search Space + Objectives] --> B[CoordinatorAgent]
    B --> C[ExpGenerationAgent]
    C --> D[VISTABackend / LLM Sampling]
    D -->|N parameter sets| E[FlowRunnerClient]
    E -->|parallel| F1[Orchestrator + topical agents]
    E -->|parallel| F2[Orchestrator + topical agents]
    E -->|parallel| F3[...]
    F1 --> G[EvaluatorAgent]
    F2 --> G
    F3 --> G
    G --> H{converge / continue / fail}
    H -->|continue| C
    H -->|converge| I[Campaign Complete + Pareto Front]
```

**Use when:** Running a full tritium breeding optimization campaign, especially with parallel parameter exploration or when integrating with VISTA-UI via the campaign REST API (`apis/orchestrator.openapi.yaml`).

**Details:** [beck-campaign-report.md](beck-campaign-report.md)

---

## Quick Reference

```bash
# Mode 1: Simple workflow
python -m src.main

# Mode 2: Planning
python -m src.main --plan "maximize TBR for Li4SiO4"

# Mode 3: Analysis
python -m src.main --analyze

# Mode 4: Generic campaign
python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5

# Mode 5: BECK campaign (full coordination layer)
python -m src.main --beck --max-cycles 10
```

## Notes

- Sample outputs are illustrative and may vary based on LLM provider and random simulation noise
- The surrogate backends simulate physics but don't run real simulations
- Campaign state files are saved to `campaigns/` directory
- BECK campaign results include a Pareto front across all evaluated parameter sets
