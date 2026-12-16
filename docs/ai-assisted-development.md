# AI-assisted development disclosure

This repository was produced with substantial assistance from an AI coding agent working inside the
developer's IDE, under the developer's direction and review.

- **What the agent produced**: application code, database migrations, tests, the frontend, the
  synthetic adapter samples, the held-out dataset generator and labels, evaluation and load scripts,
  and this documentation. The development fixtures in `data/synthetic/development/` were supplied with
  the exercise and copied with their hashes verified.
- **Consequences for evidence**: the same agent wrote the extraction rules and the held-out labels, so
  the held-out results are not an independent validation. Test results show the code behaves as its
  author intended; they are not a substitute for independent review, QA testing or validation.
- **Data**: only synthetic data was used. No real patient, reporter or client data was provided to the
  agent or used anywhere in the repository.
- **Runtime AI**: in the default fixture mode the product uses no AI at runtime. The optional
  `external_dev` mode calls an external LLM for extraction suggestions on synthetic data only; it is
  labelled development only and has not been verified against the client's provider restrictions.
- **Review expectation**: every change should be reviewed by a human engineer before merge, with
  particular attention to clock rules, signatures, audit and access control.
