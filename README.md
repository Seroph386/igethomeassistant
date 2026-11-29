# igethomeassistant

The IGetNo Home Assistant scripts repo.

Current work: the pre-alpha, offline Nibbler harness under `harness/`. It is not
an installable Home Assistant integration and requires no Home Assistant
instance or Ollama server.

- [Harness guide](docs/nibbler/harness.md)
- [Structured context handoff investigation](docs/nibbler/structured_context_handoff_investigation.md)
- [Architecture decisions](docs/nibbler/architecture_decisions.md)
- [Remaining limitations](docs/nibbler/remaining_limitations.md)
- [Proposed integration implementation plan](docs/nibbler/integration_implementation_plan.md)
- [Versioning](docs/nibbler/versioning.md)
- [Validation results](docs/nibbler/validation_results.md)
- [Stage 4N-R remediation](docs/nibbler/stage4nr_review.md)
- [Stage 4Q bounded semantic inference](docs/nibbler/stage4q_bounded_semantic_inference.md)
- [Security and public-repository rules](docs/nibbler/security.md)

Run locally:

```sh
python3 -m unittest discover -s tests -t . -v
python3 -m harness.replay
python3 -m harness.benchmark
python3 scripts/check_hygiene.py
```
