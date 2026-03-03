# Contributing to Splash API Contracts

This document outlines the process for proposing and making changes to the Splash orchestration API contracts.

## Who Can Contribute

- **Orchestrator WG members**: May propose changes to any file
- **Service WG members**: May propose changes to their owned OpenAPI files and suggest schema changes
- **External contributors**: May open issues; PRs require WG sponsorship

## Types of Changes

### Schema Changes (Orchestrator WG Owned)

Files: `schemas/*.schema.json`

1. Open an issue describing the proposed change and rationale
2. Draft PR with:
   - Updated schema
   - Updated examples in `examples/golden/`
   - Migration notes if breaking
3. Required approvals:
   - 1 Orchestrator WG member
   - 1 member from each affected WG

### Service API Changes (WG Owned)

Files: `apis/<service>.openapi.yaml`

1. Draft PR with updated OpenAPI specification
2. Required approvals:
   - 1 member from owning WG
   - 1 Orchestrator WG member (to verify integration compatibility)

### Documentation Changes

Files: `*.md`, `Docs/`

1. Draft PR with changes
2. Required approvals: 1 any WG member

## Pull Request Process

### 1. Create a Branch

```bash
git checkout -b <type>/<short-description>
# Examples:
# schema/add-uncertainty-field
# api/chemistry-v2-endpoints
# docs/clarify-governance
```

### 2. Make Changes

- Ensure schemas remain valid JSON Schema draft-07
- Ensure OpenAPI files are valid OpenAPI 3.0+
- Update relevant examples
- Add/update tests if CI exists

### 3. Validate Locally

```bash
# Validate JSON schemas
npx ajv compile -s schemas/composition.schema.json

# Validate OpenAPI (requires spectral)
npx @stoplight/spectral lint apis/*.yaml

# Validate examples against schemas
npx ajv validate -s schemas/composition.schema.json -d examples/golden/*.json
```

### 4. Submit PR

- Use descriptive title: `[Schema] Add uncertainty quantification fields`
- Reference related issues
- Tag required reviewers per governance model
- Fill out PR template

### 5. Review and Merge

- Address reviewer feedback
- Squash commits on merge
- Delete branch after merge

## Breaking Changes

A change is breaking if it:
- Removes or renames a required field
- Changes the type of an existing field
- Removes an API endpoint
- Changes request/response structure incompatibly

Breaking changes require:
- Major version bump
- Migration guide in PR description
- Minimum 1-week review period
- Explicit approval from all affected WGs

## Commit Message Format

```
<type>(<scope>): <description>

[optional body]

[optional footer]
```

Types: `schema`, `api`, `docs`, `ci`, `chore`

Examples:
```
schema(composition): add optional metadata field
api(chemistry): add batch prediction endpoint
docs(readme): clarify WG ownership table
```

## Questions?

- Open a GitHub issue for process questions
- Contact Orchestrator WG lead for governance clarification
