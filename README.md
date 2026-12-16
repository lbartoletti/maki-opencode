# maki-opencode

Use OpenCode's free models from [maki](https://maki.sh) by running the
OpenCode CLI. The package adds two things:

- an `opencode` tool that hands one task to `opencode run` and returns its
  answer, for a second opinion or a review;
- an `opencode-cli` provider, so that `/model opencode-cli/<id>` makes every
  turn of the chat an `opencode run` turn.

OpenCode's gateway serves its free models (`opencode/*-free`, `big-pickle`)
only to OpenCode itself. A direct request, from maki's built-in `opencode`
provider (Zen) or from curl, gets `FreeUsageLimitError` ("Free models work in
OpenCode"). The package therefore never calls the API: it starts the
`opencode` binary, which answers with its own agent and tools.

## Requirements

- maki 0.7.0 or newer
- `opencode` on `PATH` (`brew install opencode`); tested with 2.5.1. The free
  models need no OpenCode account.
- `python3` on `PATH`, for the provider's loopback proxy

## Install

In `~/.config/maki/init.lua`:

```lua
maki.pack.add({
  { src = "/Volumes/DD/prog/llm/maki-opencode", version = "main" },
}, { confirm = false })
```

and allow the provider's models in `maki.setup`:

```lua
provider = {
  allowed_models = { "opencode-cli/*" },
},
```

maki asks once to approve the permissions (`run`, `net` to `127.0.0.1` only,
`fs_read`) and the `opencode-cli` provider name. `opencode models` lists the
model ids; free models come and go.

## The `opencode` tool

| Parameter | Default | Meaning |
| --- | --- | --- |
| `prompt` | required | The task. OpenCode does not see the maki conversation, so the prompt must stand on its own. |
| `model` | `opencode/deepseek-v4.1-flash-free` | Any `provider/model` that `opencode models` lists. |
| `agent` | `review` | `review`, `plan` or `build`, see below. |
| `cwd` | maki's working directory | Directory OpenCode works in. |
| `session` | new session | `ses_...` id from an earlier result, to continue that session. |
| `timeout_secs` | 900 | OpenCode is stopped after this delay and the result says so. |
| `instructions` | true | Prepend `~/.config/maki/AGENTS.md` to a new session. |

The result is OpenCode's final text, then the model, agent, session id, token
counts, exit status, the list of tools OpenCode called, and any error. A
failed run (unknown model, refusal, timeout) is returned as a tool error.

Example call, a read-only review of a frozen directory:

```json
{
  "prompt": "Review the diff in change.diff against the files next to it. List defects with file:line, most severe first.",
  "model": "opencode/muse-ember-1.1-free",
  "agent": "review",
  "cwd": "/tmp/rev-1234",
  "timeout_secs": 600
}
```

### Agents

| Agent | Reads files | Edits files | Shell | Network |
| --- | --- | --- | --- | --- |
| `review` (this package) | yes, except `*.env` | no | no | no |
| `plan` (OpenCode's) | yes | no | **yes** | yes |
| `build` (OpenCode's) | yes | yes | yes | yes |

`review` is defined in `opencode/agents/review.md` and loaded through
`OPENCODE_CONFIG_DIR`: every action is denied except `read`, `glob` and
`grep`, so OpenCode does not offer the other tools to the model. `plan` only
forbids edits; its shell can still change files. `build` edits and runs
commands without asking: maki's permission prompts do not apply to it.

## The `opencode-cli` provider

Pick a model with `/model`, for example `opencode-cli/deepseek-v4.1-flash-free`
or `opencode-cli/muse-ember-1.1-free`. Ids of OpenCode's own provider drop
their `opencode/` prefix; ids of other providers configured in OpenCode keep
theirs.

maki talks to the provider over HTTP, so the package starts
`proxy/opencode_proxy.py` on `127.0.0.1:51124`. For each chat request it:

1. runs `opencode run --standalone --format json` in maki's working directory;
2. continues the OpenCode session that produced the conversation so far, and
   sends only the new user text. The map from conversation to session is kept
   in `maki-opencode-sessions.json` in maki's state directory. When the
   history is unknown to it (another model answered earlier, maki compacted,
   the map was lost), a new session starts with the transcript as context;
3. picks the agent from maki's mode: `build` in build mode, `review` in plan
   mode;
4. streams OpenCode's text back as the answer and its tool calls as thinking
   (`[opencode shell] ls -a (completed)`), then the token counts.

When maki stops the turn (Esc) or exits, OpenCode and the commands it started
are killed within a second. A second maki on the same machine cannot bind the
port; its proxy exits and the first one serves both.

## Project context

- OpenCode reads the `AGENTS.md` of its working directory itself, and offers
  the skills it finds (here it listed those of `~/.claude/skills`).
- It does not read maki's own `~/.config/maki/AGENTS.md`. The tool prepends
  that file to a new session; the provider prepends every "Project
  instructions" and "Global instructions" block of maki's system prompt.
  A continued session does not get them again.
- Nothing else of maki's context reaches OpenCode: not its system prompt, not
  its memory notes, not the conversation for the tool. A review in a copied
  directory such as `/tmp/rev-*` sees no project `AGENTS.md` unless the copy
  includes it or the prompt quotes it.

## Limits

- **OpenCode's agent does the work, not maki's.** With the provider, maki's
  tools, permission prompts, plan file, todo list and subagents are not used;
  OpenCode's own tools act on the working directory. In build mode, OpenCode
  writes files and runs commands without asking.
- **Plan mode is `review`, not maki's plan mode.** The model can read and
  search but cannot run a read-only command such as `git log`, and does not
  write maki's plan file.
- **Images** in a maki message are replaced by `[image omitted]`.
- **Working directory**: the provider sends maki's process directory, not a
  directory changed later inside a session.
- **Long turns**: maki's `provider.stream_timeout_secs` (600 in this setup)
  may cut an OpenCode turn that runs longer; not verified.
- **Cost of side requests**: if maki uses the selected model for a subagent or
  a session title, each of those also starts an `opencode run`.
- **Free models are temporary.** OpenCode offers each one for a limited time,
  and lists them with `opencode models`. Quotas are not published, except a
  daily request limit for SubQ Savant; a refused request comes back as an
  error.
- **Data**: according to [OpenCode's model page](https://opencode.ai/docs/console/models/),
  as read on 2026-12-16:

| Model | Context / output (models.dev) | Data |
| --- | --- | --- |
| `deepseek-v4.1-flash-free` | 200k / 32k tokens | zero retention, not used for training |
| `muse-ember-1.1-free` | 1,048,576 / 270k tokens | not used for training, kept 30 days; some regions only |
| `hy4-flash-free` | 1,048,576 / 65,536 tokens | zero retention, not used for training |
| `big-pickle`, `tidepool-alpha-free`, `iceman-free`, `flint-v1.1-free` | varies | may be kept and used to improve the model |
| `nemotron-3.5-*-free` | varies | logged by NVIDIA; no personal or confidential data |

Send no secrets to the models that keep prompts.

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests run the proxy against `tests/fake_opencode.py`, a stand-in for the
`opencode` binary (`MAKI_OPENCODE_BIN`): streaming, session continuation,
unknown history, plan mode, maki's instructions and error mapping. They do
not cover the Lua side, which was checked by hand with `maki -p`.
