-- The `opencode-cli` provider: models picked as opencode-cli/<id> are served
-- by a loopback proxy that turns each chat request into an `opencode run`
-- turn. OpenCode's agent answers with its own tools in maki's working
-- directory; maki's tools are not offered to it.

local SLUG = "opencode-cli"
local PORT = 51124
local PROXY_SCRIPT = "proxy/opencode_proxy.py"

-- The package directory, from this file's chunk name (plugin/<file>.lua).
local function package_root()
  local source = debug.info(1, "s")
  source = source:match('^%[string "(.-)"%]$') or source:gsub("^[=@]", "")
  local dir = maki.fs.dirname(source)
  return dir and maki.fs.dirname(dir)
end

maki.provider.register({
  slug = SLUG,
  display_name = "OpenCode CLI (opencode run)",
  codec = "openai",
  base_url = "http://127.0.0.1:" .. PORT .. "/v1",
  default_model = "deepseek-v4.1-flash-free",
  family = "generic",
  -- Fallback for a model the proxy cannot size (not in models.dev): maki
  -- compacts early rather than past a window the server may not serve.
  -- Sized models arrive through discovery instead, see the proxy's /models.
  context_window = 200000,
  max_output_tokens = false,
  docs = {
    features = "Runs `opencode run` for each turn; OpenCode's own agent and tools do the work",
    discovery_note = "Models come from `opencode models`; ids of the opencode provider drop their `opencode/` prefix. The proxy serves each model's context window from models.dev as `context_length`.",
  },
  -- The proxy needs maki's working directory to start opencode there.
  build_body = function(_, body)
    body.maki_cwd = maki.uv.cwd()
    return body
  end,
})

-- Every maki starts the proxy. The first one to bind the port serves all of
-- them; the others wait and take the port over when that maki exits.
local function start_proxy()
  local root = package_root()
  if not root then
    return nil, "package directory not found"
  end
  return maki.fn.jobstart({
    "python3",
    maki.fs.joinpath(root, PROXY_SCRIPT),
    "--port",
    tostring(PORT),
    "--state",
    maki.fs.joinpath(maki.env.state_dir(), "maki-opencode-sessions.json"),
  }, {
    scope = "plugin",
    on_stderr = function(_, line)
      maki.log.info(line)
    end,
    on_exit = function(_, code)
      if code ~= 0 then
        maki.log.warn("maki-opencode: the proxy exited with code " .. tostring(code))
      end
    end,
  })
end

local job, err = start_proxy()
if not job then
  maki.log.error("maki-opencode: cannot start the proxy: " .. tostring(err))
end
