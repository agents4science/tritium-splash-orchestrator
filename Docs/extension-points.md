# SPLASH extension points

Use `python -m src.main --help` for command-line options and
[`splash.yaml.example`](../splash.yaml.example) for settings loaded with
`-c`. Reserved options stop the campaign at startup. Leave them unset for
normal runs. The slide numbers below refer to the November Tritium SPLASH
talk unless a different presentation is named.

## Model serving

- **ExaServe** (slide 29). `--provider exaserve` reserves one batched
  inference endpoint for generation, evaluation and monitoring. Connect
  `EXASERVE_BASE_URL` in [`create_llm`](../src/llm_fallback.py) when the
  service is available. The option does not start a model or a batch job.
