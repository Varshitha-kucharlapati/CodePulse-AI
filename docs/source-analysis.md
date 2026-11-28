# Python source analysis

CodePulse compares two Git commits from a repository using Python's AST, Radon 6.0.1, and Git's object database. It reads commit trees and blobs. It does not check out revisions, import project modules, install their dependencies, or execute their source. [Radon programmatic API](https://radon.readthedocs.io/en/stable/api.html)

## Configure source access

Provision a readable Git repository on the backend host and make sure it contains both commit objects. Set `CODEPULSE_ANALYSIS_REPOSITORIES` to a JSON object whose keys combine the CodePulse organization and repository UUIDs and whose values are absolute backend filesystem paths.

```json
{
  "11111111-1111-1111-1111-111111111111/22222222-2222-2222-2222-222222222222": "/analysis/repos/example"
}
```

For Docker Compose, mount the administrator-provisioned checkout or bare repository read-only at the mapped container path using a Compose override. For host development, use a Windows or Linux absolute path in the JSON. The GitHub importer stores metadata independently. An additional local Git object store is needed for analysis. Ensure that the configured Git metadata belongs to the intended repository and is trusted by the operator.

## Backend API

Send a CodePulse bearer token. Developers, engineering managers, and administrators can run an analysis. Active organization members can read saved results. Use full lowercase commit SHAs for both revisions.

| Request                                                                                                    | Behavior                                                                                     |
| ---------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `POST /api/organizations/{organization_id}/repositories/{repository_id}/analysis`                          | Compare using JSON fields `base_sha` and `head_sha`, then persist the result and audit event |
| `GET /api/organizations/{organization_id}/repositories/{repository_id}/analysis?base_sha=...&head_sha=...` | Retrieve an existing comparison                                                              |

Results are keyed by organization, repository, base SHA, head SHA, and engine version. Complete comparisons are reused. Partial comparisons can be recomputed. A missing provider mapping returns `409`, and missing commit objects return `422`.

## Metrics and limits

- Git reports added and deleted text lines and churn, their sum. Summary totals cover the whole diff when its listing fits the output limit. Binary files carry null line counts. Test-file changes are identified by Python test-directory and filename conventions.
- Radon reports physical, logical, source, blank, and comment lines, file and function cyclomatic complexity, and maintainability index with multiline strings excluded from the comment estimate.
- AST measurements include class and function counts, inclusive function length with decorators, lexical control-flow nesting, and static imports. Dependency names are inferred from imports. Relative and standard-library imports are identified, while other absolute imports are left unresolved. Dynamic imports are outside this analysis.
- Function and try-block changes are attributed by qualified identity and intersections with Git's zero-context diff hunks. This includes textual edits such as comments inside a block. Location and ordinal identity are heuristic when duplicate definitions or try blocks are reordered.
- Historical modification frequency counts commits touching the previous path in the base commit's ancestry, including the commit that introduced the path. It is capped at 100 and uses the locally available history. It does not follow earlier renames.
- Unsupported file types and binary files retain their Git-level results. Invalid Python or oversized blobs carry explicit statuses. The engine prioritizes Python files and bounds detailed analysis to 60 changed paths, 192 KiB per Python blob, a 30-second Git deadline, and a 2 MiB detailed result budget. Partial results list the limits or errors that interrupted analysis.
