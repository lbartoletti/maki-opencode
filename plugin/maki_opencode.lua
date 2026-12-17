-- maki-opencode: hand a task to the OpenCode CLI (`opencode run`) and return
-- its answer. The free OpenCode models (opencode/*-free) only answer requests
-- that come from OpenCode itself; the gateway refuses other clients
-- (FreeUsageLimitError), so this plugin drives the opencode binary instead of
-- calling the API.

local DEFAULT_MODEL = "opencode/deepseek-v4.1-flash-free"
local DEFAULT_TIMEOUT_S = 900
local SLICE_MS = 30000
local MAX_OUTPUT_BYTES = 60000

-- The package directory, from this file's chunk name (plugin/<file>.lua).
local function package_root()
  local source = debug.info(1, "s")
  source = source:match('^%[string "(.-)"%]$') or source:gsub("^[=@]", "")
  local dir = maki.fs.dirname(source)
  return dir and maki.fs.dirname(dir)
end

-- opencode/agents/review.md defines the read-only `review` agent.
local ROOT = package_root()
local CONFIG_DIR = ROOT and maki.fs.joinpath(ROOT, "opencode")

-- The user's maki-wide instructions, which opencode does not read on its own
-- (it reads the AGENTS.md of its working directory).
local function global_instructions()
  local path = maki.fs.joinpath(maki.env.config_dir(), "AGENTS.md")
  local text = maki.fs.read(path)
  if type(text) == "string" and text:match("%S") then
    return path, text
  end
end

local function short(s, n)
  s = tostring(s or ""):gsub("%s+", " ")
  if #s > n then
    return s:sub(1, n) .. "..."
  end
  return s
end

local function now_ms()
  return maki.uv.gettimeofday() * 1000
end

-- Fold one `opencode run --format json` event into the run summary.
local function fold(run, line)
  local ev = maki.json.decode(line)
  if type(ev) ~= "table" then
    run.raw[#run.raw + 1] = line
    return
  end
  run.session = ev.sessionID or run.session
  local part = ev.part or {}
  if ev.type == "text" and part.text then
    run.texts[#run.texts + 1] = part.text
  elseif ev.type == "tool_use" then
    local st = part.state or {}
    local input = st.input or {}
    local target = input.path or input.filePath or input.command or input.pattern or input.url or ""
    run.tools[#run.tools + 1] =
      string.format("%s %s [%s]", tostring(part.tool), short(target, 120), tostring(st.status))
  elseif ev.type == "step_finish" and type(part.tokens) == "table" then
    run.tokens_in = run.tokens_in + (tonumber(part.tokens.input) or 0)
    run.tokens_out = run.tokens_out + (tonumber(part.tokens.output) or 0)
  elseif ev.type == "error" then
    local e = ev.error or {}
    run.errors[#run.errors + 1] = string.format("%s: %s", tostring(e.type), tostring(e.message))
  end
end

local function report(run, exit_code, note)
  local out = {}
  if #run.texts > 0 then
    out[#out + 1] = table.concat(run.texts, "\n\n")
  else
    out[#out + 1] = "(opencode returned no text)"
  end
  out[#out + 1] = ""
  out[#out + 1] = "---"
  out[#out + 1] = "model: " .. run.model .. "  agent: " .. run.agent
  out[#out + 1] = "session: " .. tostring(run.session or "?") .. " (pass it as `session` to continue)"
  out[#out + 1] = string.format("tokens: in %d, out %d; exit: %s", run.tokens_in, run.tokens_out, tostring(exit_code))
  if #run.tools > 0 then
    out[#out + 1] = "opencode tool calls:"
    for _, t in ipairs(run.tools) do
      out[#out + 1] = "  - " .. t
    end
  end
  for _, e in ipairs(run.errors) do
    out[#out + 1] = "error: " .. e
  end
  if #run.raw > 0 then
    out[#out + 1] = "non-JSON output: " .. short(table.concat(run.raw, " | "), 800)
  end
  if note then
    out[#out + 1] = note
  end
  local text = table.concat(out, "\n")
  if #text > MAX_OUTPUT_BYTES then
    text = text:sub(1, MAX_OUTPUT_BYTES) .. "\n[output cut at " .. MAX_OUTPUT_BYTES .. " bytes]"
  end
  return text
end

maki.api.register_tool({
  name = "opencode",
  permission = "run",
  timeout = 0,
  description = [[Delegate a task to the OpenCode CLI (`opencode run`), which runs its own agent loop with its own tools in a working directory, and return its final answer, the tools it called and a session id.

Use it to get a second opinion or offload work to the free OpenCode models, which only answer through OpenCode:
opencode/deepseek-v4.1-flash-free (default) or opencode/muse-ember-1.1-free; `opencode models` prints the others. OpenCode offers each free model for a limited time.

- agent "review" (default) only reads, globs and greps files: no edits, no shell, no network, no subagents. Agent "plan" cannot edit files but can still run shell commands. Agent "build" edits files and runs commands without asking, outside maki's permission prompts.
- The prompt must be self-contained: OpenCode does not see this conversation. It reads the AGENTS.md of the working directory; a new session also gets the user's ~/.config/maki/AGENTS.md prepended unless instructions is false.
- Some free models log or train on prompts (see opencode.ai/docs/console/models): send no secrets.]],
  schema = {
    type = "object",
    properties = {
      prompt = { type = "string", description = "Self-contained task for OpenCode" },
      model = { type = "string", description = "provider/model, default " .. DEFAULT_MODEL },
      agent = {
        type = "string",
        enum = { "review", "plan", "build" },
        description = "review: read-only, no shell (default); plan: no file edits but shell; build: edits and shell",
      },
      instructions = {
        type = "boolean",
        description = "Prepend the user's maki AGENTS.md to a new session (default true)",
      },
      session = {
        type = "string",
        description = "OpenCode session id (ses_...) returned by an earlier call, to continue it",
      },
      cwd = { type = "string", description = "Working directory for OpenCode (default: maki's working directory)" },
      timeout_secs = {
        type = "integer",
        description = "Stop OpenCode after this many seconds (default " .. DEFAULT_TIMEOUT_S .. ")",
      },
    },
    required = { "prompt" },
  },

  header = function(input)
    local buf = maki.ui.buf()
    buf:line({
      { (input.model or DEFAULT_MODEL), "tool" },
      { " " .. (input.agent or "review") .. " ", "dim" },
      { short(input.prompt, 80), "dim" },
    })
    return buf
  end,

  handler = function(input, _ctx)
    if type(input.prompt) ~= "string" or input.prompt == "" then
      return { llm_output = "error: prompt is required", is_error = true }
    end
    local model = input.model or DEFAULT_MODEL
    local agent = input.agent or "review"
    local prompt = input.prompt
    local new_session = not input.session or input.session == ""
    if new_session and input.instructions ~= false then
      local path, text = global_instructions()
      if path then
        prompt = "User instructions (" .. path .. "):\n\n" .. text .. "\n\n---\n\nTask:\n\n" .. prompt
      end
    end
    -- --standalone runs OpenCode's server inside this process, so killing the
    -- process on a timeout or a cancel also stops the commands it started.
    -- Without it, the run goes through the shared background service, which
    -- keeps them running.
    local argv = { "opencode", "run", "--standalone", "--format", "json", "--archived", "-m", model, "--agent", agent }
    if not new_session then
      argv[#argv + 1] = "-s"
      argv[#argv + 1] = input.session
    end
    argv[#argv + 1] = "--"
    argv[#argv + 1] = prompt

    local run = {
      model = model,
      agent = agent,
      texts = {},
      tools = {},
      errors = {},
      raw = {},
      tokens_in = 0,
      tokens_out = 0,
    }
    local id, err = maki.fn.jobstart(argv, {
      cwd = input.cwd,
      env = CONFIG_DIR and { OPENCODE_CONFIG_DIR = CONFIG_DIR } or nil,
      tail = 0,
      on_stdout = function(_, line)
        if line ~= "" then
          fold(run, line)
        end
      end,
      on_stderr = function(_, line)
        if line ~= "" then
          run.raw[#run.raw + 1] = line
        end
      end,
      on_exit = function(_, code)
        run.exit = code
      end,
    })
    if not id then
      return {
        llm_output = "error: could not start opencode (is it on PATH? brew install opencode): " .. tostring(err),
        is_error = true,
      }
    end
    maki.async.on_cancel(function()
      maki.fn.jobstop(id)
    end)

    -- jobwait returns nil when its own wait ends and the job still runs, so
    -- wait in slices until the job exits or timeout_secs has passed.
    local deadline = now_ms() + (tonumber(input.timeout_secs) or DEFAULT_TIMEOUT_S) * 1000
    local result
    while true do
      local remaining = deadline - now_ms()
      if remaining <= 0 then
        maki.fn.jobstop(id)
        return {
          llm_output = report(run, "killed", "opencode was stopped after timeout_secs; any text above is partial"),
          is_error = true,
        }
      end
      result = maki.fn.jobwait(id, math.min(SLICE_MS, remaining))
      if result then
        break
      end
      local info = maki.fn.jobinfo(id)
      if not info then
        break
      end
    end

    local code = (result and result.exit_code) or run.exit
    local failed = (code ~= 0) or #run.errors > 0
    return { llm_output = report(run, code), is_error = failed, format = "markdown" }
  end,
})
