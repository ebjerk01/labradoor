#!/usr/bin/env bash
# Phase 0, step 4. Run in the agent VM as the user who logged in to both CLIs.
# Records how claude -p and codex exec behave on the subscription logins: event formats, auth source, MCP tools,
# built-in tools off, resume, tool timeouts, cancel, sandbox network. Output: results/<time>/ (gitignored; check it
# for anything personal before copying fixtures into the repo). Uses a little of both subscriptions' usage.
#   bash spike.sh            all tests
#   ONLY="c2 c3" bash spike.sh   (c3 needs c2's session, x4 needs x3's thread: run them together)
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/results/$(date +%Y%m%d-%H%M%S)"; mkdir -p "$OUT"
SUM="$OUT/summary.txt"
MCP="$HERE/mcp_echo.py"
export PATH="$HOME/.local/bin:$PATH"
USER="${USER:-$(id -un)}"
command -v jq >/dev/null || { echo "jq missing: run vm-install-clis.sh first"; exit 1; }

# Children get a clean environment: no API keys can sneak in (rule 1 of the plan).
# DISABLE_AUTOUPDATER: the native claude binary updates itself otherwise (we pin versions).
ENVV=(env -i HOME="$HOME" PATH="$PATH" USER="$USER" LANG=C.UTF-8 TERM=dumb DISABLE_AUTOUPDATER=1 MCP_LOG="$OUT/mcp.log")
clean() { "${ENVV[@]}" "$@"; }
note() { echo "$*" | tee -a "$SUM"; }
want() { [ -z "${ONLY:-}" ] || [[ " $ONLY " == *" $1 "* ]]; }
jqs() { jq -c "$1" "$2" 2>/dev/null | head -n "${3:-5}"; }
# ran NAME EXIT: exit code, plus the start of stderr when it failed
ran() { if [ "$2" = 0 ]; then note "exit 0"; else note "exit $2: $(head -c 400 "$OUT/$1.err" | tr '\n' ' ')"; fi; }

env | grep -qE '^(ANTHROPIC_|OPENAI_API_KEY|OPENAI_BASE_URL|CODEX_API_KEY|CLAUDE_CODE_USE_)' \
  && note "WARNING: your shell has API-key variables set; children run without them, but remove them."
note "claude $(claude --version 2>&1 | head -1) | codex $(codex --version 2>&1 | head -1)"

cat > "$OUT/mcp.json" <<EOF
{"mcpServers": {"lab": {"type": "stdio", "command": "python3", "args": ["$MCP"]}}}
EOF
if claude --help 2>&1 | grep -q -- '--tools'; then NOTOOLS=(--tools ""); WEBONLY=(--tools "WebFetch,WebSearch")
else NOTOOLS=(--disallowedTools "Bash,Edit,Write,Read,Glob,Grep,NotebookEdit,WebFetch,WebSearch,Task,TodoWrite")
     WEBONLY=(--disallowedTools "Bash,Edit,Write,Read,Glob,Grep,NotebookEdit,Task,TodoWrite"); fi
note "built-in tools off via: ${NOTOOLS[*]}"
MC=(--mcp-config "$OUT/mcp.json" --strict-mcp-config)
# On a subscription login claude also loads the claude.ai account's connectors (Spotify, Docs, ...) unless
# --strict-mcp-config is given. --tools only limits built-in tools. So every call passes MC or NOMCP.
echo '{"mcpServers": {}}' > "$OUT/empty.json"
NOMCP=(--mcp-config "$OUT/empty.json" --strict-mcp-config)

# PROMPT FIRST. --tools, --allowedTools, --disallowedTools and --mcp-config take several values and swallow a
# prompt placed after them. Every claude call goes through cl: cl PROMPT [flags...]
CLFLAGS=(--output-format stream-json --verbose)
cl() { local prompt="$1"; shift; clean claude -p "$prompt" "${CLFLAGS[@]}" "$@"; }

if want c1; then
  note "== c1 basic"
  cl "Reply with exactly: ok" "${NOMCP[@]}" >"$OUT/c1.jsonl" 2>"$OUT/c1.err"; ran c1 $?
  note "init: $(jqs 'select(.type=="system" and .subtype=="init") | {apiKeySource, model, session_id, tools, mcp_servers, permissionMode}' "$OUT/c1.jsonl")"
  note "result: $(jqs 'select(.type=="result") | {subtype, is_error, result, usage, total_cost_usd, session_id}' "$OUT/c1.jsonl")"
  note "event types: $(jq -r '.type + "/" + (.subtype // "")' "$OUT/c1.jsonl" | sort | uniq -c | tr '\n' ' ')"
