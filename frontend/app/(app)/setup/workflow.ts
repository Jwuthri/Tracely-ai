// Values appear literally in YAML and in the copyable shell command. Keep the
// accepted surface to slugs and a single importable Python callable.
export function replayCommands(agent: string, entrypoint: string, caseId?: string) {
  if (!/^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$/.test(agent) ||
      !/^[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*:[a-zA-Z_]\w*$/.test(entrypoint)) return null;
  const replay = `tracely replay ${agent} --entrypoint ${entrypoint}`;
  const local = caseId && /^[a-zA-Z0-9_-]+$/.test(caseId) ? `${replay} --case ${caseId}` : replay;
  const workflow = `name: Tracely regression gate
on: pull_request
permissions: { contents: read, statuses: write, pull-requests: write }
jobs:
  gate:
    if: github.event.pull_request.head.repo.full_name == github.repository && github.actor != 'dependabot[bot]' && github.event.pull_request.user.login != 'dependabot[bot]'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          ref: \${{ github.event.pull_request.head.sha }}
          persist-credentials: false
      - uses: actions/setup-python@v7
        with: { python-version: "3.12" }
      - run: pip install 'tracely-ai>=0.7.2' -r requirements.txt
      - name: Replay promoted cases
        env:
          TRACELY_API: \${{ secrets.TRACELY_API }}
          TRACELY_KEY: \${{ secrets.TRACELY_KEY }}
          GITHUB_TOKEN: \${{ github.token }}
        run: |
          test -n "$TRACELY_API" && test -n "$TRACELY_KEY" || { echo "Set TRACELY_API and TRACELY_KEY"; exit 2; }
          ${replay}`;
  return { local, workflow };
}
