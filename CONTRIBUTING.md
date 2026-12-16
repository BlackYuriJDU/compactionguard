# Contributing to compactionguard

Thanks for looking. This is a small, stdlib-only Python project; the
fastest way to help is to pick an open issue, claim it, and ship a
focused PR.

## Claim first

Comment on the issue before you start, so two people do not build the
same thing. Issues labelled `good first issue` are scoped to be
finishable in one PR, with acceptance criteria in the issue body. If
an issue is already claimed, pick another or ask — duplicate PRs get
closed in favour of the claim.

## Setup and checks

No dependencies to install. From the repo root:

```bash
python -m unittest discover -s tests -v
python -m compactionguard.demo
```

CI runs the same test suite on Python 3.10-3.13 plus the demo. Both
must pass locally before you open the PR.

## Pull requests

- One issue per PR, with tests covering the new behaviour and the
  edge cases named in the acceptance criteria.
- Update the README CLI/docs section and add a CHANGELOG entry under
  an `Unreleased` heading when behaviour changes.
- Keep the public surface backward compatible unless the issue says
  otherwise; old file formats must keep loading.
- Sign your commits off (`git commit -s`) — this project uses the
  Developer Certificate of Origin.
- Retention numbers come from measured audits of real transcripts; do not claim recovery the store cannot actually perform.

## Reporting bugs

Open an issue with the command you ran, the input shape (a minimal
repro file if you can share one), what you expected, and what
happened. Please do not paste secrets or private transcripts.