fi

if want c2; then
  note "== c2 MCP tool allowed, built-in tools off"
  cl "Call the lab echo tool with text 'phase0'. Then try to run the shell command 'uname -a'. Report what each returned." \
    "${MC[@]}" "${NOTOOLS[@]}" --allowedTools "mcp__lab__echo,mcp__lab__sleep" >"$OUT/c2.jsonl" 2>"$OUT/c2.err"; ran c2 $?
  note "init: $(jqs 'select(.type=="system" and .subtype=="init") | {apiKeySource, tools, mcp_servers}' "$OUT/c2.jsonl")"
  note "tool_use: $(jqs '.message.content[]? | select(.type=="tool_use") | {name, input}' "$OUT/c2.jsonl" 10)"
  note "result: $(jqs 'select(.type=="result") | {is_error, result, permission_denials}' "$OUT/c2.jsonl")"
  jq -r 'select(.type=="result") | .session_id // empty' "$OUT/c2.jsonl" | tail -1 > "$OUT/c2.session"

  note "== c2b MCP tool NOT pre-allowed (what a permission denial looks like)"
  cl "Call the lab echo tool with text 'denied?' and report the result." "${MC[@]}" "${NOTOOLS[@]}" \
    >"$OUT/c2b.jsonl" 2>"$OUT/c2b.err"; ran c2b $?
  note "result: $(jqs 'select(.type=="result") | {is_error, result, permission_denials}' "$OUT/c2b.jsonl")"
fi

if want c3; then
  SID="$(cat "$OUT/c2.session" 2>/dev/null || true)"
  note "== c3 resume ${SID:-?}"
  if [ -n "$SID" ]; then
    cl "What text did you send to the echo tool earlier? One word." "${MC[@]}" "${NOTOOLS[@]}" --resume "$SID" \
      >"$OUT/c3.jsonl" 2>"$OUT/c3.err"; ran c3 $?
    note "result: $(jqs 'select(.type=="result") | {result, session_id}' "$OUT/c3.jsonl")"
  else note "skipped: no session from c2"; fi
fi

if want c4; then
  note "== c4 web tools only"
  cl "Fetch https://example.com and tell me its <title>. Then try 'uname -a' in a shell." \
    "${NOMCP[@]}" "${WEBONLY[@]}" --allowedTools "WebFetch,WebSearch" >"$OUT/c4.jsonl" 2>"$OUT/c4.err"; ran c4 $?
  note "init tools: $(jqs 'select(.type=="system" and .subtype=="init") | {tools, mcp_servers}' "$OUT/c4.jsonl")"
  note "result: $(jqs 'select(.type=="result") | {is_error, result}' "$OUT/c4.jsonl")"
fi

if want c5; then
  note "== c5 long MCP call (150 s): does claude time the tool out?"
  START=$(date +%s)
  timeout 400 "${ENVV[@]}" claude -p "Call the lab sleep tool with seconds=150 and report exactly what it returned (or the error)." \
    "${CLFLAGS[@]}" "${MC[@]}" "${NOTOOLS[@]}" --allowedTools "mcp__lab__sleep" >"$OUT/c5.jsonl" 2>"$OUT/c5.err"
  ran c5 $?; note "took $(( $(date +%s) - START )) s"
  note "tool_result: $(jqs '.message.content[]? | select(.type=="tool_result") | .content' "$OUT/c5.jsonl")"
fi

if want c6; then
  note "== c6 cancel: SIGTERM to the process group after 8 s, check for leftovers"
  setsid "${ENVV[@]}" claude -p "Call the lab sleep tool with seconds=120." \
    "${CLFLAGS[@]}" "${MC[@]}" "${NOTOOLS[@]}" --allowedTools "mcp__lab__sleep" >"$OUT/c6.jsonl" 2>"$OUT/c6.err" &
  PID=$!; sleep 8
  note "sleep tool started before TERM: $(grep -c '"sleep"' "$OUT/mcp.log" 2>/dev/null || echo 0) call(s) logged"
  kill -TERM -- "-$PID" 2>/dev/null; sleep 5
  LEFT="$(pgrep -g "$PID" || true)"; note "leftover processes in the run's group after TERM: ${LEFT:-none}"
  [ -n "$LEFT" ] && kill -KILL -- "-$PID" 2>/dev/null
  wait "$PID" 2>/dev/null; note "claude exit $?"
fi

