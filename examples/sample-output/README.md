# Sample Output

This directory contains example output from each Splash execution mode.

| File | Mode | Description |
|------|------|-------------|
| [standard-execution.md](standard-execution.md) | Basic | Run a predefined workflow composition |
| [planning-mode.md](planning-mode.md) | `--plan` | LLM generates workflow from objective |
| [analysis-mode.md](analysis-mode.md) | `--analyze` | Run workflow + LLM interprets results |
| [campaign-mode.md](campaign-mode.md) | `--campaign` | Autonomous optimization loop |

## Quick Reference

```bash
# Standard execution
python -m src.main

# Planning: generate workflow from objective
python -m src.main --plan "maximize TBR for Li4SiO4"

# Analysis: run + interpret results
python -m src.main --analyze

# Campaign: autonomous optimization
python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5
```

## Notes

- Sample outputs are illustrative and may vary based on LLM provider and random simulation noise
- The dummy agents simulate physics but don't run real simulations
- Campaign state files are saved to `campaigns/` directory