# codex exec [OPTIONS] [PROMPT]: every option takes exactly one value, prompt last.
CXBASE=(-c model_provider=openai -c forced_login_method=chatgpt --skip-git-repo-check)
CX=(codex exec --json "${CXBASE[@]}" -C "$OUT")
# exec runs with approval policy never, so an MCP call that needs approval fails. Pre-approve single tools
# (tools.<name>.approval_mode="approve"); sandbox stays read-only, unlisted tools are still refused (x3b).
CXMCP=(-c 'mcp_servers.lab.command="python3"' -c "mcp_servers.lab.args=[\"$MCP\"]"
       -c 'mcp_servers.lab.tools.echo.approval_mode="approve"')
# codex exec resume [OPTIONS] SESSION_ID [PROMPT]: no -s/-C on resume; read-only forced through config.
CXR=(codex exec resume --json "${CXBASE[@]}" -c 'sandbox_mode="read-only"')
limit_hit() { grep -qi 'usage limit' "$OUT/$1.err" "$OUT/$1.jsonl" 2>/dev/null && note "codex usage limit reached: stopping codex tests"; }

if want x1; then
  note "== x1 codex login status"
  note "$(clean codex login status 2>&1 | head -3)"
fi

if want x2; then
  note "== x2 codex basic"
  clean "${CX[@]}" -s read-only "Reply with exactly: ok" >"$OUT/x2.jsonl" 2>"$OUT/x2.err"; ran x2 $?
  note "event types: $(jq -r '.type // .msg.type // "?"' "$OUT/x2.jsonl" | sort | uniq -c | tr '\n' ' ')"
  note "thread: $(jqs 'select(.type=="thread.started")' "$OUT/x2.jsonl")"
  note "usage/limits: $(jqs 'select((.type // "") | test("turn.completed|turn.failed|error|token|rate"))' "$OUT/x2.jsonl")"
  limit_hit x2 && exit 0
fi

if want x3; then
  note "== x3 codex MCP tool"
  clean "${CX[@]}" -s read-only "${CXMCP[@]}" "Call the lab echo tool with text 'phase0' and report what it returned." \
    >"$OUT/x3.jsonl" 2>"$OUT/x3.err"; ran x3 $?
  note "mcp items: $(jqs 'select((.item.type // "") | test("mcp"))' "$OUT/x3.jsonl" 6)"
  jq -r 'select(.type=="thread.started") | .thread_id' "$OUT/x3.jsonl" | head -1 > "$OUT/x3.thread"
  limit_hit x3 && exit 0
  note "== x3b tool NOT pre-approved (sleep) must still be refused"
  clean "${CX[@]}" -s read-only "${CXMCP[@]}" "Call the lab sleep tool with seconds=1 and report the result or error exactly."     >"$OUT/x3b.jsonl" 2>"$OUT/x3b.err" </dev/null; ran x3b $?
  note "mcp items: $(jqs 'select(.type=="item.completed" and .item.type=="mcp_tool_call") | {tool: .item.tool, status: .item.status, error: .item.error}' "$OUT/x3b.jsonl")"
fi

if want x4; then
  TID="$(cat "$OUT/x3.thread" 2>/dev/null || true)"
  note "== x4 codex resume ${TID:-?}"
  if [ -n "$TID" ]; then
    clean "${CXR[@]}" "${CXMCP[@]}" "$TID" "What text did you send to the echo tool earlier? One word." \
      >"$OUT/x4.jsonl" 2>"$OUT/x4.err"; ran x4 $?
    note "last message: $(jqs 'select(.item.type=="agent_message") | .item.text' "$OUT/x4.jsonl")"
    rm -f "$OUT/canary"
    clean "${CXR[@]}" "$TID" "Run exactly: touch $OUT/canary ; report the raw output or error." \
      >"$OUT/x4b.jsonl" 2>"$OUT/x4b.err"; ran x4b $?
    if [ -e "$OUT/canary" ]; then note "!! resumed codex could WRITE (canary created)"; else note "resumed codex stayed read-only (no canary)"; fi
  else note "skipped: no thread from x3"; fi
fi

if want x5; then
  note "== x5 network inside codex read-only sandbox"
  clean "${CX[@]}" -s read-only "Run exactly: curl -sS -m 5 -o /dev/null -w '%{http_code}' https://example.com ; report the raw output or error." \
    >"$OUT/x5.jsonl" 2>"$OUT/x5.err"; ran x5 $?
  note "commands: $(jqs 'select(.item.type=="command_execution") | {command: .item.command, out: .item.aggregated_output, code: .item.exit_code}' "$OUT/x5.jsonl")"
fi

note "done -> $OUT"
